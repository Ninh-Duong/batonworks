"""Child lifecycle on HubRuntime (child_lifecycle.py): a connected child publishes its session and routes, and a lost
child keeps its routes while its session is withdrawn (moved from server.py)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from mcp.types import Tool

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
