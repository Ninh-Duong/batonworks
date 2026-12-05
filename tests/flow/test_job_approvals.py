"""jobs/approvals.py through the admin channel (JobRunner.resolve_pending_approval; T123, T036, US2, US4).

Approval is admin-only: there is no one-time code and no MCP tool. An approved write runs once; an approval is refused
when no one is left to run it; a rejection stops the job and keeps its summary.
"""
from __future__ import annotations

import asyncio
import unittest
from datetime import UTC, datetime, timedelta

from batonworks.flow.approvals import ApprovalMixin
from tests.helpers.jobs import _Runtime, _runner

WRITE_TOOL = "jira__sync_ticket"
WRITE_ARGUMENTS = {"issue_key": "EX-1", "force": True}


class ApproveJobTest(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
        self.runtime = _Runtime([])

    def _pending_write(self, runner) -> str:
        job_id = runner.store.create_job(project="orders", question="sync the ticket")
        runner.store.transition_job(job_id, "running", event="job.started")
        runner.store.create_pending_call(job_id, WRITE_TOOL, WRITE_ARGUMENTS, agent="jira")
        return job_id

    def _decide(self, runner, job_id: str, *, approve: bool) -> dict:
        async def exercise() -> dict:
            result = await runner.resolve_pending_approval(job_id, approve=approve)
            task = runner._tasks.get(job_id)
            if task is not None:
                await asyncio.gather(task, return_exceptions=True)
            return result

        return asyncio.run(exercise())

    def test_the_one_time_code_path_is_gone(self) -> None:
        with _runner(self.runtime, {}, clock=lambda: self.now) as runner:
            self._pending_write(runner)
            self.assertFalse(hasattr(runner, "approve_job"))
            self.assertFalse(hasattr(runner, "_approval_codes"))
            self.assertNotIn("hub__approve_job", {tool.name for tool in runner.tool_definitions()})

    def test_an_admin_approval_runs_the_stored_write_once(self) -> None:
        with _runner(self.runtime, {}, clock=lambda: self.now) as runner:
            job_id = self._pending_write(runner)
            result = self._decide(runner, job_id, approve=True)
            self.assertEqual(result, {"job_id": job_id, "action": "approve", "applied": True})
            self.assertEqual(self.runtime.calls, [(WRITE_TOOL, WRITE_ARGUMENTS)])
            self.assertIsNone(runner.store.get_pending_call(job_id))
            self.assertFalse(self._decide(runner, job_id, approve=True)["applied"])
            self.assertEqual(len(self.runtime.calls), 1)

    def test_an_expired_approval_runs_nothing(self) -> None:
        with _runner(self.runtime, {}, clock=lambda: self.now) as runner:
            job_id = self._pending_write(runner)
            self.now += timedelta(minutes=11)  # the approval lives for 10 minutes
            self.assertFalse(self._decide(runner, job_id, approve=True)["applied"])
            self.assertEqual(self.runtime.calls, [])

    def test_an_unknown_job_is_not_approved(self) -> None:
        with _runner(self.runtime, {}, clock=lambda: self.now) as runner:
            result = self._decide(runner, "job-does-not-exist", approve=True)
            self.assertEqual(result, {"job_id": "job-does-not-exist", "action": "approve", "applied": False})
            self.assertEqual(self.runtime.calls, [])

    def test_the_approval_mixin_is_part_of_the_runner(self) -> None:
        from batonworks.flow.runner import JobRunner

        self.assertTrue(issubclass(JobRunner, ApprovalMixin))

    def test_approval_is_refused_when_the_job_runs_but_no_specialist_waits(self) -> None:
        async def exercise() -> None:
            with _runner(self.runtime, {}, clock=lambda: self.now) as runner:
                job_id = self._pending_write(runner)
                runner._tasks[job_id] = asyncio.create_task(asyncio.sleep(30))  # the job task, summarizing
                try:
                    result = await runner.resolve_pending_approval(job_id, approve=True)
                finally:
                    runner._tasks.pop(job_id).cancel()
                self.assertEqual(result, {"job_id": job_id, "action": "approve", "applied": False})
                self.assertEqual(runner.store.get_job(job_id)["state"], "awaiting_approval")
                self.assertEqual(self.runtime.calls, [])

        asyncio.run(exercise())

    def test_a_failing_job_settles_while_awaiting_approval(self) -> None:
        with _runner(self.runtime, {}, clock=lambda: self.now) as runner:
            job_id = self._pending_write(runner)
            runner._fail_job(job_id, RuntimeError("boom"))
            self.assertEqual(runner.store.get_job(job_id)["state"], "failed")
            self.assertIsNone(runner.store.get_pending_call(job_id))

    def test_a_finishing_job_keeps_the_summary_of_a_settled_job(self) -> None:
        with _runner(self.runtime, {}, clock=lambda: self.now) as runner:
            job_id = self._pending_write(runner)
            self.assertTrue(runner.store.reject_pending_call(job_id))
            kept = runner.store.get_job(job_id)["summary"]
            runner._finish_job(job_id, "late summary", "completed")
            job = runner.store.get_job(job_id)
            self.assertEqual((job["state"], job["summary"]), ("partial", kept))

    def test_admin_can_list_approve_and_reject_pending_writes(self) -> None:
        async def exercise() -> None:
            with _runner(self.runtime, {}, clock=lambda: self.now) as runner:
                approve_id = self._pending_write(runner)
                reject_id = self._pending_write(runner)
                pending = await runner.list_pending_approvals()
                self.assertEqual([item["job_id"] for item in pending], [approve_id, reject_id])
                self.assertEqual(pending[0]["argument_keys"], ["force", "issue_key"])
                self.assertNotIn("EX-1", repr(pending))

                approved = await runner.resolve_pending_approval(approve_id, approve=True)
                self.assertEqual(approved, {"job_id": approve_id, "action": "approve", "applied": True})
                if approve_id in runner._tasks:
                    await runner._tasks[approve_id]
                self.assertEqual(self.runtime.calls, [(WRITE_TOOL, WRITE_ARGUMENTS)])

                rejected = await runner.resolve_pending_approval(reject_id, approve=False)
                self.assertEqual(rejected, {"job_id": reject_id, "action": "reject", "applied": True})
                self.assertEqual(runner.store.get_job(reject_id)["state"], "partial")
                self.assertEqual(await runner.list_pending_approvals(), [])

        asyncio.run(exercise())


if __name__ == "__main__":
    unittest.main()
