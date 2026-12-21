"""Runs a checked plan and packages the result with its evidence."""

from dataclasses import asdict, dataclass, field
from decimal import Decimal
from pathlib import Path

import duckdb

from siteproof.compiler import compile_plan
from siteproof.plan import Query

MAX_ROWS = 500


@dataclass
class Result:
    columns: list[str]
    rows: list[list]
    answer: str
    reading: str
    sql: str
    steps: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _plain(value):
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float):
        return round(value, 4)
    return value if value is None or isinstance(value, (bool, int, str)) else str(value)


def _say(value) -> str:
    if value is None:
        return "nothing"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:,.1f}"
    return f"{value:,}" if isinstance(value, int) else str(value)


def _answer(columns: list[str], rows: list[list]) -> str:
    """Written by a template, so every number is copied from the result."""
    if not rows:
        return "No rows match."
    if len(rows) == 1:
        return "; ".join(f"{c.replace('_', ' ')}: {_say(v)}" for c, v in zip(columns, rows[0], strict=True)) + "."
    first = ", ".join(f"{c.replace('_', ' ')} {_say(v)}" for c, v in zip(columns, rows[0], strict=True))
    return f"{len(rows)} rows. First row: {first}."


class Engine:
    def __init__(self, database: str | Path):
        settings = {"enable_external_access": "false", "memory_limit": "512MB", "lock_configuration": "true"}
        self.con = duckdb.connect(str(database), read_only=True, config=settings)

    def run(self, plan: Query, evidence: bool = True, max_rows: int = MAX_ROWS) -> Result:
        compiled = compile_plan(plan)
        con = self.con.cursor()
        body, params = compiled.sql()
        sql = f"{body}\n{compiled.final}"
        rows = [[_plain(v) for v in r] for r in con.execute(f"{sql} LIMIT {max_rows + 1}", params).fetchall()]
        notes = []
        if len(rows) > max_rows:
            rows = rows[:max_rows]
            notes.append(f"Only the first {max_rows} rows are shown.")
        columns = list(compiled.columns)
        result = Result(columns, rows, _answer(columns, rows), plan.reading, sql, notes=notes)
        if evidence:
            self._trace(con, compiled, result)
        return result

    def _trace(self, con, compiled, result: Result) -> None:
        """Re-run each stage on its own, to show what every step did to the table."""
        for i, stage in enumerate(compiled.stages):
            body, params = compiled.sql(i)
            count = con.execute(f"{body}\nSELECT COUNT(*) FROM s{i}", params).fetchone()[0]
            result.steps.append({"text": stage.text, "rows": count})
            if stage.text.startswith("Look up each page's crawl facts"):
                unknown = con.execute(
                    f"{body}\nSELECT path FROM s{i} WHERE NOT crawled ORDER BY path", params
                ).fetchall()
                if unknown:
                    paths = ", ".join(p for (p,) in unknown[:5])
                    result.notes.append(
                        f"{len(unknown)} pages with traffic were never crawled ({paths}), so nothing is known about their content."
                    )
