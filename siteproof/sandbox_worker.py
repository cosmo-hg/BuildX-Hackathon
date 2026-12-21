"""Runs inside the box. Reads one SQL statement from stdin and prints the result as JSON."""

import json
import os
import resource
import sys
import threading
import time

import duckdb

MAX_ROWS = 2000
MAX_BYTES = 2_000_000
MAX_MEMORY = 1_000_000_000


def watch_memory() -> None:
    """macOS ignores the usual memory limits, so stop the whole process if it grows too large."""
    while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss < MAX_MEMORY:
        time.sleep(0.05)
    os._exit(9)


def main() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    threading.Thread(target=watch_memory, daemon=True).start()
    con = duckdb.connect(
        sys.argv[1],
        read_only=True,
        config={
            "enable_external_access": "false",
            "autoinstall_known_extensions": "false",
            "autoload_known_extensions": "false",
            "memory_limit": "512MB",
            "threads": "2",
            "temp_directory": "",
        },
    )
    con.execute("SET lock_configuration = true")
    try:
        statements = duckdb.extract_statements(sys.stdin.read())
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise ValueError("exactly one SELECT statement is allowed")
        cursor = con.execute(statements[0])
        rows = cursor.fetchmany(MAX_ROWS + 1)
        if len(rows) > MAX_ROWS:
            raise ValueError(f"more than {MAX_ROWS} rows")
        out = {"columns": [d[0] for d in cursor.description], "rows": rows}
    except Exception as error:  # reported to the caller as data, because the SQL is untrusted input
        out = {"error": f"{type(error).__name__}: {error}"[:600]}
    text = json.dumps(out, default=lambda v: float(v) if type(v).__name__ == "Decimal" else str(v))
    print(text if len(text) <= MAX_BYTES else json.dumps({"error": "the result is too large"}))


if __name__ == "__main__":
    main()
