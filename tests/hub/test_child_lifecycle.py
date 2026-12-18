"""Child lifecycle on HubRuntime (child_lifecycle.py): a connected child publishes its session and routes, and a lost
child keeps its routes while its session is withdrawn (moved from server.py)."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from mcp.types import CallToolResult, TextContent, Tool

from batonworks.core.audit import AuditLog
from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.hub.server import HubRuntime
from batonworks.core.settings import ChildrenSettings, PolicySettings, Settings

ALPHA = "alpha-server"
COUNT = Tool(name="count", inputSchema={"type": "object"}, annotations={"readOnlyHint": True})
ROUTE = ToolRoute("feature", ALPHA, "count", "alpha-server__count")


class ChildLifecycleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.audit = AuditLog(root / "audit.jsonl")
        self.addCleanup(self.audit.close)
        child = ServerConfig(ALPHA, "python", (), root, {}, (), timeout_seconds=60.0)
        config = HubConfig(root / "hub.json", {ALPHA: child}, (ROUTE,))
        self.runtime = HubRuntime(config, self.audit, Settings(policy=PolicySettings(mode="off"), children=ChildrenSettings(protocol_mode="legacy")))
        self.addCleanup(self.runtime.events.close)
        self.session = SimpleNamespace(name="fake-session")

    def test_a_connected_child_publishes_its_session_and_routes(self) -> None:
        # No event loop in a sync test: the config probe and the announcement are skipped, as the code documents.
        self.runtime.child_connected(ALPHA, self.session, {"count": COUNT})
        self.assertIs(self.runtime.clients[ALPHA], self.session)
        self.assertEqual(self.runtime.discovered_tool_counts[ALPHA], 1)
        self.assertEqual(self.runtime.tools_by_server()[ALPHA], ["alpha-server__count"])
        self.assertEqual(self.runtime.child_states()[ALPHA], "connected")

    def test_a_lost_child_drops_its_session_and_keeps_its_routes(self) -> None:
        self.runtime.child_connected(ALPHA, self.session, {"count": COUNT})
        self.runtime.child_lost(ALPHA)
        self.assertNotIn(ALPHA, self.runtime.clients)
        self.assertEqual(self.runtime.tools_by_server()[ALPHA], ["alpha-server__count"])
        self.assertNotEqual(self.runtime.child_states()[ALPHA], "connected")

    def test_a_reconnected_child_is_connected_again(self) -> None:
        self.runtime.child_connected(ALPHA, self.session, {"count": COUNT})
        self.runtime.child_lost(ALPHA)
        replacement = SimpleNamespace(name="new-session")
        self.runtime.child_connected(ALPHA, replacement, {"count": COUNT})
        self.assertIs(self.runtime.clients[ALPHA], replacement)
        self.assertEqual(self.runtime.child_states()[ALPHA], "connected")

    def test_while_the_hub_starts_routes_wait_for_connect(self) -> None:
        # During `connect`, a child's session is published but its routes are registered by connect itself.
        self.runtime._starting = True
        self.runtime.child_connected(ALPHA, self.session, {"count": COUNT})
        self.assertIs(self.runtime.clients[ALPHA], self.session)
        self.assertNotIn(ALPHA, self.runtime.tools_by_server())


class ChildHotToggleTest(unittest.IsolatedAsyncioTestCase):
    async def test_reload_server_stops_disabled_child_and_starts_enabled_child(self) -> None:
        import asyncio
        from contextlib import asynccontextmanager
        from unittest.mock import AsyncMock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audit = AuditLog(root / "audit.jsonl")
            try:
                child = ServerConfig(ALPHA, "python", (), root, {}, (), timeout_seconds=60.0)
                enabled_cfg = HubConfig(root / "hub.json", {ALPHA: child}, (ROUTE,))
                disabled_cfg = HubConfig(root / "hub.json", {}, (), unavailable={ALPHA: "disabled"})
                runtime = HubRuntime(enabled_cfg, audit, Settings(policy=PolicySettings(mode="off"), children=ChildrenSettings(protocol_mode="legacy")))
                runtime.child_log_dir = root / "children"

                fake_client = SimpleNamespace(
                    list_tools=AsyncMock(return_value=SimpleNamespace(tools=[COUNT], next_cursor=None)),
                )

                @asynccontextmanager
                async def fake_opener(_cfg, _errlog, _on_closed, *, message_handler=None):
                    del message_handler
                    yield fake_client

                runtime.child_opener = fake_opener
                stopped = False

                class _FakeSupervisor:
                    async def stop(self) -> None:
                        nonlocal stopped
                        stopped = True

                runtime.supervisors[ALPHA] = _FakeSupervisor()
                runtime.child_connected(ALPHA, fake_client, {"count": COUNT})
                self.assertIn("alpha-server__count", runtime.routes)

                is_enabled = await runtime.reload_server(ALPHA, config_loader=lambda: disabled_cfg)
                self.assertFalse(is_enabled)
                self.assertTrue(stopped)
                self.assertNotIn(ALPHA, runtime.clients)
                self.assertNotIn("alpha-server__count", runtime.routes)

                is_enabled = await runtime.reload_server(ALPHA, config_loader=lambda: enabled_cfg)
                self.assertTrue(is_enabled)
                await asyncio.sleep(0.05)
                self.assertIn(ALPHA, runtime.clients)
                self.assertIn("alpha-server__count", runtime.routes)
                await runtime.close_children()
                runtime.events.close()
            finally:
                audit.close()


class ReloadWindowTest(unittest.IsolatedAsyncioTestCase):
    """B12: a call that arrives while a reloaded child is still connecting is answered, never raised."""

    async def test_a_call_during_the_reload_window_gets_the_reconnecting_answer(self) -> None:
        import asyncio
        from contextlib import asynccontextmanager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audit = AuditLog(root / "audit.jsonl")
            try:
                child = ServerConfig(ALPHA, "python", (), root, {}, (), timeout_seconds=60.0)
                config = HubConfig(root / "hub.json", {ALPHA: child}, (ROUTE,))
                runtime = HubRuntime(config, audit, Settings(policy=PolicySettings(mode="off"), children=ChildrenSettings(protocol_mode="legacy")))
                runtime.child_log_dir = root / "children"
                runtime.child_connected(ALPHA, SimpleNamespace(), {"count": COUNT})
                hold = asyncio.Event()

                @asynccontextmanager
                async def slow_opener(_cfg, _errlog, _on_closed, *, message_handler=None):
                    del message_handler
                    await hold.wait()
                    yield SimpleNamespace()

                runtime.child_opener = slow_opener
                reload = asyncio.create_task(runtime.reload_server(ALPHA, config_loader=lambda: config))
                await asyncio.sleep(0.05)  # inside the window: the new config is set, the routes are not rebuilt yet
                result = await runtime.call_child_tool("alpha-server__count", {})
                self.assertTrue(result.is_error)
                self.assertIn("reconnecting", result.content[0].text)
                hold.set()
                await asyncio.wait_for(reload, 5)
                await runtime.close_children()
                runtime.events.close()
            finally:
                audit.close()

    async def test_reloading_a_child_that_the_new_config_disables_answers_calls_without_a_key_error(self) -> None:
        """B12, disabled case: the new config lacks the server while its routes are still the old ones."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audit = AuditLog(root / "audit.jsonl")
            try:
                child = ServerConfig(ALPHA, "python", (), root, {}, (), timeout_seconds=60.0)
                config = HubConfig(root / "hub.json", {ALPHA: child}, (ROUTE,))
                disabled = HubConfig(root / "hub.json", {}, ())
                runtime = HubRuntime(config, audit, Settings(policy=PolicySettings(mode="off"), children=ChildrenSettings(protocol_mode="legacy")))
                runtime.child_log_dir = root / "children"
                runtime.child_connected(ALPHA, SimpleNamespace(), {"count": COUNT})
                # The reload's own state between swapping the config and rebuilding the routes.
                runtime.config = disabled
                runtime.clients.pop(ALPHA)
                in_window = await runtime.call_child_tool("alpha-server__count", {})
                self.assertTrue(in_window.is_error)
                self.assertIn("reconnecting", in_window.content[0].text)
                runtime.config = config
                runtime.child_connected(ALPHA, SimpleNamespace(), {"count": COUNT})
                self.assertFalse(await runtime.reload_server(ALPHA, config_loader=lambda: disabled))
                after = await runtime.call_child_tool("alpha-server__count", {})
                self.assertTrue(after.is_error)
                self.assertIn("not enabled", after.content[0].text)
                self.assertEqual(runtime.tools_by_server().get(ALPHA, []), [])
                await runtime.close_children()
                runtime.events.close()
            finally:
                audit.close()


