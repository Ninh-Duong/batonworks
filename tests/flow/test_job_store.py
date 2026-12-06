from __future__ import annotations

import tempfile
import time
import unittest
from datetime import datetime, timedelta, UTC
from pathlib import Path

from batonworks.hub.ext.activity_ui.tracker import ToolCallRecord
from tests.helpers.fakes import FakeProtector
from tests.helpers.legacy_jobs import insert_legacy_job, insert_legacy_pending_call


def _call(tool: str = "query_logs", *, server_id: str = "mcp-server-logs", client: str = "Codex",
          agent_role: str | None = None, state: str = "succeeded", duration_ms: int = 10,
          started_at: str = "2026-10-28T00:00:00+00:00") -> ToolCallRecord:
    return ToolCallRecord(server_id, tool, client, agent_role, started_at, started_at, duration_ms, state, None)




class JobStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        from batonworks.flow.store import JobStore

        self.temp = tempfile.TemporaryDirectory()
        self.now = datetime(2026, 10, 28, tzinfo=UTC)
        self.store = JobStore(
            Path(self.temp.name) / "jobs.sqlite3",
            protector=FakeProtector(),
            clock=lambda: self.now,
        )

    def tearDown(self) -> None:
        self.store.close()
        self.temp.cleanup()

    def test_encrypts_request_summary_and_details_and_returns_bounded_pages(self) -> None:
        job_id = insert_legacy_job(self.store, project="orders", question="Investigate ORD-1", env="prod")
        self.store.transition_job(job_id, "running", event="job.started")
        self.store.save_summary(job_id, "The service timed out.")
        self.store.save_encrypted_result(job_id, "logs-1", {"message": "sample-sensitive-log", "line": 1})
        raw_db = (Path(self.temp.name) / "jobs.sqlite3").read_bytes()

        self.assertNotIn(b"Investigate ORD-1", raw_db)
        self.assertNotIn(b"sample-sensitive-log", raw_db)
        self.assertEqual(self.store.get_job(job_id)["summary"], "The service timed out.")
        page = self.store.get_detail_page(job_id, "logs-1", offset=0, limit=12)
        self.assertEqual(len(page["content"]), 12)
        self.assertGreater(page["next_offset"], 0)

    def test_a_job_tolerates_a_summary_that_cannot_be_decrypted(self) -> None:
        class DpapiFailure(FakeProtector):
            def unprotect(self, data: bytes) -> bytes:
                if data.startswith(b"dpapi-broken"):
                    raise OSError("DPAPI could not decrypt")
                return super().unprotect(data)

        self.store.protector = DpapiFailure()
        good, foreign, broken = (insert_legacy_job(self.store, project="orders", question="q") for _ in range(3))
        for job_id in (good, foreign, broken):
            self.store.save_summary(job_id, "kept")
        self.store._connection.execute("UPDATE jobs SET summary_blob=? WHERE job_id=?", (b"foreign", foreign))
        self.store._connection.execute("UPDATE jobs SET summary_blob=? WHERE job_id=?", (b"dpapi-broken", broken))
        self.store._connection.commit()

        row = self.store.get_job(good)
        self.assertEqual((row["summary"], row["summary_unavailable"]), ("kept", False))
        for job_id in (foreign, broken):
            row = self.store.get_job(job_id)
            self.assertIsNone(row["summary"])
            self.assertTrue(row["summary_unavailable"])

    def test_evidence_refs_cover_every_source_id_and_filter_by_agent(self) -> None:
        job_id = insert_legacy_job(self.store, project="orders", question="q")
        for _ in range(150):
            self.store.append_event(job_id, "agent.started", agent="logs")
        self.store.append_event(job_id, "tool.call.succeeded", agent="logs", tool="logs__query_logs", source_id="logs-1")
        self.store.append_event(job_id, "tool.call.failed", agent="jira", tool="jira__read_ticket", source_id="jira-1")
        self.assertEqual(len(self.store.list_events(job_id)), 100)
        self.assertEqual([ref["source_id"] for ref in self.store.list_evidence_refs(job_id)], ["logs-1", "jira-1"])
        self.assertEqual(self.store.list_evidence_refs(job_id, agent="jira"), [
            {"source_id": "jira-1", "tool": "jira__read_ticket", "agent": "jira"},
        ])

    def test_rejects_invalid_state_transitions_and_marks_running_jobs_interrupted(self) -> None:
        queued = insert_legacy_job(self.store, project="orders", question="check")
        with self.assertRaises(ValueError):
            self.store.transition_job(queued, "completed", event="job.completed")

        active = insert_legacy_job(self.store, project="orders", question="check")
        self.store.transition_job(active, "running", event="job.started")
        interrupted = self.store.mark_running_interrupted()
        self.assertEqual(interrupted, 1)
        self.assertEqual(self.store.get_job(active)["state"], "interrupted")

    def test_purges_detail_blobs_after_thirty_days(self) -> None:
        job_id = insert_legacy_job(self.store, project="orders", question="check")
        self.store.save_encrypted_result(job_id, "source-1", {"value": "kept"})
        self.now += timedelta(days=31)

        self.assertEqual(self.store.purge_expired(), 1)
        with self.assertRaises(KeyError):
            self.store.get_job(job_id)
        with self.assertRaises(KeyError):
            self.store.get_detail_page(job_id, "source-1", offset=0, limit=100)

    def test_activity_calls_persist_safe_metadata_and_can_be_aggregated(self) -> None:
        self.assertEqual(self.store.record_tool_calls([
            _call(client="Antigravity", agent_role="logs", duration_ms=2000),
        ]), 1)
        raw_db = (Path(self.temp.name) / "jobs.sqlite3").read_bytes()

        report = self.store.activity_report(
            datetime(2026, 10, 28, tzinfo=UTC),
            datetime(2026, 10, 29, tzinfo=UTC),
        )

        self.assertEqual(report["summary"]["total_calls"], 1)
        self.assertEqual(report["summary"]["total_duration_ms"], 2000)
        self.assertEqual(report["by_child"][0]["server_id"], "mcp-server-logs")
        self.assertEqual(report["by_tool"][0]["tool"], "query_logs")
        self.assertEqual(report["by_client"][0]["client"], "Antigravity")
        self.assertEqual(report["events"][0]["agent_role"], "logs")
        self.assertNotIn(b"arguments", raw_db)
        columns = {
            row["name"] for row in self.store._connection.execute("PRAGMA table_info(tool_calls)").fetchall()
        }
        self.assertFalse({"arguments", "result", "prompt"} & columns)

    def test_activity_pagination_reports_whether_more_rows_exist(self) -> None:
        self.store.record_tool_calls([_call("first_tool"), _call("second_tool")])

        start = datetime(2026, 10, 28, tzinfo=UTC)
        end = datetime(2026, 10, 29, tzinfo=UTC)
        first_page = self.store.activity_report(start, end, offset=0, limit=1)
        last_page = self.store.activity_report(start, end, offset=1, limit=1)

        self.assertEqual(len(first_page["events"]), 1)
        self.assertTrue(first_page["has_more"])
        self.assertEqual(len(last_page["events"]), 1)
        self.assertFalse(last_page["has_more"])

    def test_activity_report_rejects_an_unbounded_offset(self) -> None:
        with self.assertRaises(ValueError):
            self.store.activity_report(
                datetime(2026, 10, 28, tzinfo=UTC),
                datetime(2026, 10, 29, tzinfo=UTC),
                offset=2**63,
            )

    def test_batch_insert_writes_all_rows_and_rejects_unknown_states(self) -> None:
        self.assertEqual(self.store.record_tool_calls([]), 0)
        self.store.record_tool_calls([_call(f"tool_{index}") for index in range(50)])
        report = self.store.activity_report(
            datetime(2026, 10, 28, tzinfo=UTC), datetime(2026, 10, 29, tzinfo=UTC),
        )
        self.assertEqual(report["summary"]["total_calls"], 50)
        with self.assertRaises(ValueError):
            self.store.record_tool_calls([_call(state="running")])

    def test_store_uses_normal_synchronous_mode_under_wal(self) -> None:
        mode = self.store._connection.execute("PRAGMA synchronous").fetchone()[0]
        self.assertEqual(mode, 1)  # NORMAL

    def test_rows_left_running_by_an_older_version_are_settled_on_open(self) -> None:
        from batonworks.flow.store import JobStore

        self.store._connection.execute(
            "INSERT INTO tool_calls(server_id, tool, client, started_at, state) VALUES "
            "('mcp-jira-sync', 'check_connection', 'Codex', '2026-10-28T00:00:00+00:00', 'running')"
        )
        self.store._connection.commit()
        reopened = JobStore(Path(self.temp.name) / "jobs.sqlite3", protector=FakeProtector(), clock=lambda: self.now)
        try:
            report = reopened.activity_report(
                datetime(2026, 10, 28, tzinfo=UTC), datetime(2026, 10, 29, tzinfo=UTC),
            )
        finally:
            reopened.close()
        self.assertEqual(report["events"][0]["state"], "interrupted")

    def test_tool_calls_expire_after_thirty_days(self) -> None:
        self.store.record_tool_calls([_call(server_id="mcp-jira-sync", tool="check_connection")])
        self.now += timedelta(days=31)
        self.store.purge_expired()
        expired = self.store.activity_report(
            datetime(2026, 10, 28, tzinfo=UTC),
            datetime(2026, 10, 29, tzinfo=UTC),
        )
        self.assertEqual(expired["summary"]["total_calls"], 0)


