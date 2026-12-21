"""Every plan here is written by hand and checked against separately written SQL. No AI is involved."""

import duckdb
import pytest
from pydantic import ValidationError

from research.typed_plan.compiler import PlanError, compile_plan
from research.typed_plan.engine import Engine
from research.typed_plan.plan import parse

JUNE = {"last_days": 30}
MAY = {"last_days": 30, "skip_days": 30}
VIEWS = {"source": "traffic", "period": JUNE, "by": ["path"], "metrics": ["views"]}
PAGES = {"source": "pages"}
FACTS = {"op": "add_page_facts"}
NO_DESCRIPTION = {"op": "filter", "where": [{"field": "description", "test": "missing"}]}
BUSIEST = {"op": "rank", "by": [{"field": "views", "direction": "highest_first"}], "keep": 10}


def plan(start, *steps):
    return parse({"kind": "query", "reading": "test", "start": start, "steps": list(steps)})


def show(*columns):
    return {"op": "show", "columns": list(columns)}


def where(field, test, value=None):
    return {"field": field, "test": test, "value": value}


@pytest.fixture(scope="module")
def engine(shop):
    return Engine(shop)


V = "v AS (SELECT path, SUM(views) AS views FROM traffic WHERE date >= '2026-06-01' GROUP BY 1)"
CASES = {
    "rank then filter": (
        plan(VIEWS, BUSIEST, FACTS, NO_DESCRIPTION, show("path")),
        f"WITH {V}, t AS (SELECT * FROM v ORDER BY views DESC, path LIMIT 10) "
        "SELECT path FROM t JOIN pages USING (path) WHERE description IS NULL ORDER BY views DESC, path",
    ),
    "filter then rank": (
        plan(VIEWS, FACTS, NO_DESCRIPTION, BUSIEST, show("path")),
        f"WITH {V} SELECT path FROM v JOIN pages USING (path) WHERE description IS NULL ORDER BY views DESC, path LIMIT 10",
    ),
    "one page by day": (
        plan(
            {
                "source": "traffic",
                "period": {"last_days": 14},
                "by": ["date"],
                "metrics": ["views", "sessions"],
                "where": [where("path", "=", "/pricing")],
            }
        ),
        "SELECT date::VARCHAR, SUM(views), SUM(entrances) FROM traffic WHERE path = '/pricing' AND date > '2026-06-16' GROUP BY date ORDER BY date",
    ),
    "compare periods": (
        plan(
            {
                "source": "traffic",
                "period": JUNE,
                "compare_to": MAY,
                "metrics": ["views"],
                "where": [where("path", "=", "/")],
            }
        ),
        "WITH x AS (SELECT SUM(views) FILTER (date >= '2026-06-01') a, SUM(views) FILTER (date BETWEEN '2026-05-02' AND '2026-05-31') b "
        "FROM traffic WHERE path = '/') SELECT a, b, a - b, 100.0 * (a - b) / b FROM x",
    ),
    "percent of pages": (
        plan(
            PAGES,
            {"op": "aggregate", "measures": [{"name": "p", "fn": "percent", "where": [where("indexable", "=", True)]}]},
        ),
        "SELECT AVG(CASE WHEN indexable THEN 100.0 ELSE 0 END) FROM pages",
    ),
    "share of views on uncrawled pages": (
        plan(
            VIEWS,
            FACTS,
            {
                "op": "aggregate",
                "measures": [{"name": "p", "fn": "percent", "field": "views", "where": [where("crawled", "=", False)]}],
            },
        ),
        f"WITH {V} SELECT 100.0 * SUM(views) FILTER (path NOT IN (SELECT path FROM pages)) / SUM(views) FROM v",
    ),
    "pages nobody visits": (
        plan(
            PAGES,
            {"op": "add_traffic", "period": JUNE, "metrics": ["views"]},
            {"op": "filter", "where": [where("views", "=", 0)]},
            show("path"),
        ),
        f"WITH {V} SELECT path FROM pages WHERE path NOT IN (SELECT path FROM v) ORDER BY path",
    ),
    "group by section": (
        plan(
            PAGES,
            {
                "op": "aggregate",
                "by": ["section"],
                "measures": [{"name": "n", "fn": "count"}, {"name": "w", "fn": "avg", "field": "word_count"}],
            },
        ),
        "SELECT section, COUNT(*), AVG(word_count) FROM pages GROUP BY 1 ORDER BY 1",
    ),
    "either condition": (
        plan(
            PAGES,
            {
                "op": "filter",
                "where": [
                    {"any": [where("title", "missing"), where("load_ms", ">", 3000)]},
                    where("section", "!=", "blog"),
                ],
            },
            show("path"),
        ),
        "SELECT path FROM pages WHERE (title IS NULL OR load_ms > 3000) AND section <> 'blog' ORDER BY path",
    ),
    "channel shares": (
        plan(
            {"source": "traffic", "period": JUNE, "by": ["channel"], "metrics": ["sessions"]},
            {"op": "percent_of_total", "field": "sessions", "name": "share"},
            {"op": "rank", "by": [{"field": "share", "direction": "highest_first"}]},
        ),
        "SELECT channel, SUM(entrances), 100.0 * SUM(entrances) / SUM(SUM(entrances)) OVER () FROM traffic WHERE date >= '2026-06-01' GROUP BY 1 ORDER BY 2 DESC",
    ),
    "average daily users": (
        plan(
            {"source": "site_daily", "period": JUNE},
            {"op": "aggregate", "measures": [{"name": "u", "fn": "avg", "field": "users"}]},
        ),
        "SELECT AVG(users) FROM site_daily WHERE date >= '2026-06-01'",
    ),
    "top fifth": (
        plan(
            VIEWS,
            {"op": "rank", "by": [{"field": "views", "direction": "highest_first"}], "keep_percent": 20},
            show("path"),
        ),
        f"WITH {V} SELECT path FROM v ORDER BY views DESC, path LIMIT (SELECT CEIL(COUNT(*) * 0.2)::INT FROM v)",
    ),
    "calculated": (
        plan(
            {"source": "traffic", "period": JUNE, "metrics": ["views"]},
            {"op": "calculate", "name": "daily", "left": "views", "operator": "/", "right": 30},
            show("daily"),
        ),
        "SELECT SUM(views) / 30.0 FROM traffic WHERE date >= '2026-06-01'",
    ),
    "flag then group": (
        plan(
            VIEWS,
            FACTS,
            {"op": "flag", "name": "slow", "where": [where("load_ms", ">", 3000)]},
            {"op": "filter", "where": [where("crawled", "=", True)]},
            {"op": "aggregate", "by": ["slow"], "measures": [{"name": "v", "fn": "sum", "field": "views"}]},
        ),
        f"WITH {V} SELECT load_ms > 3000, SUM(views) FROM v JOIN pages USING (path) GROUP BY 1 ORDER BY 1",
    ),
    "rank twice": (  # found by the accuracy test, not by us
        plan(
            VIEWS,
            BUSIEST,
            FACTS,
            {"op": "rank", "by": [{"field": "load_ms", "direction": "highest_first"}], "keep": 3},
            show("path"),
        ),
        f"WITH {V}, t AS (SELECT * FROM v ORDER BY views DESC, path LIMIT 10) SELECT path FROM t LEFT JOIN pages "
        "USING (path) ORDER BY load_ms DESC NULLS LAST, path LIMIT 3",
    ),
    "months": (
        plan(
            {
                "source": "traffic",
                "period": {"start": "2026-01-01", "end": "2026-06-30"},
                "by": ["month"],
                "metrics": ["seconds_per_view"],
            }
        ),
        "SELECT strftime(date, '%Y-%m'), SUM(engaged_seconds) * 1.0 / SUM(views) FROM traffic GROUP BY 1 ORDER BY 1",
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_matches_independent_sql(name, engine, con):
    query, sql = CASES[name]
    got, want = engine.run(query).rows, con.execute(sql).fetchall()
    assert len(got) == len(want) > 0
    for mine, theirs in zip(got, want, strict=True):
        expected = [v if v is None or isinstance(v, str) else pytest.approx(float(v), abs=1e-3) for v in theirs]
        assert mine == expected


def test_look_alike_questions_differ(engine):
    a, b = (engine.run(CASES[n][0]).rows for n in ("rank then filter", "filter then rank"))
    assert len(a) < len(b) == 10


def test_never_crawled_is_not_missing(engine):
    result = engine.run(plan(VIEWS, FACTS, NO_DESCRIPTION, show("path")))
    assert "/sale" not in {r[0] for r in result.rows}
    assert "never crawled" in " ".join(result.notes)


def test_adding_page_facts_keeps_totals(engine):
    total = {"op": "aggregate", "measures": [{"name": "t", "fn": "sum", "field": "views"}]}
    assert engine.run(plan(VIEWS, total)).rows == engine.run(plan(VIEWS, FACTS, total)).rows


@pytest.mark.parametrize(
    "start, steps, message",
    [
        (
            {"source": "site_daily", "period": JUNE},
            [{"op": "aggregate", "measures": [{"name": "u", "fn": "sum", "field": "users"}]}],
            "can't be added up",
        ),
        (PAGES, [{"op": "filter", "where": [where("bounce_rate", ">", 5)]}], "no field 'bounce_rate'"),
        (PAGES, [{"op": "filter", "where": [where("section", "=", "news")]}], "not a known section"),
        (PAGES, [{"op": "filter", "where": [where("title", ">", 5)]}], "text field"),
        (VIEWS, [show("path"), BUSIEST], "must be the last step"),
        ({**VIEWS, "by": ["channel"]}, [FACTS], "need a 'path'"),
        (
            {**VIEWS, "by": ["path", "channel"]},
            [{"op": "add_traffic", "period": JUNE, "metrics": ["sessions"]}],
            "one row per path",
        ),
        (VIEWS, [FACTS, show("path", "description"), NO_DESCRIPTION], "must be the last step"),
        (
            VIEWS,
            [FACTS, {"op": "aggregate", "by": ["description"], "measures": [{"name": "n", "fn": "count"}]}],
            "never crawled",
        ),
        (PAGES, [{"op": "calculate", "name": "crawled", "left": 0, "operator": "+", "right": 0}], "reserved"),
    ],
)
def test_impossible_plans_are_refused(start, steps, message):
    with pytest.raises(PlanError, match=message):
        compile_plan(plan(start, *steps))


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "query", "reading": "x", "start": {**VIEWS, "period": {"start": "2025-01-01", "end": "2025-02-01"}}},
        {"kind": "query", "reading": "x", "start": VIEWS, "steps": [], "sql": "DROP TABLE pages"},
        {"kind": "query", "reading": "x", "start": PAGES, "steps": [{"op": "python", "code": "1"}]},
        {
            "kind": "query",
            "reading": "x",
            "start": PAGES,
            "steps": [{"op": "calculate", "name": 'a" FROM x; --', "left": 1, "operator": "+", "right": 1}],
        },
    ],
)
def test_malformed_plans_are_refused(bad):
    with pytest.raises(ValidationError):
        parse(bad)


