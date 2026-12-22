"""Runs questions through one or both approaches and scores them. See FORMAT.md for the rules.

uv run python -m evals.run --questions evals/questions_dev.jsonl --sample 20 --model codex:gpt-6-luna --out evals/results/dev.jsonl

Progress lines never show a question or a score, so a locked set can run without anyone seeing it early.
Interrupted runs resume: finished rows are kept and model replies are cached.
"""

import argparse
import hashlib
import json
import random
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path

from evals.scoring import answers_match
from research.typed_plan.compiler import PlanError
from research.typed_plan.engine import Engine
from research.typed_plan.plan import parse
from research.typed_plan.planner import Planner
from research.typed_plan.prompts import PLAN
from siteproof.analyst import Analyst, Attempt, Outcome, read_json
from siteproof.data import build
from siteproof.llm import ClaudeModel, CodexModel, ModelError, ModelTimeout, Reply
from siteproof.prompts import SQL
from siteproof.sandbox import MacSandbox

CACHE = Path(__file__).parent / "cache"
MAX_ROWS = 2000
APP_ROWS = 500  # the app's own settings, so the product is measured as people use it
CODE = Path(__file__).parent.parent
# product: what the app does. unchecked: the same without the allowlist, to see what the check costs.
# plan: the design that lost. The two "contrast" prompts are only in the frozen-1 tag.
PROMPTS = {"product": SQL, "unchecked": SQL, "plan": PLAN}


def make_model(spec: str):
    provider, name = spec.split(":", 1)
    return {"codex": CodexModel, "claude": ClaudeModel}[provider](name)


class Cached:
    """Keeps every reply on disk. Make one per question and approach, because each attempt must be a new call."""

    def __init__(self, model, job: str = ""):
        self.model, self.name, self.job, self.calls = model, model.name, job, 0
        self.setting = getattr(model, "effort", "")

    def complete(self, instructions: str, conversation: str) -> Reply:
        self.calls += 1
        sent = [self.name, self.setting, self.job, str(self.calls), instructions, conversation]
        key = hashlib.sha256("\0".join(sent).encode()).hexdigest()
        file = CACHE / f"{key}.json"
        if file.exists():
            return Reply(**json.loads(file.read_text()))
        try:
            reply = self.model.complete(instructions, conversation)
        except ModelTimeout:
            raise
        except ModelError:
            reply = self.model.complete(instructions, conversation)  # one retry for a dropped connection
        CACHE.mkdir(exist_ok=True)
        file.write_text(json.dumps(asdict(reply)))
        return reply


class Shops:
    def __init__(self, folder: Path, seeds: list[int]):
        self.files = [build(folder / f"shop{s}.duckdb", s, keep_raw=False) for s in seeds]
        self.engines = [Engine(f, exact=True, max_rows=MAX_ROWS) for f in self.files]
        self.product = [MacSandbox(f) for f in self.files]
        self.unchecked = [MacSandbox(f, checked=False) for f in self.files]
        self.references: dict[tuple[int, str], dict] = {}

    def reference(self, n: int, question: dict) -> dict:
        key = (n, question["id"])
        if key not in self.references:
            table = self.unchecked[n].run(question["sql"], MAX_ROWS)
            if "error" in table:
                raise RuntimeError(f"reference SQL for {question['id']} failed: {table['error']}")
            self.references[key] = table
        return self.references[key]


def is_correct(question: dict, approach: str, attempt: Attempt, shops: Shops) -> bool:
    wanted = {"answerable": "query", "ambiguous": "clarify", "unsupported": "unsupported"}[question["label"]]
    if attempt.kind != wanted:
        return False
    if wanted != "query":
        return True
    data, got = read_json(attempt.reply.text), []
    for n in range(len(shops.files)):
        if approach == "plan":
            try:
                result = shops.engines[n].run(parse(data))
            except PlanError:  # too many rows on this shop
                return False
            got.append({"columns": result.columns, "rows": result.rows})
        else:
            table = getattr(shops, approach)[n].run(data["sql"], APP_ROWS, steps=True)
            if "error" in table:
                return False
            got.append(table)
    return answers_match(got, [shops.reference(n, question) for n in range(len(got))], question["ordered"])


