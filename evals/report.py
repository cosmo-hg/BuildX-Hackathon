"""Turns result rows into the published numbers.

uv run python -m evals.report evals/results/dev.jsonl [--failures]
"""

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path

PAIRS = [
    ("product", "unchecked"),
    ("plan", "sql"),
    ("plan_contrast", "sql_contrast"),
    ("plan_contrast", "plan"),
    ("sql_contrast", "sql"),
]


def final(row: dict, attempts: int) -> dict:
    """The attempt the user would have seen if only `attempts` were allowed."""
    return row["attempts"][: max(1, attempts)][-1]


def rate(hits: int, total: int) -> float | None:
    return round(100 * hits / total, 1) if total else None


def load(results: Path) -> list[dict]:
    """Refuse incomplete runs, because missing rows would quietly raise or lower a score."""
    rows = [json.loads(line) for line in results.read_text().splitlines()]
    expected = json.loads(results.with_suffix(".manifest.json").read_text())
    want = sorted((i, a) for i in expected["question_ids"] for a in expected["approaches"])
    if sorted((r["id"], r["approach"]) for r in rows) != want:
        raise SystemExit(f"{results} is incomplete or has duplicates: {len(rows)} rows, expected {len(want)}")
    return rows


def measure(rows: list[dict], attempts: int) -> dict:
    seen = [(r, final(r, attempts)) for r in rows]
    can = [(r, a) for r, a in seen if r["label"] == "answerable"]
    tried = [a for _, a in can if a["kind"] == "query"]
    pairs = defaultdict(list)
    for r, a in seen:
        if r["pair"]:
            pairs[r["pair"]].append(a["correct"])
    whole = [p for p in pairs.values() if len(p) == 2]

    def of(label):
        group = [a for r, a in seen if r["label"] == label]
        return rate(sum(a["correct"] for a in group), len(group))

    return {
        "questions": len(rows),
        "overall": rate(sum(a["correct"] for _, a in seen), len(seen)),
        "answerable": rate(sum(a["correct"] for _, a in can), len(can)),
        "among_attempted": rate(sum(a["correct"] for a in tried), len(tried)),
        "coverage": rate(len(tried), len(can)),
        "clarified": of("ambiguous"),
        "refused": of("unsupported"),
        "confidently_wrong": rate(sum(a["kind"] == "query" and not a["correct"] for _, a in seen), len(seen)),
        "pairs_both_right": f"{sum(map(all, whole))}/{len(whole)}",
        "seconds": round(sum(x["seconds"] for r in rows for x in r["attempts"][:attempts]) / len(rows), 1),
        "output_tokens": round(sum(x["output_tokens"] for r in rows for x in r["attempts"][:attempts]) / len(rows)),
    }


def by_family(rows: list[dict], attempts: int) -> dict[str, list[bool]]:
    groups = defaultdict(list)
    for r in rows:
        groups[r["family"]].append(final(r, attempts)["correct"])
    return groups


def interval(a: dict, b: dict | None = None, draws: int = 5000) -> list[float]:
    """95% range for a score, or for a minus b, by resampling whole question families."""
    rng, names, scores = random.Random(0), sorted(a), []
    for _ in range(draws):
        pick = rng.choices(names, k=len(names))
        size = sum(len(a[n]) for n in pick)
        gap = sum(sum(a[n]) - (sum(b[n]) if b else 0) for n in pick)
        scores.append(100 * gap / size)
    scores.sort()
    return [round(scores[int(draws * 0.025)], 1), round(scores[int(draws * 0.975)], 1)]


def summarise(rows: list[dict]) -> dict:
    groups = defaultdict(list)
    for r in rows:
        groups[(r["model"], r["approach"])].append(r)
    out = {}
    for (model, approach), group in sorted(groups.items()):
        for label, attempts in (("1 attempt", 1), ("with repairs", 3)):
            name = f"{model} | {approach} | {label}"
            out[name] = measure(group, attempts) | {"overall_95": interval(by_family(group, attempts))}
    return out


def compare(rows: list[dict], model: str, a: str, b: str, attempts: int = 3) -> dict:
    """a minus b, on questions both answered."""
    picked = {x: {r["id"]: r for r in rows if r["model"] == model and r["approach"] == x} for x in (a, b)}
    ids = sorted(picked[a].keys() & picked[b].keys())
    ra, rb = ([picked[x][i] for i in ids] for x in (a, b))
    won = sum(final(x, attempts)["correct"] and not final(y, attempts)["correct"] for x, y in zip(ra, rb, strict=True))
    lost = sum(final(y, attempts)["correct"] and not final(x, attempts)["correct"] for x, y in zip(ra, rb, strict=True))
    return {
        "questions": len(ids),
        f"only_{a}_right": won,
        f"only_{b}_right": lost,
        "difference_points": round(100 * (won - lost) / len(ids), 1),
        "difference_95": interval(by_family(ra, attempts), by_family(rb, attempts)),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("results", type=Path)
    parser.add_argument("--failures", action="store_true")
    parser.add_argument("--save", type=Path)
    args = parser.parse_args()
    rows = load(args.results)
    report = {"scores": summarise(rows), "comparisons": {}}
    for model in sorted({r["model"] for r in rows}):
        approaches = {r["approach"] for r in rows if r["model"] == model}
        for a, b in PAIRS:
            if {a, b} <= approaches:
                report["comparisons"][f"{model}: {a} minus {b}"] = compare(rows, model, a, b)
    print(json.dumps(report, indent=1))
    if args.save:
        args.save.write_text(json.dumps(report, indent=1) + "\n")
    if args.failures:
        for r in sorted(rows, key=lambda r: (r["id"], r["approach"])):
            last = final(r, 3)
            if not last["correct"]:
                print("\n", r["id"], r["approach"], r["label"], "->", last["kind"], last["error"][:200])
                print("  ", last["reply"][:900])


if __name__ == "__main__":
    main()
