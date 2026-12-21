"""Talks to the tool server the way Claude Code and Codex do: as a separate process over stdin and stdout."""

import asyncio
import json
import sys

import pytest

mcp = pytest.importorskip("mcp")


def test_agent_can_read_the_guide_and_run_a_plan(shop):
    async def session():
        command = mcp.StdioServerParameters(
            command=sys.executable, args=["-m", "siteproof.cli", "mcp"], env={"SITEPROOF_DB": str(shop)}
        )
        async with mcp.Client(command) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            guide = (await client.call_tool("describe_data", {})).content[0].text
            plan = {"kind": "query", "reading": "x", "start": {"source": "pages"}}
            count = {"op": "aggregate", "measures": [{"name": "n", "fn": "count"}]}
            good = (await client.call_tool("run_plan", {"plan": plan | {"steps": [count]}})).content[0].text
            bad = (await client.call_tool("run_plan", {"plan": plan | {"steps": [{"op": "python"}]}})).content[0].text
            return tools, guide, json.loads(good), json.loads(bad)

    tools, guide, good, bad = asyncio.run(session())
    assert tools == {"describe_data", "run_plan"}
    assert "TABLES" in guide
    assert good["rows"] == [[49]]
    assert "error" in bad
