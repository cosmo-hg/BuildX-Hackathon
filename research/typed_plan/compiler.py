"""Checks a plan against the catalogue and turns it into SQL.

Every identifier in the SQL comes from this file or the catalogue. Every value from the plan is a bound
parameter. A plan that doesn't make sense raises PlanError with a message the AI can act on. Nothing is
dropped or corrected quietly.
"""

from dataclasses import dataclass, field, replace

from research.typed_plan.plan import (
    AddPageFacts,
    AddTraffic,
    Aggregate,
    AnyOf,
    Calculate,
    Condition,
    Filter,
    Flag,
    FromPages,
    FromSiteDaily,
    FromTraffic,
    PercentOfTotal,
    Period,
    Query,
    Rank,
    Show,
)
from siteproof import catalog

RESERVED = {"crawled", "path"}


class PlanError(ValueError):
    """The plan asks for something that is impossible or unsafe to compute."""


@dataclass(frozen=True)
class Column:
    type: str
    addable: bool = True  # False for distinct users and ratios, which must never be summed
    page_fact: bool = False  # unknown, not missing, when the page was never crawled
    values_from: str | None = None
    null_is_unknown: bool = False  # after grouping, NULL stands for pages never crawled


@dataclass
class Stage:
    text: str  # plain-English description
    sql: str
    params: list


@dataclass
class Compiled:
    stages: list[Stage] = field(default_factory=list)
    columns: dict[str, Column] = field(default_factory=dict)
    keys: list[str] = field(default_factory=list)
    all_crawled: bool = False  # every row is known to be a crawled page
    done: bool = False  # "show" has run. It hides columns that later checks rely on, so nothing may follow
    ordered: bool = False
    final: str = ""

    def sql(self, upto: int | None = None) -> tuple[str, list]:
        """The full query, or the query as it stood after the stage numbered `upto`."""
        stages = self.stages if upto is None else self.stages[: upto + 1]
        parts = [f"s{i} AS (\n{s.sql}\n)" for i, s in enumerate(stages)]
        return "WITH " + ",\n".join(parts), [p for s in stages for p in s.params]


DIMENSION_SQL = {
    "date": "date",
    "path": "path",
    "channel": "channel",
    "device": "device",
    "month": "strftime(date, '%Y-%m')",
    "weekday": "dayname(date)",
}


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _need(columns: dict[str, Column], name: str) -> Column:
    if name not in columns:
        raise PlanError(f"there is no field '{name}' at this point. Available: {', '.join(columns)}")
    return columns[name]


def _add(columns: dict[str, Column], name: str, column: Column) -> None:
    if name in columns:
        raise PlanError(f"a field named '{name}' already exists. Choose another name")
    columns[name] = column


def _condition(columns: dict[str, Column], c: Condition) -> tuple[str, list]:
    column = _need(columns, c.field)
    name = q(c.field)
    guard = '"crawled" AND ' if column.page_fact and "crawled" in columns else ""
    if c.test == "missing":
        return f"({guard}{name} IS NULL)", []
    if c.test == "present":
        return f"({name} IS NOT NULL)", []

    values = c.value if isinstance(c.value, list) else [c.value]
    for value in values:
        kind = "bool" if isinstance(value, bool) else "number" if isinstance(value, (int, float)) else "text"
        if kind != ("text" if column.type == "date" else column.type):
            raise PlanError(f"'{c.field}' is a {column.type} field, so it can't be compared with {value!r}")
        allowed = catalog.VALUES.get(column.values_from or "")
        if allowed and c.test in ("=", "!=", "in") and value not in allowed:
            raise PlanError(f"'{value}' is not a known {column.values_from}. Known: {', '.join(sorted(allowed))}")
    if c.test in ("contains", "starts_with"):
        if column.type != "text":
            raise PlanError(f"'{c.test}' only works on text, and '{c.field}' is a {column.type} field")
        return f"{c.test}(lower({name}), lower(?))", values
    if c.test in (">", ">=", "<", "<=") and column.type not in ("number", "date"):
        raise PlanError(f"'{c.test}' only works on numbers and dates, and '{c.field}' is a {column.type} field")
    mark = "CAST(? AS DATE)" if column.type == "date" else "?"
    if c.test == "in":
        return f"({name} IN ({', '.join([mark] * len(values))}))", values
    if c.test == "!=" and column.null_is_unknown:
        return f"({name} <> {mark})", values
    if c.test == "!=":
        return f"({guard}{name} IS DISTINCT FROM {mark})", values
    return f"({name} {c.test} {mark})", values


