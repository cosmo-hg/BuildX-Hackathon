"""Decides whether a query may run. Anything not listed here is refused, including things nobody thought of.

This is the second lock, not the only one: the query also runs in a sealed process (see sandbox.py).
DuckDB's own parser reads the query, so there is no second SQL dialect to disagree with.
"""

import json

import duckdb

TABLES = {"pages", "traffic", "site_daily"}

NODES = {
    None: "SELECT_NODE SET_OPERATION_NODE BASE_TABLE JOIN SUBQUERY EMPTY TABLE_FUNCTION EXPRESSION_LIST ORDER_MODIFIER "
    "LIMIT_MODIFIER DISTINCT_MODIFIER ASCENDING DESCENDING ORDER_DEFAULT",
    "BETWEEN": "COMPARE_BETWEEN COMPARE_NOT_BETWEEN",
    "CASE": "CASE_EXPR",
    "CAST": "OPERATOR_CAST",
    "COLUMN_REF": "COLUMN_REF",
    "COMPARISON": "COMPARE_EQUAL COMPARE_NOTEQUAL COMPARE_LESSTHAN COMPARE_GREATERTHAN COMPARE_LESSTHANOREQUALTO "
    "COMPARE_GREATERTHANOREQUALTO COMPARE_DISTINCT_FROM COMPARE_NOT_DISTINCT_FROM",
    "CONJUNCTION": "CONJUNCTION_AND CONJUNCTION_OR",
    "CONSTANT": "VALUE_CONSTANT",
    "FUNCTION": "FUNCTION",
    "OPERATOR": "COMPARE_IN COMPARE_NOT_IN OPERATOR_COALESCE OPERATOR_IS_NULL OPERATOR_IS_NOT_NULL OPERATOR_NOT",
    "STAR": "STAR",
    "SUBQUERY": "SUBQUERY",
    "TYPE": "TYPE",
    "WINDOW": "WINDOW_AGGREGATE WINDOW_ROW_NUMBER WINDOW_RANK WINDOW_RANK_DENSE WINDOW_NTILE WINDOW_PERCENT_RANK "
    "WINDOW_CUME_DIST WINDOW_LAG WINDOW_LEAD WINDOW_FIRST_VALUE WINDOW_LAST_VALUE",
}
ALLOWED_NODES = {(kind, name) for kind, names in NODES.items() for name in names.split()}

TABLE_FUNCTIONS = {"range", "generate_series", "unnest"}
FUNCTIONS = TABLE_FUNCTIONS | set(
    """
    + - * / // % || ~~ !~~ ~~* !~~*
    sum avg count count_star count_if min max median mode quantile_cont quantile_disc stddev stddev_samp var_samp
    arg_max arg_min any_value first last bool_and bool_or
    row_number rank dense_rank ntile percent_rank cume_dist lag lead first_value last_value
    nullif ifnull greatest least round floor ceil ceiling abs trunc sqrt ln power pow sign
    strftime date_trunc date_part datepart year month week day quarter dayofweek isodow weekday dayname monthname
    date_diff datediff date_add date_sub to_days to_weeks to_months to_years make_date last_day
    lower upper length len trim ltrim rtrim contains starts_with prefix suffix ends_with replace substring substr
    split_part left right concat concat_ws regexp_matches regexp_replace regexp_extract string_agg
    """.split()
)
CLOCK = {
    "now",
    "today",
    "current_date",
    "current_timestamp",
    "get_current_timestamp",
    "get_current_time",
    "current_time",
}


class Refused(ValueError):
    """The query is not allowed. The message is sent back to the model."""


def parse(con: duckdb.DuckDBPyConnection, sql: str) -> dict:
    tree = json.loads(con.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    if tree.get("error"):
        raise Refused(f"the SQL could not be read: {tree.get('error_message')}")
    if len(tree["statements"]) != 1:
        raise Refused("exactly one SELECT statement is allowed")
    return tree


def check(tree: dict) -> list[str]:
    """Raise Refused, or return the tables the query reads."""
    named = _named_queries(tree)
    used: set[str] = set()
    todo = [tree["statements"]]
    while todo:
        item = todo.pop()
        if isinstance(item, list):
            todo.extend(item)
            continue
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if isinstance(kind, str) and (item.get("class"), kind) not in ALLOWED_NODES:
            raise Refused(f"this kind of SQL is not allowed: {kind.lower().replace('_', ' ')}")
        for part in ("sample", "at_clause"):
            if item.get(part):
                raise Refused(f"'{part}' is not allowed")
        if kind == "BASE_TABLE":
            name = item["table_name"].lower()
            plain = item["qualified_name"]["path"] == [item["table_name"]]
            if not plain or item["schema_name"] or item["catalog_name"] or name not in TABLES | named:
                raise Refused(f"there is no table '{item['table_name']}'. Tables: {', '.join(sorted(TABLES))}")
            if name in TABLES:
                used.add(name)
        if kind == "COLUMN_REF" and item["column_names"][-1].lower() in CLOCK:  # "current_date" parses as a column
            _refuse_clock(item["column_names"][-1])
        if "function_name" in item:
            _check_function(item)
        if kind == "TABLE_FUNCTION" and (item.get("function") or {}).get("function_name") not in TABLE_FUNCTIONS:
            raise Refused("that table function is not allowed")
        todo.extend(item.values())
    return sorted(used)


def _refuse_clock(name: str) -> None:
    raise Refused(f"'{name}' reads the real clock. Use the fixed dates given in the definitions")


def _check_function(item: dict) -> None:
    name = item["function_name"].lower()
    if name in CLOCK:
        _refuse_clock(name)
    if name not in FUNCTIONS:
        raise Refused(f"the function '{name}' is not allowed")
    if item.get("schema") or item.get("catalog") or item["qualified_name"]["path"] != [item["function_name"]]:
        raise Refused(f"write '{name}' without a schema name")


def _named_queries(tree: dict) -> set[str]:
    names, todo = set(), [tree]
    while todo:
        item = todo.pop()
        if isinstance(item, dict):
            ctes = item.get("cte_map")
            if isinstance(ctes, dict):
                names |= {c["key"].lower() for c in ctes.get("map", [])}
            todo.extend(item.values())
        elif isinstance(item, list):
            todo.extend(item)
    return names


def previews(con: duckdb.DuckDBPyConnection, tree: dict) -> list[tuple[str, str]]:
    """For each named step at the top of the query, SQL that shows that step on its own."""
    ctes = tree["statements"][0]["node"].get("cte_map", {}).get("map", [])
    out = []
    for n, step in enumerate(ctes, 1):
        name = step["key"].replace('"', '""')
        alone = parse(con, f'SELECT * FROM "{name}"')
        alone["statements"][0]["node"]["cte_map"] = {"map": ctes[:n]}
        out.append((step["key"], con.execute("SELECT json_deserialize_sql(?)", [json.dumps(alone)]).fetchone()[0]))
    return out