def test_values_are_never_part_of_the_sql(engine):
    attack = "x'; DROP TABLE pages; --"
    query = plan(PAGES, {"op": "filter", "where": [where("path", "=", attack)]})
    result = engine.run(query)
    assert result.rows == [] and "DROP" not in result.sql


def test_app_database_cannot_read_files(shop):
    with pytest.raises(duckdb.Error):
        Engine(shop).con.execute("SELECT * FROM read_text('/etc/hosts')")


def test_uncrawled_pages_are_not_counted_as_another_section(engine):
    by_section = {"op": "aggregate", "by": ["section"], "measures": [{"name": "n", "fn": "count"}]}
    rows = engine.run(plan(VIEWS, FACTS, by_section, {"op": "filter", "where": [where("section", "!=", "blog")]})).rows
    assert {r[0] for r in rows} == {"home", "product", "category", "info"}


def test_row_limit_is_a_setting(engine, shop):
    every_day = plan({**VIEWS, "by": ["path", "date"]})
    assert len(engine.run(every_day).rows) == 500 and "first 500" in engine.run(every_day).notes[-1]
    assert len(Engine(shop, exact=True, max_rows=2000).run(every_day).rows) > 1400
    with pytest.raises(PlanError, match="more than 100 rows"):
        Engine(shop, exact=True, max_rows=100).run(every_day)
