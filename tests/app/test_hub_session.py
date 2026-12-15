"""In-process hub sessions: an agent's calls take the same path as an AI client's (spec 011 T056, research R1)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mcp import Client
from mcp.types import Tool

from batonworks.app.hub_session import HubSessions
from batonworks.core.audit import AuditLog
from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.core.hub_client import HubClient, HubError
from batonworks.core.settings import Settings
from batonworks.hub.server import HubRuntime, create_mcp_server
from tests.helpers.children import RecordingChild


def _read_only(name: str) -> Tool:
    return Tool(name=name, input_schema={"type": "object"}, annotations={"readOnlyHint": True})


class HubSessionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "kb" / "standards").mkdir(parents=True)
        (root / "kb" / "standards" / "coding.md").write_text("Keep functions short.\n", encoding="utf-8")
        self.audit_path = root / "audit.jsonl"
        self.audit = AuditLog(self.audit_path)
        self.addCleanup(self.audit.close)
        servers = {sid: ServerConfig(sid, "python", (), root, {}, ()) for sid in ("logs-child", "jira-child")}
        routes = (ToolRoute("logs", "logs-child", "query", "logs__query"), ToolRoute("jira", "jira-child", "read", "jira__read"),
                  ToolRoute("jira", "jira-child", "sync", "jira__sync"))
        self.runtime = HubRuntime(HubConfig(root / "hub.json", servers, routes), self.audit, Settings(), kb_root=root / "kb")
        self.logs, self.jira = RecordingChild("log rows"), RecordingChild("ticket text")
        self.runtime.child_connected("logs-child", self.logs, {"query": _read_only("query")})
        self.runtime.child_connected("jira-child", self.jira, {
            "read": _read_only("read"),
            "sync": Tool(name="sync", input_schema={"type": "object"}, annotations={"readOnlyHint": False}),
        })
        self.server = create_mcp_server(self.runtime)
        self.sessions = HubSessions(self.runtime, self.server)

    def events(self, name: str) -> list[dict]:
        self.audit.close()
        lines = [json.loads(line) for line in self.audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return [line for line in lines if line["event"] == name]

    async def test_plan_and_call_reach_the_child_through_the_policy(self) -> None:
        async with self.sessions.open("run_1", "runtime") as hub:
            self.assertIsInstance(hub, HubClient)
            plan_id = await hub.plan("read the logs", families=["logs"], steps=["logs__query"])
            result = await hub.call("logs__query", {"q": "boom"})
        self.assertRegex(plan_id, r"^plan-")
        self.assertEqual(result.content[0].text, "log rows")
        self.assertEqual(self.logs.calls, [("query", {"q": "boom"})])  # the plan id never reaches the child

    async def test_audit_events_carry_the_run_and_the_agent(self) -> None:
        async with self.sessions.open("run_1", "runtime") as hub:
            await hub.plan("read the logs", families=["logs"], steps=["logs__query"])
            await hub.call("logs__query", {"q": "boom"})
        planned, called = self.events("hub.plan.created"), [e for e in self.events("tool.call.succeeded") if e["tool"] == "query"]
        for name, tagged in (("hub.plan.created", planned), ("tool.call.succeeded", called)):
            self.assertTrue(tagged, name)
            self.assertTrue(all((e["run_id"], e["agent"]) == ("run_1", "runtime") for e in tagged), name)

    async def test_a_tool_of_another_child_is_refused_and_never_reaches_it(self) -> None:
        async with self.sessions.open("run_1", "runtime") as hub:
            await hub.plan("read the logs", families=["logs"], steps=["logs__query"])
            result = await hub.call("jira__read", {})
        self.assertTrue(result.is_error)
        self.assertTrue(result.content[0].text.startswith("Policy:"))
        self.assertEqual(self.jira.calls, [])
        denied = self.events("tool.call.denied")[-1]
        self.assertEqual((denied["run_id"], denied["agent"], denied["reason"]), ("run_1", "runtime", "policy:server"))

    async def test_the_tool_list_is_the_plans_family_plus_the_knowledge_base(self) -> None:
        async with self.sessions.open("run_1", "runtime") as hub:
            await hub.plan("read the logs", families=["logs"], steps=["logs__query"])
            names = sorted(tool.name for tool in await hub.list_tools())
        self.assertEqual(names, ["kb__read", "kb__search", "logs__query"])

    async def test_a_declared_cache_sync_tool_may_run_and_an_undeclared_one_is_refused(self) -> None:
        async with self.sessions.open("run_1", "ticket") as hub:
            await hub.plan("read the ticket", families=["jira"], steps=["jira__read"])
            refused = await hub.call("jira__sync", {})
        async with self.sessions.open("run_2", "ticket") as hub:
            # a sync tool the connected children do not have (the second name) is left out of the plan instead of refusing it
            await hub.plan("read the ticket", families=["jira"], steps=["jira__read"], writes=["jira__sync", "pr__get_pr_file_changes"])
            allowed = await hub.call("jira__sync", {})
        self.assertTrue(refused.is_error)
        self.assertTrue(refused.content[0].text.startswith("Policy:"))
        self.assertFalse(allowed.is_error)
        self.assertEqual(self.jira.calls, [("sync", {})])

    async def test_refresh_caches_declares_the_familys_cache_refreshes_only(self) -> None:
        kept = Path(self.audit_path).parent / "contracts" / "jira-child"
        kept.mkdir(parents=True)
        (kept / "manifest.json").write_text(json.dumps({"schema": "batonworks.describe/v1", "protocol": "1.0", "domain": "tickets",
                                                        "tools": {"read": {"kind": "read"},
                                                                  "sync": {"kind": "cache_sync", "writes": "local_cache"}}}))
        self.runtime.protocol_probe.contracts_root = kept.parent
        self.runtime.child_connected("jira-child", self.jira, dict(self.runtime._discovered["jira-child"]))
        async with self.sessions.open("run_1", "ticket") as hub:
            await hub.plan("read the ticket", families=["jira"], steps=["jira__read"], refresh_caches=True)
            allowed = await hub.call("jira__sync", {})
        self.assertFalse(allowed.is_error)
        self.assertEqual(self.runtime.cache_refresh_tools(["logs-child"]), [])

    async def test_the_knowledge_base_is_open_to_every_plan(self) -> None:
        async with self.sessions.open("run_1", "runtime") as hub:
            await hub.plan("read the logs", families=["logs"], steps=["logs__query"])
            result = await hub.call("kb__read", {"path": "standards/coding.md"})
        self.assertEqual(json.loads(result.content[0].text)["lines"], ["Keep functions short."])

    async def test_an_agent_with_no_child_family_plans_for_the_knowledge_base_alone(self) -> None:
        async with self.sessions.open("run_1", "planner") as hub:
            await hub.plan("read the standards", families=[], steps=["kb__read"])
            tools = sorted(tool.name for tool in await hub.list_tools())
            page = await hub.call("kb__read", {"path": "standards/coding.md"})
            refused = await hub.call("logs__query", {})
        self.assertEqual(tools, ["kb__read", "kb__search"])
        self.assertFalse(page.is_error)
        self.assertTrue(refused.is_error)
        self.assertEqual(self.logs.calls, [])

    async def test_a_session_before_the_server_is_attached_is_a_hub_error_and_attaching_fixes_it(self) -> None:
        sessions = HubSessions(self.runtime)
        with self.assertRaisesRegex(HubError, "not attached"):
            async with sessions.open("run_1", "runtime"):
                pass
        self.assertEqual(len(self.runtime.internal_sessions), 0)
        sessions.attach(self.server)
        async with sessions.open("run_1", "runtime") as hub:
            await hub.plan("read the logs", families=["logs"], steps=["logs__query"])

    async def test_a_call_before_the_plan_is_a_hub_error(self) -> None:
        async with self.sessions.open("run_1", "runtime") as hub:
            with self.assertRaisesRegex(HubError, "plan"):
                await hub.call("logs__query", {})

    async def test_a_family_with_no_connected_child_is_a_hub_error(self) -> None:
        async with self.sessions.open("run_1", "data") as hub:
            with self.assertRaisesRegex(HubError, "sql"):
                await hub.plan("read the schema", families=["sql"], steps=["sql__x"])

    async def test_a_refused_plan_is_a_hub_error_with_the_hubs_reason(self) -> None:
        async with self.sessions.open("run_1", "runtime") as hub:
            with self.assertRaisesRegex(HubError, "Policy"):
                await hub.plan("read the logs", families=["logs"], steps=["logs__query"], project="no-such-project")

    async def test_an_outside_session_is_still_offered_the_playbooks_first(self) -> None:
        async with Client(self.server) as outside:
            offer = await outside.call_tool("hub__plan", {"task": "read the logs", "servers": ["logs-child"], "steps": ["logs__query"]})
        text = offer.content[0].text
        self.assertNotIn("hub_plan_id", text)
        self.assertIn("confirm_token", text)

    async def test_closing_the_session_closes_its_registration(self) -> None:
        async with self.sessions.open("run_1", "runtime"):
            self.assertEqual(len(self.runtime.internal_sessions), 1)
        self.assertEqual(len(self.runtime.internal_sessions), 0)
        self.assertEqual(len(self.events("internal.session.opened")), len(self.events("internal.session.closed")))

    async def test_a_failed_session_still_closes_its_registration(self) -> None:
        with self.assertRaises(RuntimeError):
            async with self.sessions.open("run_1", "runtime"):
                raise RuntimeError("agent failed")
        self.assertEqual(len(self.runtime.internal_sessions), 0)

    async def test_two_agents_run_side_by_side_with_their_own_identity(self) -> None:
        async with self.sessions.open("run_1", "runtime") as first, self.sessions.open("run_1", "ticket") as second:
            await first.plan("logs", families=["logs"], steps=["logs__query"])
            await second.plan("ticket", families=["jira"], steps=["jira__read"])
            await first.call("logs__query", {})
            await second.call("jira__read", {})
        agents = {e["agent"] for e in self.events("tool.call.succeeded") if e.get("tool") in ("query", "read")}
        self.assertEqual(agents, {"runtime", "ticket"})


if __name__ == "__main__":
    unittest.main()
