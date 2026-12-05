"""Pending write approvals through the admin channel (`CompatJobs.resolve_pending_approval`; spec 011 Phase D).

Approval is admin-only: there is no one-time code and no MCP tool. The agents of a run only read, so nothing makes a new
pending write; the ones an earlier version left are still decided here. An approved write runs once, exactly as stored; a
rejection keeps the summary; a write nobody decides settles when the job window has passed.
"""
from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from mcp.types import CallToolResult, TextContent

from batonworks.app.flow_wiring import write_executor
from batonworks.core.projects import ProjectConfig
from batonworks.flow.approvals import ApprovalMixin
from batonworks.flow.compat_jobs import CompatJobs
from batonworks.flow.store import JobStore
from tests.helpers.fakes import FakeProtector
from tests.helpers.legacy_jobs import insert_legacy_job, insert_legacy_pending_call

WRITE_TOOL = "jira__sync_ticket"
WRITE_ARGUMENTS = {"issue_key": "EX-1", "force": True}
WAIT = 5


class _Writes:
    """The executor `app` injects: it records the approved writes instead of reaching a hub."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict, str, str | None]] = []
        self.hang = False
        self.fail = False
        self.started = asyncio.Event()

    async def __call__(self, name, arguments, *, request_id, agent_role):
        self.calls.append((name, arguments, request_id, agent_role))
        self.started.set()
        if self.hang:
            await asyncio.sleep(30)
        if self.fail:
            raise RuntimeError("child down")
        return CallToolResult(content=[TextContent(type="text", text="written")])


class WriteExecutorWiringTest(unittest.IsolatedAsyncioTestCase):
    async def test_app_runs_an_approved_write_through_the_hub_call_path_as_the_investigation_client(self) -> None:
        calls: list[tuple[str, dict, dict]] = []

        async def call_child_tool(name, arguments, **metadata):
            calls.append((name, arguments, metadata))
            return CallToolResult(content=[TextContent(type="text", text="written")])

        execute = write_executor(SimpleNamespace(call_child_tool=call_child_tool))
        result = await execute(WRITE_TOOL, WRITE_ARGUMENTS, request_id="job:1", agent_role="ticket")
        self.assertEqual(result.content[0].text, "written")
        self.assertEqual(calls, [(WRITE_TOOL, WRITE_ARGUMENTS, {"request_id": "job:1", "client_name": "investigation", "agent_role": "ticket"})])


class ApprovalTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
        self.store = JobStore(Path(folder.name) / "jobs.sqlite3", protector=FakeProtector(), clock=lambda: self.now)
        self.addCleanup(self.store.close)
        self.writes = _Writes()
        self.jobs = CompatJobs(engine=None, store=self.store, execute_write=self.writes, projects={"orders": ProjectConfig("orders", ("dev",))}, agents={})
        self.addAsyncCleanup(self.jobs.close)

    def pending_write(self, question: str = "sync the ticket") -> str:
        job_id = insert_legacy_job(self.store, project="orders", question=question, env="dev")
        self.store.transition_job(job_id, "running", event="job.started")
        insert_legacy_pending_call(self.store, job_id, WRITE_TOOL, WRITE_ARGUMENTS, agent="ticket")
        return job_id

    async def decide(self, job_id: str, *, approve: bool) -> dict:
        result = await self.jobs.resolve_pending_approval(job_id, approve=approve)
        task = self.jobs._tasks.get(job_id)
        if task is not None:
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), WAIT)
        return result


class ApproveTest(ApprovalTestCase):
    async def test_the_one_time_code_path_is_gone(self) -> None:
        self.assertFalse(hasattr(self.jobs, "approve_job"))
        self.assertNotIn("hub__approve_job", {tool.name for tool in self.jobs.tool_definitions()})
        self.assertTrue(isinstance(self.jobs, ApprovalMixin))

    async def test_an_admin_approval_runs_the_stored_write_once_and_keeps_its_result(self) -> None:
        job_id = self.pending_write()
        result = await self.decide(job_id, approve=True)
        self.assertEqual(result, {"job_id": job_id, "action": "approve", "applied": True})
        self.assertEqual(self.writes.calls, [(WRITE_TOOL, WRITE_ARGUMENTS, f"job:{job_id}", "ticket")])
        self.assertIsNone(self.store.get_pending_call(job_id))
        self.assertFalse((await self.decide(job_id, approve=True))["applied"])
        self.assertEqual(len(self.writes.calls), 1)
        job = self.store.get_job(job_id)
        self.assertEqual(job["state"], "partial")
        self.assertIn("The approved write completed.", job["summary"])
        self.assertIsNotNone(self.store.get_detail_page(job_id, "approved-write", offset=0, limit=100)["content"])

    async def test_an_expired_approval_runs_nothing(self) -> None:
        job_id = self.pending_write()
        self.now += timedelta(minutes=11)  # the approval lives for 10 minutes
        self.assertFalse((await self.decide(job_id, approve=True))["applied"])
        self.assertEqual(self.writes.calls, [])

    async def test_an_unknown_job_is_not_approved(self) -> None:
        result = await self.decide("job-does-not-exist", approve=True)
        self.assertEqual(result, {"job_id": "job-does-not-exist", "action": "approve", "applied": False})
        self.assertEqual(self.writes.calls, [])

    async def test_a_write_that_fails_ends_the_job_partial_without_leaking_the_error(self) -> None:
        self.writes.fail = True
        job_id = self.pending_write()
        await self.decide(job_id, approve=True)
        job = self.store.get_job(job_id)
        self.assertEqual(job["state"], "partial")
        self.assertEqual(job["summary"], "RuntimeError: approved write could not be completed.")
        self.assertNotIn("child down", job["summary"])
        self.assertEqual(self.store.list_events(job_id)[-2]["event"], "approved_write.failed")


class ListAndRejectTest(ApprovalTestCase):
    async def test_admin_can_list_approve_and_reject_pending_writes(self) -> None:
        approve_id, reject_id = self.pending_write(), self.pending_write()
        pending = await self.jobs.list_pending_approvals()
        self.assertEqual([item["job_id"] for item in pending], [approve_id, reject_id])
        self.assertEqual(pending[0]["argument_keys"], ["force", "issue_key"])
        self.assertNotIn("EX-1", repr(pending))  # never the values
        self.assertEqual(await self.decide(approve_id, approve=True), {"job_id": approve_id, "action": "approve", "applied": True})
        self.assertEqual([(name, arguments) for name, arguments, *_ in self.writes.calls], [(WRITE_TOOL, WRITE_ARGUMENTS)])
        self.assertEqual(await self.decide(reject_id, approve=False), {"job_id": reject_id, "action": "reject", "applied": True})
        self.assertEqual(self.store.get_job(reject_id)["state"], "partial")
        self.assertEqual(await self.jobs.list_pending_approvals(), [])

    async def test_a_rejection_runs_nothing_and_keeps_its_summary(self) -> None:
        job_id = self.pending_write()
        await self.decide(job_id, approve=False)
        self.assertEqual(self.writes.calls, [])
        self.assertIn("rejected", self.store.get_job(job_id)["summary"].lower())


class RestartTest(ApprovalTestCase):
    async def test_restart_settles_expired_approvals_and_times_out_the_younger_ones(self) -> None:
        start = self.now
        old = insert_legacy_job(self.store, project="orders", question="old", env="dev")
        self.now = start + timedelta(minutes=10)
        young = insert_legacy_job(self.store, project="orders", question="young", env="dev")
        for job_id in (old, young):
            self.store.transition_job(job_id, "running", event="job.started")
            insert_legacy_pending_call(self.store, job_id, WRITE_TOOL, WRITE_ARGUMENTS)
        self.now = start + timedelta(minutes=24, seconds=59.9)
        waiting = self.jobs.watch_pending_approvals()
        self.assertEqual(waiting, 1)
        self.assertEqual(self.store.get_job(old)["state"], "partial")
        self.assertEqual(self.store.get_job(young)["state"], "awaiting_approval")
        self.now = start + timedelta(minutes=26)
        await asyncio.wait_for(asyncio.gather(*self.jobs._timers), WAIT)
        for job_id in (old, young):
            self.assertEqual(self.store.get_job(job_id)["state"], "partial")
            self.assertEqual(self.store.list_events(job_id)[-1]["event"], "approval.expired")
            self.assertIsNone(self.store.get_pending_call(job_id))


class ShutdownTest(ApprovalTestCase):
    async def test_an_approved_write_cancelled_at_shutdown_ends_interrupted_off_the_event_loop(self) -> None:
        self.writes.hang = True
        seen: list[int] = []
        original = self.jobs._settle_interrupted

        def record(job_id: str) -> None:
            seen.append(threading.get_ident())
            original(job_id)

        self.jobs._settle_interrupted = record
        job_id = self.pending_write()
        self.assertTrue((await self.jobs.resolve_pending_approval(job_id, approve=True))["applied"])
        await asyncio.wait_for(self.writes.started.wait(), WAIT)
        task = self.jobs._tasks[job_id]
        task.cancel()  # what shutdown does
        await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(self.store.get_job(job_id)["state"], "interrupted")
        self.assertNotIn(job_id, self.jobs._tasks)
        self.assertEqual(len(seen), 1)
        self.assertNotEqual(seen[0], threading.get_ident())

    async def test_close_cancels_the_approved_writes_and_the_timers(self) -> None:
        self.writes.hang = True
        job_id = self.pending_write()
        await self.jobs.resolve_pending_approval(job_id, approve=True)
        await asyncio.wait_for(self.writes.started.wait(), WAIT)
        await asyncio.wait_for(self.jobs.close(), WAIT)
        self.assertEqual(self.store.get_job(job_id)["state"], "interrupted")
        self.assertEqual((self.jobs._tasks, self.jobs._timers), ({}, set()))


if __name__ == "__main__":
    unittest.main()
