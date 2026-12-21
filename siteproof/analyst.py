"""Question in, checked answer out. The model writes one query and never sees, or writes, a result."""

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from siteproof.llm import Model, ModelTimeout, Reply
from siteproof.prompts import FEEDBACK, SQL
from siteproof.sandbox import Runner

MAX_REPAIRS = 2
SHAPES = {"query": {"kind", "reading", "sql"}, "clarify": {"kind", "question"}, "unsupported": {"kind", "reason"}}


class Unusable(ValueError):
    """The reply can't be used. The message goes back to the model."""


@dataclass
class Attempt:
    reply: Reply | None
    kind: str | None = None  # query, clarify, unsupported, or None when unusable
    message: str = ""  # how the question was read, what to ask, or why not
    error: str = ""
    result: dict | None = None
    sql: str = ""


@dataclass
class Outcome:
    attempts: list[Attempt] = field(default_factory=list)

    @property
    def last(self) -> Attempt:
        return self.attempts[-1]


def read_json(text: str) -> dict:
    begin, end = text.find("{"), text.rfind("}")
    if begin < 0 or end < begin:
        raise Unusable("the reply contained no JSON object")
    try:
        data = json.loads(text[begin : end + 1])
    except json.JSONDecodeError as error:
        raise Unusable(f"the JSON is invalid: {error}") from None
    if not isinstance(data, dict):
        raise Unusable("the reply must be one JSON object")
    return data


def read_reply(text: str) -> dict:
    data = read_json(text)
    shape = SHAPES.get(data.get("kind")) if isinstance(data.get("kind"), str) else None
    if shape is None or set(data) != shape or not all(isinstance(v, str) and v.strip() for v in data.values()):
        raise Unusable(
            'expected exactly one of these shapes: {"kind": "query", "reading", "sql"}, '
            '{"kind": "clarify", "question"} or {"kind": "unsupported", "reason"}, with text values'
        )
    return data


def ask(model: Model, question: str, instructions: str, use: Callable[[str], Attempt], repairs: int) -> Outcome:
    outcome = Outcome()
    first = conversation = f"Question: {json.dumps(question)}"
    for _ in range(repairs + 1):
        try:
            reply = model.complete(instructions, conversation)
        except ModelTimeout as error:
            error.attempts = outcome.attempts
            raise
        try:
            attempt = use(reply.text)
            attempt.reply = reply
        except Unusable as error:
            attempt = Attempt(reply, error=str(error))
        outcome.attempts.append(attempt)
        if attempt.kind:
            break
        conversation = first + FEEDBACK.format(reply=reply.text[:6000], error=attempt.error)
    return outcome


class Analyst:
    def __init__(self, model: Model, runner: Runner, max_rows: int = 500, steps: bool = True):
        self.model, self.runner, self.max_rows, self.steps = model, runner, max_rows, steps

    def use(self, text: str) -> Attempt:
        data = read_reply(text)
        if data["kind"] != "query":
            return Attempt(None, data["kind"], data.get("question") or data["reason"])
        result = self.runner.run(data["sql"], self.max_rows, self.steps)
        if "error" in result:
            raise Unusable(result["error"])
        return Attempt(None, "query", data["reading"], result=result, sql=data["sql"])

    def ask(self, question: str) -> Outcome:
        return ask(self.model, question, SQL, self.use, MAX_REPAIRS)


def _say(value) -> str:
    if value is None:
        return "nothing"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float) and value:
        digits = 1 if abs(value) >= 100 else 2 if abs(value) >= 1 else 2 - math.floor(math.log10(abs(value)))
        return f"{value:,.{digits}f}"
    if isinstance(value, float):
        return "0"
    return f"{value:,}" if isinstance(value, int) else str(value)


def never_crawled(run: Callable[[str], dict]) -> list[str]:
    """Pages people visit that the crawl missed. Joining traffic to pages can silently drop them."""
    rows = run("SELECT DISTINCT path FROM traffic WHERE path NOT IN (SELECT path FROM pages) ORDER BY path")["rows"]
    return [path for (path,) in rows]


def present(reading: str, sql: str, result: dict, uncrawled: list[str]) -> dict:
    """What the user sees. The sentence is a template, so every number is copied from the result."""
    columns, rows = result["columns"], result["rows"]
    if not rows:
        answer = "No rows match."
    elif len(rows) == 1:
        answer = "; ".join(f"{c.replace('_', ' ')}: {_say(v)}" for c, v in zip(columns, rows[0], strict=True)) + "."
    else:
        answer = f"{len(rows)} rows."
    notes = []
    if uncrawled and {"pages", "traffic"} <= set(result["tables"]):
        notes.append(
            f"{len(uncrawled)} visited pages were never crawled ({', '.join(uncrawled[:5])}). This answer combines traffic "
            "with crawl facts, so check in the SQL whether they were left out."
        )
    return {
        "notes": notes,
        "answer": answer,
        "reading": reading,
        "sql": sql,
        "columns": columns,
        "rows": rows,
        "tables": result["tables"],
        "steps": result.get("steps", []),
        "dates": sorted(set(re.findall(r"\d{4}-\d{2}-\d{2}", sql))),
    }
