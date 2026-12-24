"""`create_mcp_server` serves the tools of every ToolProvider after the hub's own tools (spec 011 T018; research R13)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from mcp import Client
from mcp.types import CallToolResult, TextContent, Tool

from batonworks.core.audit import AuditLog
from batonworks.core.config import HubConfig
from batonworks.hub.server import HubRuntime, create_mcp_server


class _Provider:
    def __init__(self, *names: str) -> None:
        self.names = names
        self.built = 0
        self.calls: list[tuple[str, dict]] = []

    def tool_definitions(self) -> list[Tool]:
        self.built += 1
        return [Tool(name=name, inputSchema={"type": "object"}) for name in self.names]

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        self.calls.append((name, arguments))
        return CallToolResult(content=[TextContent(type="text", text=f"{name}:ok")])


class ToolProviderTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.audit = AuditLog(root / "audit.jsonl")
        self.addCleanup(self.audit.close)
        self.runtime = HubRuntime(HubConfig(root / "hub.json", {}, ()), self.audit)
        self.addCleanup(self.runtime.events.close)

    async def hub_tool_names(self) -> list[str]:
        listed = await self.runtime.list_tools(SimpleNamespace(request_id=1), None)
        return [tool.name for tool in listed.tools]

    async def test_without_a_provider_the_tool_list_is_the_hub_list(self) -> None:
        async with Client(create_mcp_server(self.runtime)) as client:
            names = [tool.name for tool in (await client.list_tools()).tools]
        self.assertEqual(names, await self.hub_tool_names())

    async def test_provider_tools_follow_the_hub_tools_in_provider_order(self) -> None:
        first, second = _Provider("p__one"), _Provider("p__two", "p__three")
        async with Client(create_mcp_server(self.runtime, [first, second])) as client:
            names = [tool.name for tool in (await client.list_tools()).tools]
        self.assertEqual(names, [*await self.hub_tool_names(), "p__one", "p__two", "p__three"])

    async def test_a_provider_tool_call_reaches_only_its_provider(self) -> None:
        first, second = _Provider("p__one"), _Provider("p__two")
        async with Client(create_mcp_server(self.runtime, [first, second])) as client:
            result = await client.call_tool("p__two", {"x": 1})
        self.assertEqual(second.calls, [("p__two", {"x": 1})])
        self.assertEqual(first.calls, [])
        self.assertEqual(result.content[0].text, "p__two:ok")

    async def test_definitions_are_built_once_however_often_tools_are_listed(self) -> None:
        provider = _Provider("p__one")
        async with Client(create_mcp_server(self.runtime, [provider])) as client:
            await client.list_tools()
            await client.list_tools()
        self.assertEqual(provider.built, 1)

    def test_a_tool_name_served_by_two_providers_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "p__same"):
            create_mcp_server(self.runtime, [_Provider("p__same"), _Provider("p__same")])

    def test_instructions_describe_the_job_tools_only_when_submit_is_served(self) -> None:
        plain = create_mcp_server(self.runtime).instructions
        with_provider = create_mcp_server(self.runtime, [_Provider("hub__submit_issue")]).instructions
        job_sentence = "Shared investigation tools:"  # the summary names the job tools only when an investigation can be submitted
        self.assertNotIn(job_sentence, plain)
        self.assertIn(job_sentence, with_provider)


if __name__ == "__main__":
    unittest.main()