def _where(columns: dict[str, Column], where: list) -> tuple[str, list]:
    parts, params = [], []
    for item in where:
        group = item.any if isinstance(item, AnyOf) else [item]
        compiled = [_condition(columns, c) for c in group]
        parts.append("(" + " OR ".join(sql for sql, _ in compiled) + ")")
        params += [p for _, ps in compiled for p in ps]
    return " AND ".join(parts), params


def _say_condition(c: Condition) -> str:
    if c.test in ("missing", "present"):
        return f"{c.field} is {c.test}"
    value = ", ".join(map(str, c.value)) if isinstance(c.value, list) else c.value
    if isinstance(value, bool):
        value = "true" if value else "false"
    return f"{c.field} {c.test.replace('_', ' ')} {value}"


def _say_where(where: list) -> str:
    return " and ".join(
        "(" + " or ".join(map(_say_condition, w.any)) + ")" if isinstance(w, AnyOf) else _say_condition(w)
        for w in where
    )


def _traffic(period: Period, compare_to: Period | None, where: list, by: list[str], metrics: list[str]):
    """SQL for traffic totals, plus the columns it produces."""
    if len(set(by)) != len(by) or len(set(metrics)) != len(metrics):
        raise PlanError("the same field is listed twice")
    dimensions = {
        n: Column(f.type, values_from=n if n in catalog.VALUES else None) for n, f in catalog.TRAFFIC_DIMENSIONS.items()
    }
    condition, params = _where(dimensions, where)
    condition = f" AND {condition}" if condition else ""

    def block(p: Period) -> tuple[str, list]:
        select = [f"{DIMENSION_SQL[d]} AS {q(d)}" for d in by]
        for m in metrics:
            sql = catalog.TRAFFIC_METRICS[m][0]
            select.append(f"{f'COALESCE({sql}, 0)' if m in catalog.ADDITIVE_METRICS else sql} AS {q(m)}")
        group = " GROUP BY ALL" if by else ""
        return f"SELECT {', '.join(select)} FROM traffic WHERE date BETWEEN ? AND ?{condition}{group}", [
            *p.bounds(),
            *params,
        ]

    columns = {d: Column("date" if d == "date" else "text", values_from=d if d in catalog.VALUES else None) for d in by}
    for m in metrics:
        columns[m] = Column("number", addable=m in catalog.ADDITIVE_METRICS)
    sql, all_params = block(period)
    if compare_to is None:
        return sql, all_params, columns

    if {"date", "month", "weekday"} & set(by):
        raise PlanError("compare_to can't be combined with grouping by date, month or weekday")
    before, before_params = block(compare_to)
    select = [f"COALESCE(a.{q(d)}, b.{q(d)}) AS {q(d)}" for d in by]
    for m in metrics:
        addable = m in catalog.ADDITIVE_METRICS
        new, old = (f"COALESCE({t}.{q(m)}, 0)" if addable else f"{t}.{q(m)}" for t in "ab")
        select += [
            f"{new} AS {q(m)}",
            f"{old} AS {q(m + '_before')}",
            f"{new} - {old} AS {q(m + '_change')}",
            f"100.0 * ({new} - {old}) / NULLIF({old}, 0) AS {q(m + '_change_percent')}",
        ]
        columns[m + "_before"] = columns[m + "_change"] = Column("number", addable=addable)
        columns[m + "_change_percent"] = Column("number", addable=False)
    on = " AND ".join(f"a.{q(d)} = b.{q(d)}" for d in by) or "TRUE"
    return (
        f"SELECT {', '.join(select)}\nFROM ({sql}) a\nFULL JOIN ({before}) b ON {on}",
        all_params + before_params,
        columns,
    )


