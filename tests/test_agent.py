"""Talks to the tool server the way Claude Code and Codex do: as a separate process over stdin and stdout."""

import asyncio
import json
import sys

import pytest

from siteproof.sandbox import MacSandbox

mcp = pytest.importorskip("mcp")


@pytest.mark.skipif(not MacSandbox.available(), reason="needs macOS sandbox-exec")
def test_agent_can_read_the_guide_and_run_a_query(shop):
    async def session():
        command = mcp.StdioServerParameters(
            command=sys.executable, args=["-m", "siteproof.cli", "mcp"], env={"SITEPROOF_DB": str(shop)}
        )
        async with mcp.Client(command) as client:
            tools = {t.name for t in (await client.list_tools()).tools}

            async def call(name, **arguments):
                return (await client.call_tool(name, arguments)).content[0].text

            guide = await call("describe_data")
            good = await call("run_query", reading="Count pages.", sql="SELECT COUNT(*) AS n FROM pages")
            bad = await call("run_query", reading="x", sql="SELECT * FROM read_text('/etc/passwd')")
            return tools, guide, json.loads(good), json.loads(bad)

    tools, guide, good, bad = asyncio.run(session())
    assert tools == {"describe_data", "run_query"}
    assert "TABLES" in guide
    assert good["rows"] == [[49]]
    assert "not allowed" in bad["error"]
