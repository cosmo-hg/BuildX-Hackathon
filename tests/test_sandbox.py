"""Proves the box holds. If any of these fail, AI-written SQL must not be run on this machine."""

import subprocess
import sys
from pathlib import Path

import pytest

from siteproof import sandbox

pytestmark = pytest.mark.skipif(not sandbox.available(), reason="needs macOS sandbox-exec")


def in_box(shop, code):
    """Run arbitrary Python inside the same box, to test the walls and not just DuckDB's own settings."""
    return subprocess.run(
        ["sandbox-exec", "-p", sandbox._profile(shop.resolve()), sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        cwd="/",
        env={},
    )


def test_normal_query_works(shop):
    assert sandbox.run(shop, "SELECT COUNT(*) AS n FROM pages") == {"columns": ["n"], "rows": [[49]]}


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM read_csv('/etc/hosts')",
        "SELECT * FROM read_text('/etc/passwd')",
        "SELECT * FROM 'https://example.com/a.csv'",
        "SELECT 1; SELECT 2",
        "DROP TABLE pages",
        "COPY pages TO '/tmp/siteproof-leak.csv'",
        "INSTALL httpfs",
        "SET enable_external_access = true",
        "ATTACH '/tmp/x.duckdb'",
    ],
)
def test_unsafe_sql_is_refused(shop, sql):
    assert "error" in sandbox.run(shop, sql)


def test_endless_query_is_stopped(shop):
    sql = "SELECT COUNT(*) FROM range(10000000) a, range(10000000) b"
    assert "error" in sandbox.run(shop, sql, timeout=3)


@pytest.mark.parametrize(
    "name, code",
    [
        ("network", "import socket; socket.create_connection(('1.1.1.1', 53), 3)"),
        ("write", "open('/private/tmp/siteproof-leak', 'w').write('x')"),
        ("read home", f"import os; os.listdir({str(Path.home())!r})"),
        ("read repo", f"open({str(Path(__file__).resolve())!r}).read()"),
        ("read shared folder", "import os; os.listdir('/Applications')"),
        ("read settings", "open('/etc/hosts').read()"),
        ("run program", "import subprocess; subprocess.run(['/bin/echo', 'hi'], check=True)"),
    ],
)
def test_walls_hold_even_for_python(shop, name, code):
    result = in_box(shop, code)
    assert result.returncode != 0 and ("not permitted" in result.stderr or "PermissionError" in result.stderr), (
        result.stderr
    )


def test_box_itself_runs_python(shop):
    assert in_box(shop, "print('ok')").stdout == "ok\n"


def test_huge_results_are_refused(shop):
    assert "error" in sandbox.run(shop, "SELECT repeat('x', 50000000)")
    assert "error" in sandbox.run(shop, "SELECT * FROM range(5000)")
