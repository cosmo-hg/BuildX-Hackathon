"""Asks the model for a plan, checks it, and sends back exact errors at most twice."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field

import duckdb
from pydantic import ValidationError

from siteproof import plan as language
from siteproof.compiler import PlanError
from siteproof.engine import Engine, Result
from siteproof.llm import Model, Reply
from siteproof.prompts import FEEDBACK, PLAN

MAX_REPAIRS = 2


class Unusable(ValueError):
    """The reply can't be used. The message goes back to the model."""


@dataclass
class Attempt:
    reply: Reply
    kind: str | None = None  # query, clarify, unsupported, or None when unusable
    message: str = ""
    error: str = ""
    result: Result | None = None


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


def _explain(error: ValidationError) -> str:
    lines = []
    for item in error.errors()[:6]:
        place = ".".join(str(p) for p in item["loc"] if p not in ("plan", "query")) or "top level"
        lines.append(f"{place}: {item['msg'].removeprefix('Value error, ')}")
    return "\n".join(lines)


def ask(model: Model, question: str, instructions: str, use: Callable[[str], Attempt], repairs: int) -> Outcome:
    """The loop shared by both approaches, so they differ only in what a reply means."""
    outcome = Outcome()
    first = conversation = f"Question: {json.dumps(question)}"
    for _ in range(repairs + 1):
        reply = model.complete(instructions, conversation)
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


class Planner:
    def __init__(self, model: Model, engine: Engine, instructions: str = PLAN, repairs: int = MAX_REPAIRS):
        self.model, self.engine, self.instructions, self.repairs = model, engine, instructions, repairs

    def use(self, text: str) -> Attempt:
        try:
            plan = language.parse(read_json(text))
            if isinstance(plan, language.Clarify):
                return Attempt(None, "clarify", plan.question)
            if isinstance(plan, language.Unsupported):
                return Attempt(None, "unsupported", plan.reason)
            return Attempt(None, "query", plan.reading, result=self.engine.run(plan))
        except ValidationError as error:
            raise Unusable(_explain(error)) from None
        except (PlanError, duckdb.Error) as error:
            raise Unusable(str(error)) from None

    def ask(self, question: str) -> Outcome:
        return ask(self.model, question, self.instructions, self.use, self.repairs)
