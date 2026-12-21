"""Asks the model for a plan, checks it, and sends back exact errors at most twice."""

import duckdb
from pydantic import ValidationError

from research.typed_plan import plan as language
from research.typed_plan.compiler import PlanError
from research.typed_plan.engine import Engine
from research.typed_plan.prompts import PLAN
from siteproof.analyst import MAX_REPAIRS, Attempt, Outcome, Unusable, ask, read_json
from siteproof.llm import Model


def explain(error: ValidationError) -> str:
    lines = []
    for item in error.errors()[:6]:
        place = ".".join(str(p) for p in item["loc"] if p not in ("plan", "query")) or "top level"
        lines.append(f"{place}: {item['msg'].removeprefix('Value error, ')}")
    return "\n".join(lines)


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
            raise Unusable(explain(error)) from None
        except (PlanError, duckdb.Error) as error:
            raise Unusable(str(error)) from None

    def ask(self, question: str) -> Outcome:
        return ask(self.model, question, self.instructions, self.use, self.repairs)
