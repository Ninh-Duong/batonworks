"""The access gate on HubRuntime (spec 021): what the user turned off never reaches a child, on any path."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from mcp.shared.exceptions import MCPError
from mcp.types import CallToolRequestParams, CallToolResult, ReadResourceRequestParams, TextContent, Tool

from batonworks.core.access import Access
from batonworks.core.audit import AuditLog
from batonworks.core.child_protocol import error_kind_of
from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.core.hub_client import internal_scope
from batonworks.core.settings import PolicySettings, Settings
from batonworks.hub.admin.api import DashboardHandlers
from batonworks.hub.children.access_runtime import AccessMixin
from batonworks.hub.resources import namespace_uri
from batonworks.hub.results.full_results import FullResultStore
from batonworks.hub.server import HubRuntime
from tests.helpers.bcp import connect
from tests.helpers.workflow import create_plan, runtime_fixture
from tests.helpers.workflow import call as workflow_call

ENV = {"env": "env"}
MANIFEST = {
    "schema": "batonworks.describe/v1", "protocol": "1.1", "domain": "shop", "unsupported": ["export"],
    "tools": {
        "tables": {"kind": "read", "access": "schema", "entities": ENV},
        "rows": {"kind": "read", "access": "data", "entities": ENV, "evidence": ["row"]},
        "sync": {"kind": "cache_sync", "access": "sync", "writes": "local_cache"},
        "post": {"kind": "write", "access": "execute", "writes": "external", "entities": ENV},
    },
}
DATA_OFF_IN_PROD = Access({"data": {"prod": False}})


class ShopChild:
    """A child nobody in the Hub knows: everything comes from its manifest."""

    def __init__(self) -> None:
        schema = {"type": "object", "properties": {"env": {"type": "string"}}}
        self.tools = {name: Tool(name=name, input_schema=schema if "entities" in meaning else {"type": "object"},
                                 annotations={"readOnlyHint": "writes" not in meaning})
                      for name, meaning in MANIFEST["tools"].items()}
        self.calls: list[tuple[str, dict]] = []
        self.read_resource = AsyncMock(return_value=SimpleNamespace())

    async def call_tool(self, name: str, arguments: dict, **_kwargs: Any) -> CallToolResult:
        self.calls.append((name, arguments))
        payload = {"schema": "batonworks.result/v1", "status": "partial", "data": {},
                   "page": {"returned": 1, "total": 2, "ref": "q", "next_cursor": "2"}}
        return CallToolResult(content=[TextContent(type="text", text="ok")], structured_content=payload)


class AccessGateTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.audit = AuditLog(self.root / "audit.jsonl")
        self.addCleanup(self.audit.close)
        self.child = ShopChild()

    def runtime(self, access: Access = DATA_OFF_IN_PROD, mode: str = "off") -> HubRuntime:
        server = ServerConfig("shop", "python", (), self.root, {}, (), access=access)
        routes = tuple(ToolRoute("shop", "shop", name, f"shop__{name}", cache_seconds=60.0) for name in MANIFEST["tools"])
        runtime = HubRuntime(HubConfig(self.root / "hub.json", {"shop": server}, routes), self.audit,
                             Settings(policy=PolicySettings(mode=mode, confirm_playbook="off")), playbooks={})
        self.assertIsInstance(runtime, AccessMixin)
        runtime.full_results = FullResultStore(16, 600.0)
        connect(runtime, "shop", self.child, self.child.tools, MANIFEST)
        return runtime

    async def call(self, runtime: HubRuntime, name: str, **arguments: Any) -> CallToolResult:
        return await runtime.call_tool(SimpleNamespace(request_id="t"), CallToolRequestParams(name=name, arguments=arguments))

    async def plan(self, runtime: HubRuntime, env: str) -> CallToolResult:
        return await self.call(runtime, "hub__plan", task="look", servers=["shop"], env=env, steps=["read"])

    def denied(self) -> list[str]:
        lines = (self.root / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        return [event["reason"] for event in map(json.loads, lines) if event["event"] == "tool.call.denied"]

    async def test_only_the_group_and_environment_that_are_off_are_refused_even_with_the_policy_off(self) -> None:
        runtime = self.runtime()
        for arguments in ({"env": "prod"}, {"env": "PROD"}, {}, {"env": "live"}):
            with self.subTest(arguments=arguments):
                self.assertTrue((await self.call(runtime, "shop__rows", **arguments)).is_error)
        self.assertEqual(self.child.calls, [])
        self.assertEqual(self.denied(), ["access:data"] * 4)
        self.assertFalse((await self.call(runtime, "shop__rows", env="dev")).is_error)
        self.assertFalse((await self.call(runtime, "shop__tables", env="prod")).is_error)

    async def test_the_refusal_is_read_as_no_access(self) -> None:
        refused = await self.call(self.runtime(), "shop__rows", env="prod")
        self.assertEqual(error_kind_of(refused.content[0].text), "no_access")

    async def test_without_switches_everything_but_execute_runs(self) -> None:
        runtime = self.runtime(Access())
        for name in ("tables", "rows", "sync"):
            self.assertFalse((await self.call(runtime, f"shop__{name}")).is_error, name)
        self.assertTrue((await self.call(runtime, "shop__post", env="dev")).is_error)
        runtime.apply_access("shop", Access({"execute": {"dev": True}}))
        self.assertFalse((await self.call(runtime, "shop__post", env="dev")).is_error)
        self.assertTrue((await self.call(runtime, "shop__post", env="prod")).is_error)

    async def test_a_switch_applies_to_the_next_call_before_the_cache_and_to_pages_already_linked(self) -> None:
        runtime = self.runtime(Access())
        page = (await self.call(runtime, "shop__rows", env="prod")).meta["batonworks/result"]["result_id"]
        runtime.apply_access("shop", DATA_OFF_IN_PROD)
        self.assertTrue((await self.call(runtime, "shop__rows", env="prod")).is_error)
        self.assertTrue((await self.call(runtime, "hub__get_full_result", result_id=page)).is_error)
        self.assertEqual(len(self.child.calls), 1)
        runtime.apply_access("shop", Access({"data": {"prod": True}}))
        self.assertFalse((await self.call(runtime, "shop__rows", env="prod")).is_error)
        runtime.apply_access("gone", DATA_OFF_IN_PROD)  # a child that is not running: nothing to apply

    async def test_a_reloaded_config_keeps_the_switches_in_use(self) -> None:
        runtime = self.runtime(Access())
        read_before_the_click = runtime.config
        runtime.apply_access("shop", DATA_OFF_IN_PROD)
        self.assertEqual(runtime._keep_live_access(read_before_the_click).servers["shop"].access, DATA_OFF_IN_PROD)

    async def test_the_settings_api_uses_the_running_hub(self) -> None:
        handlers = DashboardHandlers(self.runtime()).settings
        self.assertEqual([item["group"] for item in handlers.access_groups()["shop"]],
                         ["schema", "data", "sync", "export", "execute"])

    async def test_a_batch_refuses_only_the_call_that_is_off(self) -> None:
        calls = [{"tool": "shop__rows", "arguments": {"env": env}} for env in ("dev", "prod")]
        text = "\n".join(block.text for block in (await self.call(self.runtime(), "hub__batch", calls=calls)).content)
        self.assertRegex(text, r"\[1\] shop__rows: ok[\s\S]*\[2\] shop__rows: error[\s\S]*No access")
        self.assertEqual(self.child.calls, [("rows", {"env": "dev"})])

    async def test_an_agent_of_a_run_is_told_and_refused(self) -> None:
        runtime = self.runtime(Access({"schema": False, "data": False, "sync": False}), mode="enforce")
        with internal_scope(runtime.open_internal_session("run_1", "data")):
            planned = await self.plan(runtime, "dev")
            self.assertFalse(planned.is_error, planned.content)
            plan_id = re.search(r'hub_plan_id="([^"]+)"', planned.content[0].text)[1]
            self.assertTrue((await self.call(runtime, "shop__rows", env="dev", hub_plan_id=plan_id)).is_error)
        self.assertEqual(self.child.calls, [])

    async def test_a_plan_says_what_is_off_in_its_environment_and_is_refused_when_nothing_is_left(self) -> None:
        runtime = self.runtime(mode="enforce")
        self.assertIn("- shop: Read data in PROD", (await self.plan(runtime, "prod")).content[0].text)
        self.assertNotIn("Read data in", (await self.plan(runtime, "dev")).content[0].text)
        kept = len(runtime.plans.snapshot_entries())
        runtime.apply_access("shop", Access({"schema": {"prod": False}, "data": {"prod": False}, "sync": False}))
        refused = await self.plan(runtime, "prod")
        self.assertTrue(refused.is_error)
        self.assertIn("everything this plan needs from shop in PROD", refused.content[0].text)
        self.assertEqual(len(runtime.plans.snapshot_entries()), kept)
        self.assertFalse((await self.plan(runtime, "dev")).is_error)

    async def test_the_status_and_the_settings_groups_come_from_the_manifest(self) -> None:
        runtime = self.runtime()
        status = json.loads((await self.call(runtime, "hub__status")).content[0].text)
        self.assertEqual(status["access_off"], {"shop": {"data": ["prod"], "execute": ["dev", "stg", "prod"]}})
        on, off = dict.fromkeys(("dev", "stg", "prod"), True), dict.fromkeys(("dev", "stg", "prod"), False)
        self.assertEqual(runtime.access_groups(), {"shop": [
            {"group": "schema", "switches": on}, {"group": "data", "switches": {**on, "prod": False}},
            {"group": "sync", "switches": {"all": True}}, {"group": "export", "switches": None},
            {"group": "execute", "switches": off},
        ]})

    async def test_a_child_without_tools_has_no_groups_to_show(self) -> None:
        runtime = self.runtime()
        runtime.config = replace(runtime.config, routes=())
        runtime._rebuild_child_routes("shop")
        self.assertEqual(runtime.access_groups(), {})

    async def test_a_resource_needs_every_read_group(self) -> None:
        runtime = self.runtime()
        with self.assertRaisesRegex(MCPError, "No access"):
            await runtime.read_resource(SimpleNamespace(request_id="r"),
                                        ReadResourceRequestParams(uri=namespace_uri("shop", "file:///rows.csv")))
        self.child.read_resource.assert_not_awaited()


class WorkflowAccessTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_workflow_stops_as_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            runtime, client = runtime_fixture(Path(folder))
            plan_id = await create_plan(runtime)
            runtime.apply_access("mcp-server-logs", Access({"read": {"dev": False}}))
            refused = await workflow_call(runtime, "logs__list_ai_context_snapshots", {"hub_plan_id": plan_id, "env": "dev"})
            self.assertTrue(refused.is_error)
            self.assertEqual(client.calls, [])
            self.assertEqual(runtime.plans.get(plan_id).workflow.stage, "blocked")


if __name__ == "__main__":
    unittest.main()