class PendingApprovalRetirementTest(unittest.TestCase):
    """A store an earlier version wrote can hold pending writes; opening it settles their jobs and drops the table once."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "jobs.sqlite3"
        self.now = datetime(2026, 10, 28, tzinfo=UTC)
        self.stores = []

    def open(self):
        from batonworks.flow.store import JobStore

        store = JobStore(self.path, protector=FakeProtector(), clock=lambda: self.now)
        self.stores.append(store)
        self.addCleanup(store.close)
        return store

    def tables(self, store) -> set[str]:
        return {row["name"] for row in store._connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def waiting_job(self, store) -> str:
        job_id = insert_legacy_job(store, project="orders", question="write")
        store.transition_job(job_id, "running", event="job.started")
        insert_legacy_pending_call(store, job_id, "jira__sync_ticket", {"issue_key": "EX-1"}, agent="ticket")
        return job_id

    def test_a_new_store_has_no_pending_calls_table(self) -> None:
        self.assertNotIn("pending_calls", self.tables(self.open()))

    def test_opening_a_store_with_a_waiting_write_settles_its_job_and_drops_the_table(self) -> None:
        first = self.open()
        job_id = self.waiting_job(first)
        self.assertEqual(first.get_job(job_id)["state"], "awaiting_approval")
        first.close()
        store = self.open()
        job = store.get_job(job_id)
        self.assertEqual(job["state"], "partial")
        self.assertIn("no longer supports", job["summary"])
        self.assertEqual(store.list_events(job_id, limit=20)[-1]["event"], "approval.expired")
        self.assertNotIn("pending_calls", self.tables(store))

    def test_the_summary_a_waiting_job_already_has_is_kept(self) -> None:
        first = self.open()
        job_id = self.waiting_job(first)
        first.save_summary(job_id, "Partial findings")
        first.close()
        self.assertEqual(self.open().get_job(job_id)["summary"], "Partial findings")

    def test_reopening_after_the_retirement_changes_nothing(self) -> None:
        first = self.open()
        job_id = self.waiting_job(first)
        first.close()
        second = self.open()
        events = second.list_events(job_id, limit=20)
        second.close()
        self.assertEqual(self.open().list_events(job_id, limit=20), events)


class _CountingProtector(FakeProtector):
    def __init__(self) -> None:
        self.unprotected = 0

    def unprotect(self, data: bytes) -> bytes:
        self.unprotected += 1
        return super().unprotect(data)


class JobStoreScaleTest(unittest.TestCase):
    """P7/P8: paging decrypts a result once; the lookups have indexes."""

    def setUp(self) -> None:
        from batonworks.flow.store import JobStore

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.protector = _CountingProtector()
        self.now = datetime(2026, 10, 28, tzinfo=UTC)
        self.store = JobStore(Path(self.temp.name) / "jobs.sqlite3", protector=self.protector, clock=lambda: self.now)
        self.addCleanup(self.store.close)

    def test_paging_one_result_decrypts_it_once(self) -> None:
        job_id = insert_legacy_job(self.store, project="orders", question="check")
        self.store.save_encrypted_result(job_id, "logs-1", {"rows": ["x" * 50] * 100})
        before = self.protector.unprotected
        pages = [self.store.get_detail_page(job_id, "logs-1", offset=offset, limit=1000) for offset in (0, 1000, 2000)]
        self.assertEqual(self.protector.unprotected - before, 1)
        self.assertTrue(pages[0]["content"].startswith('{"rows":'))

    def test_a_replaced_result_is_read_again_not_served_from_the_cache(self) -> None:
        job_id = insert_legacy_job(self.store, project="orders", question="check")
        self.store.save_encrypted_result(job_id, "logs-1", {"v": "old"})
        self.assertIn("old", self.store.get_detail_page(job_id, "logs-1", offset=0, limit=100)["content"])
        self.store.save_encrypted_result(job_id, "logs-1", {"v": "new"})
        self.assertIn("new", self.store.get_detail_page(job_id, "logs-1", offset=0, limit=100)["content"])

    def test_an_expired_result_is_not_served_from_the_cache(self) -> None:
        job_id = insert_legacy_job(self.store, project="orders", question="check")
        self.store.save_encrypted_result(job_id, "logs-1", {"v": "kept"})
        self.store.get_detail_page(job_id, "logs-1", offset=0, limit=100)
        self.now += timedelta(days=31)
        with self.assertRaises(KeyError):
            self.store.get_detail_page(job_id, "logs-1", offset=0, limit=100)

    def _page_decrypts(self, job_id: str) -> int:
        before = self.protector.unprotected
        self.store.get_detail_page(job_id, "logs-1", offset=0, limit=100)
        return self.protector.unprotected - before

    def test_the_decrypted_page_is_dropped_by_a_purge(self) -> None:
        job_id = insert_legacy_job(self.store, project="orders", question="check")
        self.store.save_encrypted_result(job_id, "logs-1", {"v": "kept"})
        self.assertEqual(self._page_decrypts(job_id), 1)
        self.assertEqual(self._page_decrypts(job_id), 0)  # served from the cache
        self.store.purge_expired()
        self.assertEqual(self._page_decrypts(job_id), 1)  # the purge dropped the plaintext

    def test_the_decrypted_page_is_dropped_after_a_short_time(self) -> None:
        from unittest.mock import patch

        job_id = insert_legacy_job(self.store, project="orders", question="check")
        self.store.save_encrypted_result(job_id, "logs-1", {"v": "kept"})
        with patch("batonworks.flow.store._DETAIL_CACHE_SECONDS", 0.05):
            self.assertEqual(self._page_decrypts(job_id), 1)
            time.sleep(0.4)  # the timer has dropped the plaintext, with no further read
            self.assertEqual(self._page_decrypts(job_id), 1)

    def test_closing_the_store_drops_the_decrypted_page_and_its_timer(self) -> None:
        job_id = insert_legacy_job(self.store, project="orders", question="check")
        self.store.save_encrypted_result(job_id, "logs-1", {"v": "kept"})
        self._page_decrypts(job_id)
        self.store.close()
        self.assertIsNone(self.store._detail_cache)
        self.assertIsNone(self.store._detail_timer)

    def test_jobs_are_listed_by_state_and_an_unknown_state_is_refused(self) -> None:
        first = insert_legacy_job(self.store, project="orders", question="a")
        second = insert_legacy_job(self.store, project="orders", question="b")
        self.store.transition_job(first, "running", event="job.started")
        self.assertEqual(self.store.list_job_ids_by_state("queued"), [second])
        self.assertEqual(self.store.list_job_ids_by_state("running"), [first])
        with self.assertRaises(ValueError):
            self.store.list_job_ids_by_state("nope")

    def test_state_and_time_lookups_have_indexes(self) -> None:
        indexed = {row[1] for row in self.store._connection.execute("SELECT * FROM pragma_index_list('jobs')")}
        self.assertTrue({"jobs_state_idx", "jobs_created_idx", "jobs_expires_idx"} <= indexed)
        plan = " ".join(str(tuple(row)) for row in self.store._connection.execute(
            "EXPLAIN QUERY PLAN SELECT job_id FROM jobs WHERE state='queued'"))
        self.assertIn("jobs_state_idx", plan)


if __name__ == "__main__":
    unittest.main()
