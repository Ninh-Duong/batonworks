"""Writes asked for in the Chat page wait for the user: exact call, single use, expiry, and only for that client."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from mcp.server import Server
from mcp.types import CallToolRequestParams, CallToolResult, TextContent, Tool
from starlette.testclient import TestClient

from batonworks.core.settings import PolicySettings
from batonworks.hub.admin.api import create_dashboard_routes
from batonworks.hub.admin.chat_api import ChatHandlers
from batonworks.hub.http import create_http_app
from batonworks.hub.planning.write_approvals import CHAT_CLIENT, MAX_REQUESTS, WriteApprovals
from batonworks.hub.results.runtime import error_result
from batonworks.hub.server import create_mcp_server
from tests.helpers.workflow import create_plan, runtime_fixture

ADMIN = {"Host": "127.0.0.1:8765", "Authorization": "Bearer test-admin-bearer-token-value-0000"}
CLIENT = {"Host": "127.0.0.1:8765", "Authorization": "Bearer test-client-bearer-token-value-0000"}


def context(client: str) -> SimpleNamespace:
    params = SimpleNamespace(client_info=SimpleNamespace(name=client))
    return SimpleNamespace(request_id="test", session=SimpleNamespace(client_params=params))


class WriteApprovalsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 0.0
        self.approvals = WriteApprovals(600, clock=lambda: self.now)

    def ask(self, **arguments: object) -> str | None:
        return self.approvals.refusal("jira__sync_ticket", "mcp-jira-sync", arguments)

    def test_an_approval_covers_the_exact_call_once(self) -> None:
        self.assertIn("must approve", self.ask(key="A-1"))
        self.ask(key="A-1")  # the same call again is the same request
        [request] = self.approvals.pending()
        self.assertEqual((request["tool"], request["arguments"]), ("jira__sync_ticket", {"key": "A-1"}))
        self.assertIsNotNone(self.approvals.decide(request["id"], True))
        self.assertIn("must approve", self.ask(key="A-2"))
        self.assertIsNone(self.ask(key="A-1"))
        self.assertIn("must approve", self.ask(key="A-1"))

    def test_a_rejected_call_stays_refused_and_is_decided_once(self) -> None:
        self.ask(key="A-1")
        [request] = self.approvals.pending()
        self.approvals.decide(request["id"], False)
        self.assertIn("rejected", self.ask(key="A-1"))
        self.assertIsNone(self.approvals.decide(request["id"], True))
        self.assertEqual(self.approvals.pending(), [])

    def test_requests_and_approvals_expire(self) -> None:
        self.ask(key="A-1")
        [request] = self.approvals.pending()
        self.now = 601
        self.assertIsNone(self.approvals.decide(request["id"], True))
        self.ask(key="A-1")
        self.approvals.decide(self.approvals.pending()[0]["id"], True)
        self.now = 1300
        self.assertIn("must approve", self.ask(key="A-1"))

    def test_the_number_of_requests_is_bounded(self) -> None:
        for number in range(MAX_REQUESTS):
            self.ask(key=number)
        self.assertIn("too many", self.ask(key="one more"))
        self.assertEqual(len(self.approvals.pending()), MAX_REQUESTS)


class ChatClientTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.runtime, self.child = runtime_fixture(Path(folder.name))

    async def call(self, name: str, arguments: dict, client: str = CHAT_CLIENT) -> CallToolResult:
        return await self.runtime.call_tool(context(client), CallToolRequestParams(name=name, arguments=arguments))

    async def write_plan(self) -> dict:
        plan_id = await create_plan(
            self.runtime, task="Sync A-1", playbook=None, project=None, env=None, rcid=None, since=None, until=None,
            servers=["mcp-jira-sync"], steps=["sync"], writes=["jira__sync_ticket"])
        return {"hub_plan_id": plan_id, "issue_key": "A-1"}

    async def test_a_chat_write_runs_only_after_the_user_approved_it(self) -> None:
        arguments = await self.write_plan()
        refused = await self.call("jira__sync_ticket", arguments)
        self.assertTrue(refused.is_error)
        self.assertEqual(self.child.calls, [])
        [request] = self.runtime.write_approvals.pending()
        self.assertNotIn("hub_plan_id", request["arguments"])
        self.assertTrue(self.runtime.decide_write(request["id"], True))
        ran = await self.call("jira__sync_ticket", arguments)
        self.assertFalse(ran.is_error, ran.content)
        self.assertEqual([name for name, _ in self.child.calls], ["sync_ticket"])
        self.assertNotIn("A-1", str([c for c in self.runtime.audit.write.call_args_list if "approval" in c.args[0]]))

    async def test_a_write_outside_the_plan_is_refused_before_the_user_is_asked(self) -> None:
        result = await self.call("jira__sync_ticket", {"issue_key": "A-1"})
        self.assertTrue(result.is_error)
        self.assertEqual(self.runtime.write_approvals.pending(), [])

    async def test_the_user_is_not_asked_for_a_write_that_an_access_switch_refuses(self) -> None:
        arguments = await self.write_plan()
        with patch.object(self.runtime, "_access_denied", return_value=error_result("off")):
            self.assertEqual((await self.call("jira__sync_ticket", arguments)).content[0].text, "off")
        self.assertEqual(self.runtime.write_approvals.pending(), [])

    async def test_one_request_is_audited_once(self) -> None:
        arguments = await self.write_plan()
        for _ in range(3):
            await self.call("jira__sync_ticket", arguments)
        events = [call.args[0] for call in self.runtime.audit.write.call_args_list]
        self.assertEqual(events.count("write.approval.requested"), 1)

    async def test_another_client_and_a_chat_read_need_no_approval(self) -> None:
        self.assertFalse((await self.call("jira__sync_ticket", await self.write_plan(), "Codex")).is_error)
        plan_id = await create_plan(self.runtime)
        await self.call("logs__query_logs", {"hub_plan_id": plan_id, "env": "dev"})
        self.assertEqual(self.runtime.write_approvals.pending(), [])

    async def test_a_provider_tool_that_writes_waits_too(self) -> None:
        ran: list[str] = []

        class Provider:
            def tool_definitions(self) -> list[Tool]:
                return [Tool(name=f"flow__{name}", input_schema={"type": "object"}, annotations={"readOnlyHint": name == "status"})
                        for name in ("start", "status")]

            async def call_tool(self, name: str, _arguments: dict) -> CallToolResult:
                ran.append(name)
                return CallToolResult(content=[TextContent(type="text", text="ok")])

        handler = create_mcp_server(self.runtime, [Provider()]).get_request_handler("tools/call").handler
        for name in ("flow__start", "flow__status"):
            await handler(context(CHAT_CLIENT), CallToolRequestParams(name=name, arguments={}))
        self.assertEqual(ran, ["flow__status"])

    async def test_the_mode_of_the_chat_page_answers_the_session_question(self) -> None:
        self.runtime.settings = SimpleNamespace(**{
            **vars(self.runtime.settings), "policy": PolicySettings(confirm_playbook="session")})
        plan = {"task": "Count columns", "servers": ["mcp-sqlserver"], "steps": ["describe"], "env": "dev"}
        self.runtime.chat_mode = "auto"
        chat = await self.call("hub__plan", {**plan, "confirm_mode": "plan"})
        self.assertIn("hub_plan_id=", chat.content[0].text)
        self.assertIn("confirm_mode", (await self.call("hub__plan", plan, "Codex")).content[0].text)
        self.runtime.chat_mode = "plan"
        self.assertIn("Choices:", (await self.call("hub__plan", {**plan, "task": "Another"})).content[0].text)


    async def test_auto_asks_nothing_whatever_the_confirm_setting(self) -> None:
        plan = {"task": "Count columns", "servers": ["mcp-sqlserver"], "steps": ["describe"], "env": "dev", "client": "codex"}
        for setting in ("off", "always", "session"):
            self.runtime.settings = SimpleNamespace(**{
                **vars(self.runtime.settings), "policy": PolicySettings(confirm_playbook=setting, confirm_execution="always")})
            self.runtime.chat_mode = "auto"
            answer = (await self.call("hub__plan", {**plan, "task": f"Count columns, {setting}"})).content[0].text
            self.assertIn("hub_plan_id=", answer, setting)


class ChatRoutesTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.runtime, _child = runtime_fixture(Path(folder.name))
        app = create_http_app(
            Server("chat-api"), CLIENT["Authorization"][7:], host="127.0.0.1", port=8765,
            admin_token=ADMIN["Authorization"][7:], custom_routes=create_dashboard_routes(self.runtime))
        self.http = TestClient(app)

    def test_the_client_token_can_neither_read_nor_approve(self) -> None:
        self.assertEqual(self.http.get("/dashboard/api/chat/approvals", headers=CLIENT).status_code, 403)
        self.assertEqual(self.http.post("/dashboard/api/chat/approvals/x", headers=CLIENT, json={"action": "approve"}).status_code, 403)

    def test_every_chat_route_is_an_admin_route(self) -> None:
        self.assertTrue(all(route.path.startswith("/dashboard/api/chat/") for route in ChatHandlers(self.runtime).routes()))

    def test_the_mode_is_checked_and_kept(self) -> None:
        self.assertEqual(self.http.post("/dashboard/api/chat/mode", headers=ADMIN, json={"mode": "plan"}).status_code, 200)
        self.assertEqual(self.runtime.chat_mode, "plan")
        for body in (b"{", b"[]", b'{"mode": "never"}'):
            self.assertEqual(self.http.post("/dashboard/api/chat/mode", headers=ADMIN, content=body).status_code, 400)

    def test_a_new_question_ends_every_older_request(self) -> None:
        for new_question, left in ((False, 1), (True, 0)):
            self.runtime.write_approvals.refusal("jira__sync_ticket", "mcp-jira-sync", {"issue_key": "A-1"})
            self.http.post("/dashboard/api/chat/mode", headers=ADMIN, json={"mode": "auto", "new_question": new_question})
            self.assertEqual(len(self.runtime.write_approvals.pending()), left)

    def test_a_request_is_listed_and_decided_once(self) -> None:
        self.runtime.write_approvals.refusal("jira__sync_ticket", "mcp-jira-sync", {"issue_key": "A-1"})
        [request] = self.http.get("/dashboard/api/chat/approvals", headers=ADMIN).json()["approvals"]
        path = f"/dashboard/api/chat/approvals/{request['id']}"
        self.assertEqual(self.http.post(path, headers=ADMIN, json={"action": "maybe"}).status_code, 400)
        self.assertEqual(self.http.post(path, headers=ADMIN, json={"action": "approve"}).json(), {"state": "approved"})
        self.assertEqual(self.http.post(path, headers=ADMIN, json={"action": "reject"}).status_code, 409)


if __name__ == "__main__":
    unittest.main()
