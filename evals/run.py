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

from pydantic import ValidationError

from evals.scoring import tables_match
from siteproof import prompts, sandbox
from siteproof.compiler import PlanError
from siteproof.data import build
from siteproof.engine import Engine
from siteproof.llm import ClaudeModel, CodexModel, ModelError, ModelTimeout, Reply
from siteproof.plan import parse
from siteproof.planner import MAX_REPAIRS, Attempt, Outcome, Planner, Unusable, ask, explain, read_json

CACHE = Path(__file__).parent / "cache"
MAX_ROWS = 2000  # the same as sandbox_worker.py, so neither approach has a tighter limit
CODE = Path(__file__).parent.parent
VARIANTS = {
    "plan": prompts.PLAN,
    "sql": prompts.SQL,
    "plan_contrast": prompts.PLAN_CONTRAST,
    "sql_contrast": prompts.SQL_CONTRAST,
}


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


def use_sql(database: Path, text: str) -> Attempt:
    data = read_json(text)
    kind = data.get("kind")
    if kind in ("clarify", "unsupported"):  # held to exactly the same format as the plan approach
        try:
            declined = parse(data)
        except ValidationError as error:
            raise Unusable(explain(error)) from None
        return Attempt(None, kind, declined.question if kind == "clarify" else declined.reason)
    if kind != "query" or set(data) != {"kind", "reading", "sql"} or not all(isinstance(v, str) for v in data.values()):
        raise Unusable('expected "kind", "reading" and "sql" for a query, or a "clarify" or "unsupported" reply')
    table = sandbox.run(database, data["sql"])
    if "error" in table:
        raise Unusable(table["error"])
    return Attempt(None, kind, data["reading"], result=table)


class Shops:
    def __init__(self, folder: Path, seeds: list[int]):
        self.files = [build(folder / f"shop{s}.duckdb", s, keep_raw=False) for s in seeds]
        self.engines = [Engine(f, exact=True, max_rows=MAX_ROWS) for f in self.files]
        self.references: dict[tuple[int, str], dict] = {}

    def reference(self, n: int, question: dict) -> dict:
        key = (n, question["id"])
        if key not in self.references:
            table = sandbox.run(self.files[n], question["sql"])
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
    data = read_json(attempt.reply.text)
    for n in range(len(shops.files)):
        if approach.startswith("sql"):
            got = sandbox.run(shops.files[n], data["sql"])
            if "error" in got:
                return False
        else:
            try:
                result = shops.engines[n].run(parse(data))
            except PlanError:  # too many rows on this shop
                return False
            got = {"columns": result.columns, "rows": result.rows}
        if not tables_match(got, shops.reference(n, question), question["ordered"]):
            return False
    return True


def run_one(question: dict, approach: str, model, shops: Shops) -> dict:
    try:
        if approach.startswith("sql"):
            outcome = ask(
                model, question["question"], VARIANTS[approach], lambda t: use_sql(shops.files[0], t), MAX_REPAIRS
            )
        else:
            outcome = Planner(model, shops.engines[0], VARIANTS[approach]).ask(question["question"])
    except ModelTimeout as error:
        outcome = Outcome([Attempt(Reply("", getattr(model.model, "timeout", 0)), error=str(error))])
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
    code = sorted([*(CODE / "siteproof").glob("*.py"), CODE / "evals" / "scoring.py", CODE / "evals" / "run.py"])
    skip = {"web.py", "agent.py", "cli.py"}
    return {
        "questions_file": digest(args.questions.read_bytes()),
        "question_ids": [q["id"] for q in questions],
        "approaches": args.approaches.split(","),
        "seeds": args.seeds,
        "model": args.model,
        "effort": model.setting,
        "prompts": {k: digest(VARIANTS[k].encode()) for k in args.approaches.split(",")},
        "code": digest(*(f.read_bytes() for f in code if f.name not in skip)),
        "tool": subprocess.run([args.model.split(":")[0], "--version"], capture_output=True, text=True).stdout.strip(),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", default="codex:gpt-6-luna")
    parser.add_argument("--approaches", default="plan,sql")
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