def _say_traffic(step) -> str:
    text = f"{', '.join(step.metrics)} for {step.period}"
    if step.compare_to:
        text += f", compared with {step.compare_to}"
    if step.where:
        text += f", where {_say_where(step.where)}"
    return text


def _measure(columns: dict[str, Column], m) -> tuple[str, list, Column]:
    condition, params = _where(columns, m.where)
    only = f" FILTER (WHERE {condition})" if condition else ""
    if m.fn == "count":
        return f"COUNT(*){only}", params, Column("number")
    if m.field is not None:
        column = _need(columns, m.field)
        dates_ok = m.fn in ("min", "max") and column.type == "date"
        if column.type != "number" and not dates_ok:
            raise PlanError(f"{m.fn} needs a number, and '{m.field}' is a {column.type} field")
        if m.fn in ("sum", "percent") and not column.addable:
            raise PlanError(
                f"'{m.field}' can't be added up. Daily users count the same person again each day, and ratios "
                "must be recalculated from totals"
            )
    if m.fn == "percent":
        whole = "COUNT(*)" if m.field is None else f"SUM({q(m.field)})"
        return f"100.0 * COALESCE({whole}{only}, 0) / NULLIF({whole}, 0)", params, Column("number", addable=False)
    if m.fn == "sum":
        return f"COALESCE(SUM({q(m.field)}){only}, 0)", params, Column("number")
    kept = m.fn in ("min", "max")
    return (
        f"{m.fn.upper()}({q(m.field)}){only}",
        params,
        replace(columns[m.field], addable=False) if kept else Column("number", addable=False),
    )


def compile_plan(plan: Query) -> Compiled:
    out = Compiled()
    start = plan.start
    if isinstance(start, FromPages):
        out.columns = {
            n: Column(f.type, page_fact=n != "path", values_from=n if n in catalog.VALUES else None)
            for n, f in catalog.PAGE_FIELDS.items()
        }
        out.keys = ["path"]
        out.all_crawled = True
        out.stages.append(Stage("Start with every crawled page", "SELECT * FROM pages", []))
    elif isinstance(start, FromSiteDaily):
        out.columns = {n: Column(f.type, addable=n != "users") for n, f in catalog.SITE_DAILY_FIELDS.items()}
        out.keys = ["date"]
        out.stages.append(
            Stage(
                f"Start with daily user counts for {start.period}",
                "SELECT date, users, new_users FROM site_daily WHERE date BETWEEN ? AND ?",
                [*start.period.bounds()],
            )
        )
    elif isinstance(start, FromTraffic):
        sql, params, out.columns = _traffic(start.period, start.compare_to, start.where, start.by, start.metrics)
        out.keys = list(start.by)
        each = f", for each {' and '.join(start.by)}" if start.by else ", as one total"
        out.stages.append(Stage(f"Add up {_say_traffic(start)}{each}", sql, params))
    for number, step in enumerate(plan.steps, 1):
        try:
            _apply(out, step)
        except PlanError as error:
            raise PlanError(f"step {number} ({step.op}): {error}") from None
    _finish(out)
    return out


