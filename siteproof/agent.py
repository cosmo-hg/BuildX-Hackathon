"""Tools for Claude Code, Codex and other agents, over the Model Context Protocol (MCP).

The agent is the AI here, so no model key is needed. It writes the query, and this code checks it and runs it sealed.
"""

import json
import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from siteproof.analyst import never_crawled, present
from siteproof.catalog import RULES, describe_tables
from siteproof.data import build
from siteproof.sandbox import IsolationUnavailable, Runner, find_runner

INSTRUCTIONS = (
    "Answers questions about one website's traffic and page health. Call describe_data once, then run_query. "
    "Tell the user how you read the question along with the numbers. Never estimate a number yourself. "
    "If the definitions say the data can't answer something, say so."
)


def default_database() -> Path:
    return Path(os.getenv("SITEPROOF_DB", str(Path.home() / ".siteproof" / "shop.duckdb")))


def server(database: Path | None = None, runner: Runner | None = None) -> MCPServer:
    database = database or default_database()
    if not database.exists():
        database.parent.mkdir(parents=True, exist_ok=True)
        build(database, keep_raw=False)
    runner = runner or find_runner(database)
    if runner is None:
        raise IsolationUnavailable("AI-written SQL needs macOS, or the sealed worker container (see the README)")
    uncrawled = never_crawled(runner.run)
    app = MCPServer("siteproof", instructions=INSTRUCTIONS, log_level="WARNING")

    @app.tool()
    def describe_data() -> str:
        """The tables, and what every word means here. Read this before calling run_query."""
        return f"TABLES\n{describe_tables()}\n\nDEFINITIONS\n{RULES}\n\nWrite one DuckDB SELECT statement."

    @app.tool()
    def run_query(reading: str, sql: str) -> str:
        """Check and run one SELECT. `reading` is how you understood the question, in one sentence."""
        result = runner.run(sql, steps=True)
        return json.dumps(result if "error" in result else present(reading, sql, result, uncrawled))

    return app
