"""Tools for Claude Code, Codex and other agents, over the Model Context Protocol (MCP).

The agent is the AI here, so no model key is needed. It writes the plan, and this code checks and runs it.
"""

import json
import os
from pathlib import Path

import duckdb
from mcp.server.mcpserver import MCPServer
from pydantic import ValidationError

from siteproof.compiler import PlanError
from siteproof.data import build
from siteproof.engine import Engine
from siteproof.plan import Query, parse
from siteproof.planner import explain
from siteproof.prompts import PLAN_CONTRAST

INSTRUCTIONS = (
    "Answers questions about one website's traffic and page health. Call describe_data once, write a plan, then "
    "call run_plan. Tell the user the reading and the notes along with the numbers. Never estimate a number yourself."
)


def server(database: Path | None = None) -> MCPServer:
    database = database or Path(os.getenv("SITEPROOF_DB", str(Path.home() / ".siteproof" / "shop.duckdb")))
    if not database.exists():
        database.parent.mkdir(parents=True, exist_ok=True)
        build(database)
    engine = Engine(database)
    app = MCPServer("siteproof", instructions=INSTRUCTIONS, log_level="WARNING")

    @app.tool()
    def describe_data() -> str:
        """The tables, definitions and plan format. Read this before calling run_plan."""
        return PLAN_CONTRAST

    @app.tool()
    def run_plan(plan: dict) -> str:
        """Check and run one plan of kind "query". Returns the rows, every step taken, and notes to pass on."""
        try:
            checked = parse(plan)
            if not isinstance(checked, Query):
                return json.dumps({"error": "Nothing to run. Say this to the user yourself."})
            return json.dumps(engine.run(checked).as_dict())
        except ValidationError as error:
            return json.dumps({"error": explain(error)})
        except (PlanError, duckdb.Error) as error:
            return json.dumps({"error": str(error)})

    return app
