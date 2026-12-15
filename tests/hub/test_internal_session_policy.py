"""An agent of a run is held to its plan in every policy mode: a call outside the plan is denied, audited and never runs, even
in `warn` and `off`. An outside client keeps the mode it is configured with (spec 011 FR-011)."""
from __future__ import annotations

import re
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from mcp.types import CallToolRequestParams, CallToolResult, TextContent, Tool

from tests.helpers.bcp import connect
from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.core.hub_client import InternalSession, internal_scope
from batonworks.core.settings import PolicySettings, Settings
from batonworks.hub.server import HubRuntime

ROUTES = (ToolRoute("logs", "logs-child", "query", "logs__query"), ToolRoute("jira", "jira-child", "read", "jira__read"))
PLAN = {"task": "read the logs", "servers": ["logs-child"], "steps": ["logs__query"]}  # names the logs child, not the jira child


class _Child:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        self.calls.append((name, arguments))
        return CallToolResult(content=[TextContent(type="text", text=f"{name} ok")])


def _read_only(name: str) -> Tool:
    return Tool(name=name, input_schema={"type": "object"}, annotations={"readOnlyHint": True})


class InternalSessionPolicyTest(unittest.IsolatedAsyncioTestCase):
    mode = "enforce"
    outside_runs, outside_warns = False, False  # what an outside client gets for a call outside its plan, in this mode

    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "kb").mkdir()
        (root / "kb" / "coding.md").write_text("Keep functions short.\n", encoding="utf-8")
        servers = {sid: ServerConfig(sid, "python", (), root, {}, ()) for sid in ("logs-child", "jira-child")}
        settings = Settings(policy=PolicySettings(mode=self.mode, confirm_playbook="off"))
        self.audit = MagicMock()
        self.runtime = HubRuntime(HubConfig(root / "hub.json", servers, ROUTES), self.audit, settings, kb_root=root / "kb")
        self.logs, self.jira = _Child(), _Child()
        connect(self.runtime, "logs-child", self.logs, {"query": _read_only("query")})
        connect(self.runtime, "jira-child", self.jira, {"read": _read_only("read")})
        self.session = self.runtime.open_internal_session("run_1", "test")
        self.addCleanup(self.runtime.close_internal_session, self.session)

    async def call(self, name: str, arguments: dict, session: InternalSession | None = None) -> CallToolResult:
        params = CallToolRequestParams(name=name, arguments=arguments)
        with internal_scope(session) if session else nullcontext():
            return await self.runtime.call_tool(SimpleNamespace(request_id=1), params)

    async def plan(self, session: InternalSession | None) -> str:
        result = await self.call("hub__plan", PLAN, session)
        return re.search(r'hub_plan_id="([^"]+)"', result.content[0].text)[1]

    def events(self, name: str) -> list[dict]:
        return [call.kwargs for call in self.audit.write.call_args_list if call.args[0] == name]

    async def test_a_child_tool_outside_the_plan_is_denied_and_audited_and_never_runs(self) -> None:
        plan_id = await self.plan(self.session)
        result = await self.call("jira__read", {"hub_plan_id": plan_id}, self.session)
        self.assertTrue(result.is_error)
        self.assertTrue(result.content[0].text.startswith("Policy:"))
        self.assertEqual(self.jira.calls, [])
        self.assertEqual([event["reason"] for event in self.events("tool.call.denied")], ["policy:server"])
        self.assertEqual(self.events("tool.call.policy_warned"), [])

    async def test_a_call_with_no_plan_is_denied_and_never_runs(self) -> None:
        result = await self.call("jira__read", {}, self.session)
        self.assertTrue(result.is_error)
        self.assertEqual(self.jira.calls, [])
        self.assertEqual([event["reason"] for event in self.events("tool.call.denied")], ["policy:no_plan"])

    async def test_a_call_the_plan_names_runs_with_no_warning(self) -> None:
        plan_id = await self.plan(self.session)
        result = await self.call("logs__query", {"hub_plan_id": plan_id}, self.session)
        self.assertEqual((result.is_error, result.content[0].text), (False, "query ok"))
        self.assertEqual((self.events("tool.call.denied"), self.events("tool.call.policy_warned")), ([], []))

    async def test_the_plan_rules_of_the_knowledge_base_tools_bind_an_agent_too(self) -> None:
        plan_id = await self.plan(self.session)
        arguments = {"hub_plan_id": plan_id, "query": "functions"}
        first = await self.call("kb__search", arguments, self.session)
        repeat = await self.call("kb__search", arguments, self.session)  # an identical repeat is refused
        self.assertEqual((first.is_error, repeat.is_error), (False, True))
        self.assertEqual([event["reason"] for event in self.events("tool.call.denied")], ["policy:repeat"])

    async def test_a_batch_with_a_call_outside_the_plan_is_refused_whole_and_nothing_runs(self) -> None:
        plan_id = await self.plan(self.session)
        calls = [{"tool": "logs__query", "arguments": {}}, {"tool": "jira__read", "arguments": {}}]
        result = await self.call("hub__batch", {"hub_plan_id": plan_id, "calls": calls}, self.session)
        self.assertTrue(result.is_error)
        self.assertTrue(result.content[0].text.startswith("Policy: call 2:"))
        self.assertEqual((self.logs.calls, self.jira.calls), ([], []))
        self.assertEqual([event["reason"] for event in self.events("tool.call.denied")], ["policy:server"])

    async def test_an_outside_client_keeps_the_mode_it_is_configured_with(self) -> None:
        plan_id = await self.plan(None)
        result = await self.call("jira__read", {"hub_plan_id": plan_id})
        self.assertEqual(result.is_error, not self.outside_runs)
        self.assertEqual(self.jira.calls, [("read", {})] if self.outside_runs else [])
        self.assertEqual(result.content[0].text.startswith("Policy warning:"), self.outside_warns)
        self.assertEqual(len(self.events("tool.call.denied")), 0 if self.outside_runs else 1)

    async def test_a_forged_session_is_held_to_the_configured_mode_like_any_client(self) -> None:
        plan_id = await self.plan(None)
        result = await self.call("jira__read", {"hub_plan_id": plan_id}, InternalSession("run_1", "test"))
        self.assertEqual(result.is_error, not self.outside_runs)
        self.assertEqual(self.jira.calls, [("read", {})] if self.outside_runs else [])


class WarnInternalSessionPolicyTest(InternalSessionPolicyTest):
    mode = "warn"
    outside_runs, outside_warns = True, True


class OffInternalSessionPolicyTest(InternalSessionPolicyTest):
    mode = "off"
    outside_runs, outside_warns = True, False


if __name__ == "__main__":
    unittest.main()