if __name__ == "__main__":
    unittest.main()


BCP_MANIFEST = {
    "schema": "batonworks.describe/v1", "protocol": "1.0", "domain": "items",
    "tools": {"read_item": {"kind": "read", "entities": {"project": "project"}}},
}
BCP_HEALTH = {"schema": "batonworks.health/v1", "status": "ok", "groups": {"account": "local"}, "upstream": "skipped"}
BCP_ROUTE = ToolRoute("feature", ALPHA, "read_item", "alpha-server__read_item")


def _bcp_tool(name: str) -> Tool:
    return Tool(name=name, input_schema={"type": "object"}, annotations={"readOnlyHint": True})


class _SlowBcpChild:
    """A child that answers `baton_describe` and `baton_health` after `delay` seconds."""

    def __init__(self, delay: float) -> None:
        self.delay = delay

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        del arguments
        await asyncio.sleep(self.delay)
        payload = BCP_MANIFEST if name == "baton_describe" else BCP_HEALTH
        return CallToolResult(content=[TextContent(type="text", text="ok")], structured_content=payload)


class StartupProbeTest(unittest.IsolatedAsyncioTestCase):
    """The first routes follow each child's settled protocol state, not its state at connect (spec 016, startup race)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.audit = AuditLog(self.root / "audit.jsonl")
        self.addCleanup(self.audit.close)
        self.tools = {name: _bcp_tool(name) for name in ("read_item", "baton_describe", "baton_health", "baton_fetch")}

    def runtime(self, describe_timeout: float = 1.0) -> HubRuntime:
        child = ServerConfig(ALPHA, "python", (), self.root, {}, (), timeout_seconds=60.0)
        config = HubConfig(self.root / "hub.json", {ALPHA: child}, (BCP_ROUTE,))
        settings = Settings(policy=PolicySettings(mode="off"), children=ChildrenSettings(describe_timeout_seconds=describe_timeout))
        runtime = HubRuntime(config, self.audit, settings)
        self.addCleanup(runtime.events.close)
        return runtime

    def skipped(self) -> list[dict]:
        lines = (self.root / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        return [event for event in map(json.loads, lines) if event["event"] == "route.skipped"]

    async def test_the_first_routes_wait_for_a_probe_started_during_startup(self) -> None:
        runtime = self.runtime()
        runtime._starting = True
        runtime.child_connected(ALPHA, _SlowBcpChild(0.05), self.tools)
        await runtime._wait_for_protocol_probes()
        runtime._starting = False
        runtime._register_routes()
        self.assertEqual(runtime.protocol_states[ALPHA].state, "compliant")
        self.assertIn("alpha-server__read_item", runtime.routes)
        self.assertEqual(self.skipped(), [])

    async def test_a_hung_child_does_not_hold_startup_longer_than_its_describe_timeout(self) -> None:
        runtime = self.runtime(describe_timeout=0.05)
        runtime._starting = True
        runtime.child_connected(ALPHA, _SlowBcpChild(5.0), self.tools)
        started = asyncio.get_running_loop().time()
        await runtime._wait_for_protocol_probes()
        self.assertLess(asyncio.get_running_loop().time() - started, 1.0)
        self.assertEqual(runtime.protocol_states[ALPHA].state, "rejected")  # the probe timed out
        await runtime.close_children()

    async def test_without_a_probe_to_wait_for_the_wait_returns_at_once(self) -> None:
        runtime = self.runtime()
        await asyncio.wait_for(runtime._wait_for_protocol_probes(), 1.0)
