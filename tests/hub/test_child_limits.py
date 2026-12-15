"""One shared per-child call limit: calls wait for a slot before the child timeout starts, and probe tools fail fast."""
from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from mcp.types import CallToolRequestParams, CallToolResult, TextContent, Tool

from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.core.settings import ChildrenSettings, PolicySettings, Settings
from batonworks.hub.server import HubRuntime


class GatedClient:
    """A child whose calls wait on a gate (or sleep `delay` seconds) and that counts how many run at once."""

    def __init__(self) -> None:
        self.gate = asyncio.Event()
        self.delay: float | None = None
        self.active = 0
        self.peak = 0

    async def call_tool(self, name: str, arguments: dict, **kwargs) -> CallToolResult:
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            if self.delay is None:
                await self.gate.wait()
            else:
                await asyncio.sleep(self.delay)
        finally:
            self.active -= 1
        return CallToolResult(content=[TextContent(type="text", text="ok")])


def read_only(name: str) -> Tool:
    return Tool(name=name, input_schema={"type": "object"}, annotations={"readOnlyHint": True})


class LimitCase(unittest.IsolatedAsyncioTestCase):
    """A runtime with two children and a gated fake client each; the subclasses set the limits."""

    limit, timeout, probe = 2, 60.0, 15.0

    async def asyncSetUp(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        servers = {sid: ServerConfig(sid, "python", (), root, {}, (), timeout_seconds=self.timeout)
                   for sid in ("logs-child", "sql-child")}
        routes = (ToolRoute("logs", "logs-child", "work", "logs__work"),
                  ToolRoute("sql", "sql-child", "check_connection", "sql__check_connection"))
        settings = Settings(policy=PolicySettings(mode="off"),
                            children=ChildrenSettings(max_concurrent_calls=self.limit, probe_timeout_seconds=self.probe))
        self.audit = MagicMock()
        self.runtime = HubRuntime(HubConfig(root / "hub.json", servers, routes), self.audit, settings)
        kept = root / "contracts" / "sql-child"  # its manifest declares check_connection a check: the probe timeout applies
        kept.mkdir(parents=True)
        (kept / "manifest.json").write_text(json.dumps({"schema": "batonworks.describe/v1", "protocol": "1.0", "domain": "data",
                                                        "tools": {"check_connection": {"kind": "check"}}}), encoding="utf-8")
        self.runtime.protocol_probe.contracts_root = root / "contracts"
        self.logs, self.sql = GatedClient(), GatedClient()
        self.runtime.child_connected("logs-child", self.logs, {"work": read_only("work")})
        self.runtime.child_connected("sql-child", self.sql, {"check_connection": read_only("check_connection")})

    def work(self, n: int) -> asyncio.Task:
        return asyncio.create_task(self.runtime.call_child_tool("logs__work", {"n": n}, request_id=f"r{n}"))

    def events(self, name: str) -> list[dict]:
        return [c.kwargs for c in self.audit.write.call_args_list if c.args[0] == name]

    async def settle(self) -> None:
        await asyncio.sleep(0.05)


class ChildLimitTest(LimitCase):
    async def test_single_calls_run_at_most_the_limit_at_once(self) -> None:
        tasks = [self.work(n) for n in range(5)]
        await self.settle()
        self.assertEqual(self.logs.active, 2)
        self.logs.gate.set()
        results = await asyncio.gather(*tasks)
        self.assertTrue(all(not r.is_error for r in results))
        self.assertEqual(self.logs.peak, 2)

    async def test_a_slot_wait_and_a_batch_together_never_exceed_the_limit(self) -> None:
        single = [self.work(n) for n in range(3)]
        calls = [{"tool": "logs__work", "arguments": {"n": 10 + n}} for n in range(3)]
        batch = asyncio.create_task(self.runtime.call_tool(
            SimpleNamespace(request_id="b2"), CallToolRequestParams(name="hub__batch", arguments={"calls": calls})))
        await self.settle()
        self.assertEqual(self.logs.active, 2)
        self.logs.gate.set()
        await asyncio.gather(*single, batch)
        self.assertEqual(self.logs.peak, 2)

    async def test_a_cancelled_waiting_call_and_a_cancelled_running_call_free_their_slots(self) -> None:
        tasks = [self.work(n) for n in range(4)]
        await self.settle()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual(self.logs.active, 0)
        self.logs.gate.set()
        result = await self.runtime.call_child_tool("logs__work", {"n": 99}, request_id="after")
        self.assertFalse(result.is_error)

    async def test_the_limit_is_per_child(self) -> None:
        tasks = [self.work(n) for n in range(4)]
        await self.settle()
        self.sql.delay = 0
        result = await self.runtime.call_child_tool("sql__check_connection", {}, request_id="probe")
        self.assertFalse(result.is_error)
        self.logs.gate.set()
        await asyncio.gather(*tasks)


class SlotWaitTimeoutTest(LimitCase):
    limit, timeout = 1, 0.4

    async def test_the_child_timeout_does_not_count_the_wait_for_a_slot(self) -> None:
        self.logs.delay = 0.3
        first, second = self.work(1), self.work(2)
        results = await asyncio.gather(first, second)  # the second waits 0.3 s and runs 0.3 s: 0.6 s in all, over 0.4 s
        self.assertEqual([r.is_error for r in results], [False, False])
        waits = sorted(e.get("queue_ms", 0) for e in self.events("tool.call.succeeded"))
        self.assertLess(waits[0], 100)  # the first call took a free slot
        self.assertGreaterEqual(waits[1], 250)  # the second waited for it

    async def test_a_call_that_waits_longer_than_the_child_timeout_fails_as_a_queue_timeout(self) -> None:
        ahead = [self.work(1)]  # holds the slot until its own timeout, at 0.4 s
        await asyncio.sleep(0.1)
        ahead.append(self.work(2))  # waits until 0.4 s, then holds the slot until 0.8 s
        await asyncio.sleep(0.1)
        busy = await self.runtime.call_child_tool("logs__work", {"n": 3}, request_id="late")
        self.assertTrue(busy.is_error)
        self.assertIn("busy", busy.content[0].text)
        self.assertIn("request_id=late", busy.content[0].text)
        (failed,) = [e for e in self.events("tool.call.failed") if e["request_id"] == "late"]
        self.assertEqual(failed["error_type"], "QueueTimeout")
        self.assertGreaterEqual(failed["queue_ms"], 350)
        self.logs.gate.set()
        await asyncio.gather(*ahead)


class ProbeTimeoutTest(LimitCase):
    limit, timeout, probe = 4, 5.0, 0.1

    async def test_a_probe_tool_fails_at_the_probe_timeout(self) -> None:
        self.sql.delay = 3
        started = asyncio.get_running_loop().time()
        result = await self.runtime.call_child_tool("sql__check_connection", {}, request_id="probe")
        self.assertTrue(result.is_error)
        self.assertLess(asyncio.get_running_loop().time() - started, 1.0)
        self.assertEqual(self.events("tool.call.failed")[-1]["error_type"], "TimeoutError")

    async def test_an_ordinary_read_keeps_the_child_timeout(self) -> None:
        self.logs.delay = 0.3  # longer than the probe timeout, far shorter than the child timeout
        result = await self.runtime.call_child_tool("logs__work", {"n": 1}, request_id="read")
        self.assertFalse(result.is_error)


if __name__ == "__main__":
    unittest.main()
