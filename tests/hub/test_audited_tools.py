"""Hub-owned tools (`hub__plan`, `hub__workflow`, provider tools) leave the same started and finished audit lines as a child call."""
from __future__ import annotations

import asyncio
import re
import tempfile
import unittest
from pathlib import Path

from mcp.types import CallToolResult, TextContent

from tests.helpers.workflow import call, create_plan, runtime_fixture


def text_result(text: str, *, error: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=error)


class AuditedToolsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.runtime, _client = runtime_fixture(Path(self.tmp.name))

    def lines(self, tool: str) -> list[tuple[str, dict]]:
        return [(c.args[0], c.kwargs) for c in self.runtime.audit.write.call_args_list
                if c.kwargs.get("tool") == tool and c.args[0].startswith("tool.call.")]

    async def test_plan_and_workflow_write_started_and_succeeded_with_a_duration(self) -> None:
        pid = await create_plan(self.runtime)
        await call(self.runtime, "hub__workflow", {"hub_plan_id": pid, "action": "status"})
        for tool in ("hub__plan", "hub__workflow"):
            with self.subTest(tool=tool):
                events = self.lines(tool)
                self.assertEqual([name for name, _ in events], ["tool.call.started", "tool.call.succeeded"])
                started, finished = events[0][1], events[1][1]
                self.assertEqual(started["request_id"], finished["request_id"])
                self.assertEqual((finished["server"], finished["feature"]), ("batonworks", "hub"))
                self.assertIn("duration_ms", finished)

    async def test_an_error_result_is_a_failed_call_without_task_text(self) -> None:
        result = await call(self.runtime, "hub__workflow", {"hub_plan_id": "missing", "action": "status"})
        self.assertTrue(result.is_error)
        events = self.lines("hub__workflow")
        self.assertEqual([name for name, _ in events], ["tool.call.started", "tool.call.failed"])
        self.assertEqual(events[1][1]["error_type"], "ToolError")
        self.assertNotIn("missing", repr(self.runtime.audit.write.call_args_list))

    async def test_a_provider_tool_is_audited_by_its_name(self) -> None:
        async def provider_call() -> CallToolResult:
            return text_result("run started")

        result = await self.runtime.audited("flow__start", "7", provider_call)
        self.assertEqual(result.content[0].text, "run started")
        self.assertEqual([name for name, _ in self.lines("flow__start")], ["tool.call.started", "tool.call.succeeded"])

    async def test_a_raised_exception_is_audited_and_reraised(self) -> None:
        async def broken() -> CallToolResult:
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            await self.runtime.audited("flow__start", "8", broken)
        events = self.lines("flow__start")
        self.assertEqual([name for name, _ in events], ["tool.call.started", "tool.call.failed"])
        self.assertEqual(events[1][1]["error_type"], "RuntimeError")

    async def test_a_cancelled_call_is_audited_as_interrupted(self) -> None:
        async def slow() -> CallToolResult:
            await asyncio.sleep(30)
            return text_result("late")

        task = asyncio.create_task(self.runtime.audited("flow__start", "9", slow))
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual([name for name, _ in self.lines("flow__start")], ["tool.call.started", "tool.call.interrupted"])


class WorkflowRefusalAuditTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.runtime, _client = runtime_fixture(Path(self.tmp.name))
        self.pid = await create_plan(self.runtime)

    def refusals(self) -> list[dict]:
        return [c.kwargs for c in self.runtime.audit.write.call_args_list if c.args[0] == "hub.workflow.refused"]

    async def test_a_policy_refusal_names_its_reason_and_has_no_retry_hint(self) -> None:
        result = await call(self.runtime, "logs__read_ai_context", {"hub_plan_id": self.pid, "snapshot": "s", "file": "f"})
        self.assertTrue(result.is_error)
        (event,) = self.refusals()
        self.assertEqual(event["reason"], "policy")
        self.assertNotIn("retry_after", event)
        self.assertNotRegex(result.content[0].text, r"Retry after")

    async def test_a_busy_refusal_carries_reason_and_retry_after(self) -> None:
        workflow = self.runtime.plans.get(self.pid).workflow
        await workflow.lock.acquire()  # a call is running
        try:
            result = await call(self.runtime, "hub__workflow", {"hub_plan_id": self.pid, "action": "report",
                                                                "decision": "cache_miss", "refs": []})
        finally:
            workflow.lock.release()
        self.assertTrue(result.is_error)
        (event,) = self.refusals()
        self.assertEqual((event["reason"], event["retry_after"]), ("busy", 5))
        self.assertRegex(result.content[0].text, r"Retry after 5 s\.$")
        self.assertNotIn("task", event)
        self.assertTrue(re.search(r"Calls are active", result.content[0].text))
