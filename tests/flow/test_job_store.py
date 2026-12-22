from __future__ import annotations

import tempfile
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

    def test_an_old_job_and_its_events_and_details_are_purged_when_they_expire(self) -> None:
        """Nothing reads the tables of versions before the flow engine; their rows only expire (spec 018, FR-012)."""
        job_id = insert_legacy_job(self.store, project="orders", question="check")
        self.store._connection.execute(
            "INSERT INTO details(job_id,source_id,created_at,expires_at,result_blob) VALUES(?,?,?,?,?)",
            (job_id, "source-1", self.now.isoformat(), (self.now + timedelta(days=30)).isoformat(), b"sealed"),
        )
        self.store._connection.commit()
        self.now += timedelta(days=31)
        self.assertEqual(self.store.purge_expired(), 1)
        for table in ("jobs", "events", "details"):
            self.assertEqual(self.store._connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)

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


class OldStoreTest(unittest.TestCase):
    """A store an earlier version wrote opens as it is: its rows are neither settled nor dropped (spec 018, FR-011)."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "jobs.sqlite3"

    def open(self):
        from batonworks.flow.store import JobStore

        store = JobStore(self.path, protector=FakeProtector(), clock=lambda: datetime(2026, 10, 28, tzinfo=UTC))
        self.addCleanup(store.close)
        return store

    @staticmethod
    def tables(store) -> set[str]:
        return {row["name"] for row in store._connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def test_a_new_store_has_no_pending_calls_table(self) -> None:
        self.assertNotIn("pending_calls", self.tables(self.open()))

    def test_a_store_with_a_waiting_write_opens_and_keeps_its_rows(self) -> None:
        first = self.open()
        job_id = insert_legacy_job(first, project="orders", question="write")
        insert_legacy_pending_call(first, job_id, "jira__sync_ticket", {"issue_key": "EX-1"}, agent="ticket")
        first.close()
        store = self.open()
        self.assertIn("pending_calls", self.tables(store))
        state = store._connection.execute("SELECT state FROM jobs WHERE job_id=?", (job_id,)).fetchone()["state"]
        self.assertEqual(state, "awaiting_approval")


class JobStoreScaleTest(unittest.TestCase):
    """P8: the lookups of the old jobs table have indexes (the purge uses them)."""

    def setUp(self) -> None:
        from batonworks.flow.store import JobStore

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = JobStore(Path(self.temp.name) / "jobs.sqlite3", protector=FakeProtector())
        self.addCleanup(self.store.close)

    def test_state_and_time_lookups_have_indexes(self) -> None:
        indexed = {row[1] for row in self.store._connection.execute("SELECT * FROM pragma_index_list('jobs')")}
        self.assertTrue({"jobs_state_idx", "jobs_created_idx", "jobs_expires_idx"} <= indexed)
        plan = " ".join(str(tuple(row)) for row in self.store._connection.execute(
            "EXPLAIN QUERY PLAN SELECT job_id FROM jobs WHERE state='queued'"))
        self.assertIn("jobs_state_idx", plan)


if __name__ == "__main__":
    unittest.main()