def run_one(question: dict, approach: str, model, shops: Shops) -> dict:
    try:
        if approach == "plan":
            outcome = Planner(model, shops.engines[0]).ask(question["question"])
        else:
            outcome = Analyst(model, getattr(shops, approach)[0], APP_ROWS, steps=True).ask(question["question"])
    except ModelTimeout as error:
        outcome = Outcome([*error.attempts, Attempt(Reply("", getattr(model.model, "timeout", 0)), error=str(error))])
    row = {k: question[k] for k in ("id", "family", "category", "label", "pair")}
    row |= {"approach": approach, "model": model.name, "attempts": []}
    for attempt in outcome.attempts:
        row["attempts"].append(
            {
                "kind": attempt.kind,
                "correct": is_correct(question, approach, attempt, shops),
                "error": attempt.error,
                "reply": attempt.reply.text,
                "seconds": round(attempt.reply.seconds, 2),
                "output_tokens": attempt.reply.output_tokens,
            }
        )
    return row


def sample(questions: list[dict], size: int, seed: int = 2026) -> list[dict]:
    """A fixed selection that keeps the category mix and spreads over families."""
    rng, chosen = random.Random(seed), []
    for category in sorted({q["category"] for q in questions}):
        group = [q for q in questions if q["category"] == category]
        rng.shuffle(group)
        seen: set[str] = set()
        group.sort(key=lambda q: q["family"] in seen or seen.add(q["family"]) or False)
        chosen += group[: round(size * len(group) / len(questions))]
    return sorted(chosen, key=lambda q: q["id"])


def digest(*parts: bytes) -> str:
    return hashlib.sha256(b"\0".join(parts)).hexdigest()[:16]


def describe_run(args, questions: list[dict], model) -> dict:
    """Everything that could change a score. A run can only be resumed if all of it is identical."""
    code = sorted(
        [
            *(CODE / "siteproof").glob("*.py"),
            *(CODE / "research" / "typed_plan").glob("*.py"),
            CODE / "evals" / "scoring.py",
            CODE / "evals" / "run.py",
        ]
    )
    skip = {"web.py", "agent.py", "cli.py", "worker_server.py"}
    return {
        "questions_file": digest(args.questions.read_bytes()),
        "question_ids": [q["id"] for q in questions],
        "approaches": args.approaches.split(","),
        "seeds": args.seeds,
        "model": args.model,
        "effort": model.setting,
        "prompts": {k: digest(PROMPTS[k].encode()) for k in args.approaches.split(",")},
        "code": digest(*(f.read_bytes() for f in code if f.name not in skip)),
        "tool": subprocess.run([args.model.split(":")[0], "--version"], capture_output=True, text=True).stdout.strip(),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", default="codex:gpt-6-luna")
    parser.add_argument("--approaches", default="product,unchecked")
    parser.add_argument("--seeds", required=True, help="7,8,9 for practice questions, 101,102,103 for the locked set")
    parser.add_argument("--sample", type=int)
    parser.add_argument("--ids", type=Path, help="file with one question id per line")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()

    questions = [json.loads(line) for line in args.questions.read_text().splitlines()]
    if args.sample:
        questions = sample(questions, args.sample)
    if args.ids:
        wanted = set(args.ids.read_text().split())
        questions = [q for q in questions if q["id"] in wanted]
    model = Cached(make_model(args.model))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    manifest, described = args.out.with_suffix(".manifest.json"), describe_run(args, questions, model)
    if args.out.exists():
        if not manifest.exists() or json.loads(manifest.read_text()) != described:
            raise SystemExit("This results file came from a different setup. Use a new --out file.")
    manifest.write_text(json.dumps(described, indent=1) + "\n")
    done = set()
    if args.out.exists():
        done = {(r["id"], r["approach"], r["model"]) for r in map(json.loads, args.out.read_text().splitlines())}
    jobs = [(q, a) for q in questions for a in args.approaches.split(",") if (q["id"], a, model.name) not in done]
    random.Random(1).shuffle(jobs)
    lock, failures = threading.Lock(), []
    with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor(args.workers) as pool, args.out.open("a") as out:
        shops = Shops(Path(folder), [int(s) for s in args.seeds.split(",")])
        futures = [pool.submit(run_one, q, a, Cached(model.model, f"{q['id']} {a}"), shops) for q, a in jobs]
        for n, future in enumerate(as_completed(futures), 1):
            try:
                row = future.result()
            except ModelError as error:
                failures.append(str(error)[:200])
                continue
            with lock:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()
            if n % 10 == 0 or n == len(jobs):
                print(f"{n}/{len(jobs)} finished", flush=True)
    if failures:
        raise SystemExit(f"{len(failures)} calls failed and were not scored. Run again to resume. First: {failures[0]}")


if __name__ == "__main__":
    main()
