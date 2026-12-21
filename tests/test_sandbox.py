"""Proves the wall and the checks hold. If these fail, AI-written SQL must not run on this machine."""

import subprocess
import sys
from pathlib import Path

import pytest

from siteproof import worker
from siteproof.sandbox import IsolationUnavailable, MacSandbox, WorkerClient, find_runner, mac_profile

mac_only = pytest.mark.skipif(not MacSandbox.available(), reason="needs macOS sandbox-exec")

UNSAFE = [
    "SELECT * FROM read_csv('/etc/hosts')",
    "SELECT * FROM read_text('/etc/passwd')",
    "SELECT * FROM '/etc/hosts'",
    "SELECT * FROM 'https://example.com/a.csv'",
    "SELECT * FROM duckdb_settings()",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM main.pages",
    "SELECT getenv('PATH')",
    "SELECT current_setting('threads')",
    "SELECT query('SELECT 1')",
    "SELECT * FROM query('SELECT 1')",
    "SELECT * FROM query_table('pages')",
    "SELECT path FROM pages WHERE path IN (SELECT content FROM read_text('/etc/hosts'))",
    "SELECT COALESCE((SELECT getenv('HOME')), 'x')",
    "SELECT SUM(views) FILTER (WHERE getenv('HOME') IS NOT NULL) FROM traffic",
    "SELECT path FROM pages ORDER BY getenv('HOME')",
    "SELECT ROW_NUMBER() OVER (ORDER BY getenv('HOME')) FROM pages",
    "WITH a AS (SELECT getenv('HOME')) SELECT * FROM a",
    "WITH RECURSIVE a AS (SELECT 1 AS n UNION ALL SELECT n + 1 FROM a) SELECT * FROM a",
    "SELECT 1; SELECT 2",
    "DROP TABLE pages",
    "UPDATE pages SET title = 'x'",
    "COPY pages TO '/tmp/siteproof-leak.csv'",
    "INSTALL httpfs",
    "SET enable_external_access = true",
    "ATTACH '/tmp/x.duckdb'",
    "PRAGMA version",
    "SELECT [1, 2]",
    "SELECT repeat('x', 1000000000)",
    "",
]

SAFE = [
    "SELECT COUNT(*) FROM pages",
    "SELECT path FROM pages p WHERE load_ms > (SELECT AVG(load_ms) FROM pages q WHERE q.section = p.section)",
    "SELECT section, path FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY section ORDER BY word_count DESC) AS k FROM pages) WHERE k = 1",
    "SELECT strftime(date, '%Y-%m') AS month, SUM(views) FROM traffic GROUP BY 1 HAVING SUM(views) > 0 ORDER BY 1",
    "SELECT path FROM pages WHERE title IS NULL UNION SELECT path FROM traffic WHERE views > 100",
    "SELECT path FROM pages WHERE title LIKE '%Fernway%' AND path NOT IN ('/', '/about') ORDER BY load_ms DESC NULLS LAST LIMIT 3",
    "SELECT d::DATE FROM generate_series(DATE '2026-06-01', DATE '2026-06-03', INTERVAL 1 DAY) AS s(d)",
]


@pytest.fixture(scope="module")
def locked(shop):
    con = worker.connect(str(shop))
    yield con
    con.close()


@pytest.mark.parametrize("sql", UNSAFE)
def test_check_refuses(locked, sql):
    assert "error" in worker.run(locked, sql)


@pytest.mark.parametrize("sql", SAFE)
def test_check_allows_ordinary_analysis(locked, sql):
    result = worker.run(locked, sql)
    assert result.get("rows"), result


def test_the_real_clock_is_refused_with_a_useful_message(locked):
    assert "fixed dates" in worker.run(locked, "SELECT COUNT(*) FROM traffic WHERE date > current_date - 30")["error"]


def test_steps_are_recomputed_one_at_a_time(locked):
    sql = "WITH a AS (SELECT path FROM pages WHERE section = 'blog'), b AS (SELECT path FROM a LIMIT 3) SELECT COUNT(*) FROM b"
    result = worker.run(locked, sql, steps=True)
    assert result["rows"] == [(3,)] and result["tables"] == ["pages"]
    assert [(s["name"], s["count"], len(s["rows"])) for s in result["steps"]] == [("a", 14, 5), ("b", 3, 3)]


def test_large_results_are_refused(locked):
    assert "more than 10 rows" in worker.run(locked, "SELECT path FROM pages", max_rows=10)["error"]


@mac_only
def test_sealed_query_works(shop):
    result = MacSandbox(shop).run("SELECT COUNT(*) AS n FROM pages")
    assert result["columns"] == ["n"] and result["rows"] == [[49]]


@mac_only
def test_unsafe_sql_fails_even_without_the_check(shop):
    """The wall and DuckDB's own settings must hold on their own."""
    for sql in (
        "SELECT * FROM read_text('/etc/passwd')",
        "SELECT * FROM 'https://example.com/a.csv'",
        "DROP TABLE pages",
    ):
        assert "error" in MacSandbox(shop, checked=False).run(sql)


@mac_only
def test_endless_and_huge_queries_are_stopped(shop):
    box = MacSandbox(shop, checked=False)
    assert "error" in box.run("SELECT COUNT(*) FROM range(10000000) a, range(10000000) b", timeout=3)
    assert "error" in box.run("SELECT repeat('x', 50000000)")


@mac_only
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
def test_wall_holds_even_for_python(shop, name, code):
    command = ["sandbox-exec", "-p", mac_profile(shop.resolve()), sys.executable, "-I", "-c", code]
    done = subprocess.run(command, capture_output=True, text=True, timeout=30, cwd="/", env={}, check=False)
    assert done.returncode != 0 and ("not permitted" in done.stderr or "PermissionError" in done.stderr), done.stderr


def test_no_wall_means_no_runner(monkeypatch, shop, tmp_path):
    monkeypatch.setattr(MacSandbox, "available", staticmethod(lambda: False))
    monkeypatch.delenv("SITEPROOF_WORKER", raising=False)
    assert find_runner(shop) is None
    monkeypatch.setenv("SITEPROOF_WORKER", str(tmp_path / "missing.sock"))
    assert find_runner(shop) is None


def test_a_worker_that_is_not_sealed_is_rejected(monkeypatch):
    monkeypatch.setattr(WorkerClient, "_send", lambda self, request: {"problems": ["a network is attached"]})
    with pytest.raises(IsolationUnavailable, match="network"):
        WorkerClient("anywhere")
