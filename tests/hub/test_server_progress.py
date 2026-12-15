"""A client's progress token reaches the child, and the child's progress comes back under that token; the client's
connection-owned `_meta` keys are not forwarded to the child (FR-010)."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from mcp.types import CallToolRequestParams, CallToolResult, TextContent, Tool

from tests.helpers.bcp import connect
from batonworks.core.audit import AuditLog
from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.hub.server import HubRuntime
from batonworks.core.settings import PolicySettings, ProtocolSettings, Settings

ROUTE = ToolRoute("feature", "child", "read", "child__read")
TOOL = Tool(name="read", input_schema={"type": "object"}, annotations={"readOnlyHint": True})
CLIENT_INFO_KEY = "io.modelcontextprotocol/clientInfo"


class _ProgressChild:
    """A child that reports the given progress steps when the call carries a progress callback."""

    def __init__(self, steps: list[tuple[float, float | None, str | None]]) -> None:
        self.steps = steps
        self.calls: list[dict[str, Any]] = []

    async def call_tool(
        self, name: str, arguments: dict[str, Any], progress_callback: Any = None, meta: Any = None,
    ) -> CallToolResult:
        self.calls.append({"progress": progress_callback is not None, "meta": meta})
        for step in self.steps if progress_callback is not None else []:
            await progress_callback(*step)
        return CallToolResult(content=[TextContent(type="text", text="ok")])


class _ClientSession:
    """The downstream session: records the progress notifications the Hub sends the client."""

    def __init__(self) -> None:
        self.sent: list[tuple[Any, ...]] = []

    async def send_progress_notification(
        self, progress_token: Any, progress: float, total: float | None = None,
        message: str | None = None, related_request_id: Any = None,
    ) -> None:
        self.sent.append((progress_token, progress, total, message, related_request_id))


class ProgressRelayTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.audit = AuditLog(root / "audit.jsonl")
        self.addCleanup(self.audit.close)
        child = ServerConfig("child", "python", (), root, {}, (), timeout_seconds=60.0)
        settings = Settings(policy=PolicySettings(mode="off"))
        self.runtime = HubRuntime(HubConfig(root / "hub.json", {"child": child}, (ROUTE,)), self.audit, settings)
        self.session = _ClientSession()
        self.ctx = SimpleNamespace(request_id=7, session=self.session)

    def connect(self, child: _ProgressChild) -> None:
        connect(self.runtime, "child", child, {"read": TOOL})

    def params(self, meta: dict[str, Any] | None) -> CallToolRequestParams:
        raw: dict[str, Any] = {"name": "child__read", "arguments": {}}
        if meta is not None:
            raw["_meta"] = meta
        return CallToolRequestParams.model_validate(raw)

    async def test_child_progress_reaches_the_client_under_its_token(self) -> None:
        child = _ProgressChild([(1.0, 2.0, "half"), (2.0, 2.0, "done")])
        self.connect(child)
        await self.runtime.call_tool(self.ctx, self.params({"progressToken": "tok-1"}))
        self.assertEqual(
            self.session.sent,
            [("tok-1", 1.0, 2.0, "half", 7), ("tok-1", 2.0, 2.0, "done", 7)],
        )
        self.assertTrue(child.calls[0]["progress"])

    async def test_connection_keys_and_the_client_token_are_not_forwarded(self) -> None:
        child = _ProgressChild([])
        self.connect(child)
        meta = {
            "progressToken": "tok-1",
            CLIENT_INFO_KEY: {"name": "client", "version": "1"},
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "team-tag": "kept",
        }
        await self.runtime.call_tool(self.ctx, self.params(meta))
        self.assertEqual(child.calls[0]["meta"], {"team-tag": "kept"})

    async def test_without_a_token_there_is_no_relay(self) -> None:
        child = _ProgressChild([(1.0, None, "ignored")])
        self.connect(child)
        await self.runtime.call_tool(self.ctx, self.params(None))
        self.assertFalse(child.calls[0]["progress"])
        self.assertIsNone(child.calls[0]["meta"])
        self.assertEqual(self.session.sent, [])


class _SlowChild:
    """A child whose call takes `delay` seconds and reports nothing itself."""

    def __init__(self, delay: float) -> None:
        self.delay = delay

    async def call_tool(self, name: str, arguments: dict[str, Any], progress_callback: Any = None, meta: Any = None) -> CallToolResult:
        await asyncio.sleep(self.delay)
        return CallToolResult(content=[TextContent(type="text", text="ok")])


class HeartbeatTest(ProgressRelayTest):
    """While a call runs, the Hub keeps the client's progress token alive (`protocol.progressHeartbeatSeconds`)."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.runtime.settings = Settings(policy=PolicySettings(mode="off"), protocol=ProtocolSettings(progress_heartbeat_seconds=0.05))

    async def test_a_slow_call_sends_heartbeats_with_growing_values(self) -> None:
        self.connect(_SlowChild(0.3))
        await self.runtime.call_tool(self.ctx, self.params({"progressToken": "tok-1"}))
        self.assertGreaterEqual(len(self.session.sent), 2)
        self.assertTrue(all(sent[0] == "tok-1" and sent[4] == 7 for sent in self.session.sent))
        values = [sent[1] for sent in self.session.sent]
        self.assertEqual(values, sorted(set(values)))

    async def test_without_a_token_a_slow_call_sends_nothing(self) -> None:
        self.connect(_SlowChild(0.2))
        await self.runtime.call_tool(self.ctx, self.params(None))
        self.assertEqual(self.session.sent, [])

    async def test_a_batch_reports_each_finished_call_and_how_many_are_left(self) -> None:
        self.connect(_SlowChild(0.1))
        batch_calls = [{"tool": "child__read", "arguments": {"n": n}} for n in range(3)]
        raw = {"name": "hub__batch", "arguments": {"calls": batch_calls}, "_meta": {"progressToken": "tok-b"}}
        result = await self.runtime.call_tool(self.ctx, CallToolRequestParams.model_validate(raw))
        self.assertFalse(result.is_error)
        messages = [sent[3] for sent in self.session.sent if "finished" in (sent[3] or "")]
        self.assertEqual(len(messages), 3)
        self.assertTrue(messages[-1].endswith("0 left"))
        values = [sent[1] for sent in self.session.sent]
        self.assertEqual(values, sorted(set(values)))


if __name__ == "__main__":
    unittest.main()
