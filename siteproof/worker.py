"""One query, one process. Reads a request from stdin, checks it, runs it, prints JSON, and exits.

Run it through sandbox.py. On its own it has limits and checks, but no wall around it.
"""

import json
import math
import os
import resource
import sys
import threading
import time
from decimal import Decimal

import duckdb

from siteproof.check import Refused, check, parse, previews

MAX_ROWS = 2000
MAX_BYTES = 2_000_000
MAX_MEMORY = 1_000_000_000
PREVIEW_ROWS = 5


def set_limits() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    threading.Thread(target=_watch_memory, daemon=True).start()


def _watch_memory() -> None:
    """macOS ignores the usual memory limits, so stop the whole process if it grows too large."""
    unit = 1 if sys.platform == "darwin" else 1024  # ru_maxrss is bytes on macOS and kilobytes on Linux
    while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit < MAX_MEMORY:
        time.sleep(0.05)
    os._exit(9)


def connect(database: str) -> duckdb.DuckDBPyConnection:
    settings = {
        "enable_external_access": "false",
        "autoinstall_known_extensions": "false",
        "autoload_known_extensions": "false",
        "memory_limit": "512MB",
        "threads": "2",
        "temp_directory": "",
        "lock_configuration": "true",
    }
    return duckdb.connect(database, read_only=True, config=settings)


def run(
    con: duckdb.DuckDBPyConnection, sql: str, max_rows: int = MAX_ROWS, steps: bool = False, checked: bool = True
) -> dict:
    """The result as a table, or {"error": ...}. `checked=False` exists only to measure what the check costs."""
    try:
        tree = parse(con, sql)
        tables = check(tree) if checked else []
        cursor = con.execute(sql)
        rows = cursor.fetchmany(max_rows + 1)
        if len(rows) > max_rows:
            raise Refused(f"the result has more than {max_rows} rows. Ask for fewer")
        if any(isinstance(v, (list, dict, tuple)) for row in rows for v in row):
            raise Refused("every cell must hold one plain value, not a list or a whole row")
        out = {"columns": [d[0] for d in cursor.description], "rows": rows, "tables": tables}
        if steps:
            out["steps"] = [_preview(con, name, alone) for name, alone in previews(con, tree)]
        return out
    except Refused as error:
        return {"error": str(error)}
    except duckdb.Error as error:  # the SQL is untrusted input, so its errors are data
        return {"error": f"{type(error).__name__}: {error}"[:600]}


def _preview(con: duckdb.DuckDBPyConnection, name: str, sql: str) -> dict:
    """Best effort. A step can fail on its own when the whole query is fine, and that must not spoil the answer."""
    try:
        count = con.execute(f"SELECT COUNT(*) FROM ({sql}) AS step").fetchone()[0]
        sample = con.execute(f"SELECT * FROM ({sql}) AS step LIMIT {PREVIEW_ROWS}")
        return {"name": name, "count": count, "columns": [d[0] for d in sample.description], "rows": sample.fetchall()}
    except duckdb.Error:
        return {"name": name, "count": None, "columns": [], "rows": []}


def _plain(value):
    """Decimals become numbers, dates become text, and "not a number" (0/0) becomes empty."""
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value if value is None or isinstance(value, (bool, int, float, str)) else str(value)


def as_json(result: dict) -> str:
    for table in [result, *result.get("steps", [])]:
        if "rows" in table:
            table["rows"] = [[_plain(v) for v in row] for row in table["rows"]]
    text = json.dumps(result, allow_nan=False)
    return text if len(text) <= MAX_BYTES else json.dumps({"error": "the result is too large"})


def main() -> None:
    set_limits()
    request = json.loads(sys.stdin.read())
    checked = "--unchecked" not in sys.argv[2:]
    con = connect(sys.argv[1])
    print(as_json(run(con, request["sql"], request["max_rows"], request["steps"], checked)))


if __name__ == "__main__":
    main()
