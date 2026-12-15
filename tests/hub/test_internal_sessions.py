"""Internal sessions: only an in-process session that the hub itself registered skips the playbook confirmation, and its
audit events carry the run and the agent (spec 011 T056, research R2)."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from mcp.types import CallToolRequestParams, CallToolResult, TextContent, Tool

from tests.helpers.bcp import connect
from batonworks.core.audit import AuditLog
from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.core.hub_client import InternalSession, internal_scope
from batonworks.core.settings import PolicySettings, Settings
from batonworks.hub.internal_sessions import InternalSessions
from batonworks.hub.server import HubRuntime


class _Child:
    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        return CallToolResult(content=[TextContent(type="text", text="child ok")])


class RegistryTest(unittest.TestCase):
    def test_a_registered_session_is_active_until_it_is_closed(self) -> None:
        sessions = InternalSessions()
        session = sessions.register("run_1", "source")
        self.assertTrue(sessions.is_active(session))
        self.assertEqual((session.run_id, session.agent), ("run_1", "source"))
        sessions.unregister(session)
        self.assertFalse(sessions.is_active(session))

    def test_a_forged_session_with_the_same_names_is_not_active(self) -> None:
        sessions = InternalSessions()
        sessions.register("run_1", "source")
        self.assertFalse(sessions.is_active(InternalSession("run_1", "source")))
        self.assertFalse(sessions.is_active(None))

    def test_two_sessions_of_the_same_agent_are_distinct_and_closing_one_keeps_the_other(self) -> None:
        sessions = InternalSessions()
        first, second = sessions.register("run_1", "source"), sessions.register("run_1", "source")
        self.assertNotEqual(first, second)
        sessions.unregister(first)
        self.assertTrue(sessions.is_active(second))

    def test_the_token_is_not_part_of_the_text_form(self) -> None:
        session = InternalSessions().register("run_1", "source")
        self.assertNotIn(session.token, repr(session))

    def test_only_the_current_scope_counts(self) -> None:
        sessions = InternalSessions()
        session = sessions.register("run_1", "pr")
        self.assertIsNone(sessions.current())
        with internal_scope(session):
            self.assertIs(sessions.current(), session)
        self.assertIsNone(sessions.current())
        with internal_scope(InternalSession("run_1", "pr")):
            self.assertIsNone(sessions.current())  # a forged one is ignored


class PlanConfirmationTest(unittest.IsolatedAsyncioTestCase):
    """With the default `confirm_playbook: always`, an outside client is offered the playbooks before it gets a plan."""

    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.audit = AuditLog(root / "audit.jsonl")
        self.addCleanup(self.audit.close)
        servers = {"logs-child": ServerConfig("logs-child", "python", (), root, {}, ())}
        routes = (ToolRoute("logs", "logs-child", "query", "logs__query"),)
        self.runtime = HubRuntime(HubConfig(root / "hub.json", servers, routes), self.audit, Settings(policy=PolicySettings()),
                                  kb_root=root)
        connect(self.runtime, "logs-child", _Child(), {
            "query": Tool(name="query", input_schema={"type": "object"}, annotations={"readOnlyHint": True}),
        })
        self.log = root / "audit.jsonl"

    async def call(self, name: str, arguments: dict) -> CallToolResult:
        return await self.runtime.call_tool(SimpleNamespace(request_id=1), CallToolRequestParams(name=name, arguments=arguments))

    def events(self, name: str) -> list[dict]:
        self.audit.close()
        lines = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]
        return [line for line in lines if line["event"] == name]

    PLAN = {"task": "read the logs", "servers": ["logs-child"], "steps": ["logs__query"]}

    async def test_an_outside_client_is_offered_the_playbooks_first(self) -> None:
        result = await self.call("hub__plan", self.PLAN)
        self.assertNotIn("hub_plan_id", result.content[0].text)
        self.assertIn("confirm_token", result.content[0].text)

    async def test_a_registered_internal_session_gets_the_plan_at_once(self) -> None:
        session = self.runtime.open_internal_session("run_9", "runtime")
        with internal_scope(session):
            result = await self.call("hub__plan", self.PLAN)
        self.assertRegex(result.content[0].text, r'hub_plan_id="plan-')

    async def test_a_forged_session_is_offered_the_playbooks_like_any_client(self) -> None:
        with internal_scope(InternalSession("run_9", "runtime")):
            result = await self.call("hub__plan", self.PLAN)
        self.assertIn("confirm_token", result.content[0].text)

    async def test_a_closed_session_loses_the_privilege(self) -> None:
        session = self.runtime.open_internal_session("run_9", "runtime")
        self.runtime.close_internal_session(session)
        with internal_scope(session):
            result = await self.call("hub__plan", self.PLAN)
        self.assertIn("confirm_token", result.content[0].text)

    async def test_the_same_plan_sent_by_an_outside_client_still_needs_its_confirmation(self) -> None:
        session = self.runtime.open_internal_session("run_9", "runtime")
        with internal_scope(session):
            await self.call("hub__plan", self.PLAN)
        outside = await self.call("hub__plan", self.PLAN)
        self.assertNotIn("hub_plan_id", outside.content[0].text)

    async def test_audit_events_of_an_internal_session_carry_the_run_and_the_agent_and_others_do_not(self) -> None:
        session = self.runtime.open_internal_session("run_9", "runtime")
        with internal_scope(session):
            planned = await self.call("hub__plan", self.PLAN)
            plan_id = re.search(r'hub_plan_id="([^"]+)"', planned.content[0].text)[1]
            await self.call("logs__query", {"hub_plan_id": plan_id})
        await self.call("hub__status", {})
        created = self.events("hub.plan.created")[0]
        self.assertEqual((created["run_id"], created["agent"]), ("run_9", "runtime"))
        for event in self.events("tool.call.succeeded"):
            if event["tool"] == "logs__query":
                self.assertEqual((event["run_id"], event["agent"]), ("run_9", "runtime"))
        status = [e for e in self.events("tool.call.succeeded") if e["tool"] == "hub__status"]
        self.assertTrue(status)
        self.assertNotIn("run_id", status[0])

    async def test_opening_and_closing_a_session_are_audited(self) -> None:
        session = self.runtime.open_internal_session("run_9", "runtime")
        self.runtime.close_internal_session(session)
        opened, closed = self.events("internal.session.opened"), self.events("internal.session.closed")
        self.assertEqual([(e["run_id"], e["agent"]) for e in opened], [("run_9", "runtime")])
        self.assertEqual(len(closed), 1)

    async def test_only_an_internal_session_may_plan_with_no_child_server(self) -> None:
        kb_only = {"task": "read the standards", "servers": [], "steps": ["kb__read"]}
        session = self.runtime.open_internal_session("run_9", "planner")
        with internal_scope(session):
            planned = await self.call("hub__plan", kb_only)
            plan_id = re.search(r'hub_plan_id="([^"]+)"', planned.content[0].text)[1]
            refused = await self.call("logs__query", {"hub_plan_id": plan_id})
        self.assertTrue(refused.is_error)  # a plan with no server allows no child tool
        self.runtime.settings = Settings(policy=PolicySettings(confirm_playbook="off", confirm_execution="off"))
        outside = await self.call("hub__plan", kb_only)  # no confirmation to wait for: the plan itself is refused
        self.assertTrue(outside.is_error)
        self.assertIn("servers", outside.content[0].text)
        with internal_scope(InternalSession("run_9", "planner")):  # a forged session is no better
            self.assertTrue((await self.call("hub__plan", kb_only)).is_error)

    async def test_a_tool_outside_the_plan_is_refused_for_an_internal_session_too(self) -> None:
        session = self.runtime.open_internal_session("run_9", "runtime")
        with internal_scope(session):
            planned = await self.call("hub__plan", {"task": "read", "servers": ["logs-child"], "steps": ["logs__query"]})
            plan_id = re.search(r'hub_plan_id="([^"]+)"', planned.content[0].text)[1]
            refused = await self.call("logs__other", {"hub_plan_id": plan_id})
        self.assertTrue(refused.is_error)


if __name__ == "__main__":
    unittest.main()
