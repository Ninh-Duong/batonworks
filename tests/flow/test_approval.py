from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, UTC
from pathlib import Path

from tests.helpers.fakes import FakeProtector


class _Runtime:
    public_tools = []
    audit = type("Audit", (), {"redact_content": staticmethod(lambda value, limit=2000: value[:limit])})()


class ApprovalStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        from batonworks.flow.store import JobStore

        self.temp = tempfile.TemporaryDirectory()
        self.now = datetime(2026, 10, 28, tzinfo=UTC)
        self.store = JobStore(
            Path(self.temp.name) / "jobs.sqlite3", protector=FakeProtector(), clock=lambda: self.now,
        )
        self.job_id = self.store.create_job(project="orders", question="write")
        self.store.transition_job(self.job_id, "running", event="job.started")

    def tearDown(self) -> None:
        self.store.close()
        self.temp.cleanup()

    def _runner(self):
        from batonworks.llm.config import AGENT_ROLES, AgentConfig
        from batonworks.core.projects import ProjectConfig
        from batonworks.flow.runner import JobRunner

        agents = {role: AgentConfig(role, None, None) for role in AGENT_ROLES}
        return JobRunner(
            store=self.store, runtime=_Runtime(), projects={"orders": ProjectConfig("orders", ("dev",))}, agents=agents,
        )

    def test_admin_approval_is_one_time_and_bound_to_exact_pending_call(self) -> None:
        self.store.create_pending_call(
            self.job_id, "logs__export_openobserve_logs", {"env": "prod", "org": "safe-test"}, agent="logs",
        )
        self.assertEqual(self.store.get_pending_call(self.job_id)["agent"], "logs")
        self.assertTrue(self.store.approve_pending_call(self.job_id))
        self.assertFalse(self.store.approve_pending_call(self.job_id))
        self.assertEqual(self.store.get_job(self.job_id)["state"], "running")
        self.assertEqual(self.store.consume_approved_call(self.job_id), (
            "logs__export_openobserve_logs", {"env": "prod", "org": "safe-test"},
        ))

    def test_expired_approval_is_not_accepted(self) -> None:
        self.store.create_pending_call(self.job_id, "jira__sync_ticket", {"issue_key": "EX-1"})
        self.now += timedelta(minutes=11)
        self.assertFalse(self.store.approve_pending_call(self.job_id))
        self.assertEqual(self.store.get_job(self.job_id)["state"], "awaiting_approval")

    def test_restart_expires_approval_waits_older_than_the_job_window(self) -> None:
        self.store.create_pending_call(self.job_id, "jira__sync_ticket", {"issue_key": "EX-1", "force": True})
        young = self.store.create_job(project="orders", question="young")
        self.store.transition_job(young, "running", event="job.started")
        self.store.create_pending_call(young, "jira__sync_ticket", {"issue_key": "EX-2", "force": True})

        self.now += timedelta(minutes=10)
        self.assertEqual(self.store.expire_awaiting_approval(timedelta(minutes=15)), [])
        self.now += timedelta(minutes=6)
        self.assertEqual(self.store.expire_awaiting_approval(timedelta(minutes=15), job_id=young), [young])

        self.assertEqual(self.store.get_job(young)["state"], "partial")
        self.assertIsNone(self.store.get_pending_call(young))
        self.assertIn("approval window ended", self.store.get_job(young)["summary"])
        events = [event["event"] for event in self.store.list_events(young)]
        self.assertEqual(events[-1], "approval.expired")
        self.assertEqual(self.store.get_job(self.job_id)["state"], "awaiting_approval")  # filtered by job_id
        self.assertEqual(self.store.expire_awaiting_approval(timedelta(minutes=15)), [self.job_id])


if __name__ == "__main__":
    unittest.main()