def _apply(out: Compiled, step) -> None:
    before = f"s{len(out.stages) - 1}"
    columns = out.columns
    if out.done:
        raise PlanError("'show' must be the last step")
    if getattr(step, "name", None) in RESERVED or any(m.name in RESERVED for m in getattr(step, "measures", [])):
        raise PlanError(f"these names are reserved: {', '.join(sorted(RESERVED))}")

    if isinstance(step, Filter):
        out.all_crawled |= any(
            isinstance(w, Condition) and (w.field, w.test, w.value) == ("crawled", "=", True) for w in step.where
        )
        sql, params = _where(columns, step.where)
        out.stages.append(
            Stage(f"Keep only rows where {_say_where(step.where)}", f"SELECT * FROM {before} WHERE {sql}", params)
        )

    elif isinstance(step, AddPageFacts):
        if "path" not in columns:
            raise PlanError("page facts need a 'path' field, so group the traffic by path first")
        if "title" in columns:
            raise PlanError("page facts are already here")
        facts = [n for n in catalog.PAGE_FIELDS if n != "path"]
        for n in facts:
            _add(
                columns,
                n,
                Column(catalog.PAGE_FIELDS[n].type, page_fact=True, values_from=n if n in catalog.VALUES else None),
            )
        _add(columns, "crawled", Column("bool"))
        picked = ", ".join(f"p.{q(n)}" for n in facts)
        sql = (
            f"SELECT t.*, {picked}, p.path IS NOT NULL AS crawled\nFROM {before} t LEFT JOIN pages p ON p.path = t.path"
        )
        out.stages.append(Stage("Look up each page's crawl facts", sql, []))

    elif isinstance(step, AddTraffic):
        if out.keys != ["path"]:
            raise PlanError("traffic can only be added to a table with exactly one row per path")
        sql, params, new = _traffic(step.period, step.compare_to, step.where, ["path"], step.metrics)
        picked = []
        for name, column in new.items():
            if name == "path":
                continue
            _add(columns, name, column)
            picked.append(f"COALESCE(v.{q(name)}, 0) AS {q(name)}" if column.addable else f"v.{q(name)}")
        sql = f"SELECT t.*, {', '.join(picked)}\nFROM {before} t LEFT JOIN ({sql}) v ON v.path = t.path"
        out.stages.append(Stage(f"Look up {_say_traffic(step)}", sql, params))

    elif isinstance(step, Rank):
        order = []
        for key in step.by:
            _need(columns, key.field)
            order.append(f"{q(key.field)} {'DESC' if key.direction == 'highest_first' else 'ASC'} NULLS LAST")
        order += [f"{q(k)} ASC NULLS LAST" for k in out.keys if k not in {s.field for s in step.by}]
        star = "* EXCLUDE (_order)" if out.ordered else "*"
        # The window is repeated below because QUALIFY would read "_order" as the previous ranking's column.
        position = f"ROW_NUMBER() OVER (ORDER BY {', '.join(order)})"
        sql = f"SELECT {star}, {position} AS _order FROM {before}"
        params: list = []
        if step.keep is not None:
            sql += f" QUALIFY {position} <= ?"
            params = [step.keep]
        elif step.keep_percent is not None:
            sql += f" QUALIFY {position} <= CEIL(COUNT(*) OVER () * ? / 100.0)"
            params = [step.keep_percent]
        out.ordered = True
        by = ", then ".join(f"{k.field} ({k.direction.replace('_', ' ')})" for k in step.by)
        kept = (
            f", keep the first {step.keep}"
            if step.keep
            else f", keep the first {step.keep_percent:g}%"
            if step.keep_percent
            else ""
        )
        out.stages.append(Stage(f"Order by {by}{kept}", sql, params))

    elif isinstance(step, Aggregate):
        unclear = {"title", "description"} & set(step.by)
        if unclear and not out.all_crawled and "crawled" not in step.by:
            raise PlanError(
                f"grouping by {', '.join(sorted(unclear))} would mix pages that lack it with pages never crawled. "
                "First filter to crawled = true, or use 'flag'"
            )
        new: dict[str, Column] = {}
        select, params = [], []
        for name in step.by:
            column = _need(columns, name)
            _add(new, name, column)
            select.append(q(name))
        for m in step.measures:
            sql, ps, column = _measure(columns, m)
            _add(new, m.name, column)
            select.append(f"{sql} AS {q(m.name)}")
            params += ps
        group = f" GROUP BY {', '.join(map(q, step.by))}" if step.by else ""
        said = ", ".join(
            f"{m.name} ({m.fn}{' of ' + m.field if m.field else ''}{' where ' + _say_where(m.where) if m.where else ''})"
            for m in step.measures
        )
        out.stages.append(
            Stage(
                f"Work out {said}" + (f" for each {' and '.join(step.by)}" if step.by else ""),
                f"SELECT {', '.join(select)} FROM {before}{group}",
                params,
            )
        )
        if "crawled" in columns and "crawled" not in new:
            new = {n: replace(c, page_fact=False, null_is_unknown=c.page_fact) for n, c in new.items()}
        out.columns, out.keys, out.ordered = new, list(step.by), False

    elif isinstance(step, Calculate):
        sides, params = [], []
        for side in (step.left, step.right):
            if isinstance(side, str):
                if _need(columns, side).type != "number":
                    raise PlanError(f"'{side}' is not a number")
                sides.append(q(side))
            else:
                sides.append("CAST(? AS DOUBLE)")
                params.append(side)
        right = f"NULLIF({sides[1]}, 0)" if step.operator == "/" else sides[1]
        left = f"{sides[0]} * 1.0" if step.operator == "/" else sides[0]
        parts = [columns[s] for s in (step.left, step.right) if isinstance(s, str)]
        addable = step.operator in "+-" and len(parts) == 2 and all(p.addable for p in parts)
        _add(columns, step.name, Column("number", addable=addable))
        out.stages.append(
            Stage(
                f"Calculate {step.name} = {step.left} {step.operator} {step.right}",
                f"SELECT *, {left} {step.operator} {right} AS {q(step.name)} FROM {before}",
                params,
            )
        )

    elif isinstance(step, Flag):
        sql, params = _where(columns, step.where)
        known = (
            f"CASE WHEN crawled THEN COALESCE({sql}, FALSE) END" if "crawled" in columns else f"COALESCE({sql}, FALSE)"
        )
        _add(columns, step.name, Column("bool"))
        out.stages.append(
            Stage(
                f"Mark each row as {step.name} when {_say_where(step.where)}",
                f"SELECT *, {known} AS {q(step.name)} FROM {before}",
                params,
            )
        )

    elif isinstance(step, PercentOfTotal):
        column = _need(columns, step.field)
        if column.type != "number" or not column.addable:
            raise PlanError(f"'{step.field}' can't be added up, so a share of its total has no meaning")
        _add(columns, step.name, Column("number", addable=False))
        out.stages.append(
            Stage(
                f"Work out each row's share of all {step.field} in the table so far",
                f"SELECT *, 100.0 * {q(step.field)} / NULLIF(SUM({q(step.field)}) OVER (), 0) AS {q(step.name)} FROM {before}",
                [],
            )
        )

    elif isinstance(step, Show):
        if len(set(step.columns)) != len(step.columns):
            raise PlanError("the same field is listed twice")
        kept = {n: _need(columns, n) for n in step.columns}
        hidden = [k for k in out.keys if k not in kept]
        if hidden and not out.ordered:
            # Fix the order while the keys are still visible, so results never come back shuffled.
            order = ", ".join(f"{q(k)} NULLS LAST" for k in out.keys)
            extra, out.ordered = f", ROW_NUMBER() OVER (ORDER BY {order}) AS _order", True
        else:
            extra = ", _order" if out.ordered else ""
        out.columns, out.keys, out.done = kept, [k for k in out.keys if k in kept], True
        out.stages.append(
            Stage(
                f"Show {', '.join(step.columns)}", f"SELECT {', '.join(map(q, step.columns))}{extra} FROM {before}", []
            )
        )


def _finish(out: Compiled) -> None:
    order = "_order" if out.ordered else ", ".join(f"{q(k)} NULLS LAST" for k in out.keys)
    sql = f"SELECT {', '.join(map(q, out.columns))} FROM s{len(out.stages) - 1}"
    out.final = sql + (f" ORDER BY {order}" if order else "")
