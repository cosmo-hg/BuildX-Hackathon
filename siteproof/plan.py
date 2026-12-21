"""The plan language: what the AI is allowed to ask for. Steps run in the order they are written."""

import re
from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from siteproof.catalog import FIRST_DAY, LAST_DAY

Name = Annotated[str, Field(max_length=60)]
Scalar = bool | int | float | str


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Period(Strict):
    """Either `last_days` (with optional `skip_days`), or both `start` and `end`."""

    last_days: int | None = Field(None, ge=1, le=400)
    skip_days: int = Field(0, ge=0, le=400)
    start: date | None = None
    end: date | None = None

    @model_validator(mode="after")
    def check(self):
        dated = self.start is not None or self.end is not None
        if dated == (self.last_days is not None) or (dated and (self.start is None or self.end is None)):
            raise ValueError("a period needs either last_days, or both start and end")
        if dated and self.skip_days:
            raise ValueError("skip_days only works with last_days")
        first, last = self.bounds()
        if first > last:
            raise ValueError("the period ends before it starts")
        if first < FIRST_DAY or last > LAST_DAY:
            raise ValueError(f"{first} to {last} is outside the data, which covers {FIRST_DAY} to {LAST_DAY}")
        return self

    def bounds(self) -> tuple[date, date]:
        if self.last_days is None:
            return self.start, self.end
        last = LAST_DAY - timedelta(days=self.skip_days)
        return last - timedelta(days=self.last_days - 1), last

    def __str__(self) -> str:
        first, last = self.bounds()
        return f"{first} to {last}" if first != last else str(first)


class Condition(Strict):
    field: Name
    test: Literal["=", "!=", ">", ">=", "<", "<=", "in", "contains", "starts_with", "missing", "present"]
    value: Scalar | list[Scalar] | None = None

    @model_validator(mode="after")
    def check(self):
        if self.test in ("missing", "present"):
            if self.value is not None:
                raise ValueError(f"'{self.test}' takes no value")
        elif self.value is None:
            raise ValueError(f"'{self.test}' needs a value")
        elif isinstance(self.value, list) != (self.test == "in"):
            raise ValueError("use a list with 'in', and a single value with every other test")
        elif isinstance(self.value, list) and not 1 <= len(self.value) <= 50:
            raise ValueError("'in' takes 1 to 50 values")
        return self


class AnyOf(Strict):
    """True when at least one of the conditions is true."""

    any: list[Condition] = Field(min_length=2, max_length=10)


Where = list[Condition | AnyOf]
Dimension = Literal["date", "month", "weekday", "path", "channel", "device"]
Metric = Literal["views", "sessions", "engaged_seconds", "seconds_per_view"]


class FromPages(Strict):
    source: Literal["pages"]


class FromTraffic(Strict):
    source: Literal["traffic"]
    period: Period
    compare_to: Period | None = None
    where: Where = []
    by: list[Dimension] = Field([], max_length=4)
    metrics: list[Metric] = Field(min_length=1, max_length=4)


class FromSiteDaily(Strict):
    source: Literal["site_daily"]
    period: Period


class Filter(Strict):
    op: Literal["filter"]
    where: Where = Field(min_length=1, max_length=12)


class AddPageFacts(Strict):
    op: Literal["add_page_facts"]


class AddTraffic(Strict):
    op: Literal["add_traffic"]
    period: Period
    compare_to: Period | None = None
    where: Where = []
    metrics: list[Metric] = Field(min_length=1, max_length=4)


class SortKey(Strict):
    field: Name
    direction: Literal["highest_first", "lowest_first"]


class Rank(Strict):
    op: Literal["rank"]
    by: list[SortKey] = Field(min_length=1, max_length=3)
    keep: int | None = Field(None, ge=1, le=1000)
    keep_percent: float | None = Field(None, gt=0, le=100)

    @model_validator(mode="after")
    def check(self):
        if self.keep is not None and self.keep_percent is not None:
            raise ValueError("use keep or keep_percent, not both")
        return self


class NewName(Strict):
    name: str

    @field_validator("name")
    @classmethod
    def simple(cls, value):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", value):
            raise ValueError("a new column name must be lower_case letters, digits and underscores")
        return value


class Measure(NewName):
    fn: Literal["count", "sum", "avg", "min", "max", "median", "percent"]
    field: Name | None = None
    where: Where = []

    @model_validator(mode="after")
    def check(self):
        if self.fn == "percent" and not self.where:
            raise ValueError("percent needs a where, saying which rows are counted")
        if self.fn == "count" and self.field:
            raise ValueError("count counts rows, so it takes no field")
        if self.fn not in ("count", "percent") and not self.field:
            raise ValueError(f"{self.fn} needs a field")
        return self


class Aggregate(Strict):
    op: Literal["aggregate"]
    by: list[Name] = Field([], max_length=4)
    measures: list[Measure] = Field(min_length=1, max_length=8)


class Calculate(NewName):
    op: Literal["calculate"]
    left: Name | float
    operator: Literal["+", "-", "*", "/"]
    right: Name | float


class Flag(NewName):
    op: Literal["flag"]
    where: Where = Field(min_length=1, max_length=12)


class PercentOfTotal(NewName):
    op: Literal["percent_of_total"]
    field: Name


class Show(Strict):
    op: Literal["show"]
    columns: list[Name] = Field(min_length=1, max_length=20)


Start = Annotated[FromPages | FromTraffic | FromSiteDaily, Field(discriminator="source")]
Step = Annotated[
    Filter | AddPageFacts | AddTraffic | Rank | Aggregate | Calculate | Flag | PercentOfTotal | Show,
    Field(discriminator="op"),
]


class Query(Strict):
    kind: Literal["query"]
    reading: str = Field(max_length=400)
    start: Start
    steps: list[Step] = Field([], max_length=12)


class Clarify(Strict):
    kind: Literal["clarify"]
    question: str = Field(max_length=400)


class Unsupported(Strict):
    kind: Literal["unsupported"]
    reason: str = Field(max_length=400)


class Envelope(BaseModel):
    plan: Annotated[Query | Clarify | Unsupported, Field(discriminator="kind")]


def parse(data: dict) -> Query | Clarify | Unsupported:
    return Envelope(plan=data).plan
