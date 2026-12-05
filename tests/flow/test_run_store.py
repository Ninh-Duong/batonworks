"""The run tables added to the encrypted job store (spec 011 T061, data-model.md)."""
from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from batonworks.flow.run_store import GATE_CHANNELS, GATES, RUN_STATES, RUN_TRANSITIONS
from batonworks.flow.store import JobStore
from tests.helpers.legacy_jobs import insert_legacy_job

SECRET = "plain-text-secret-marker"


class FakeProtector:
    """Marks every sealed blob so a test can see what reached the file; unprotect reverses it."""
    available = True

    def protect(self, data: bytes) -> bytes:
        return b"SEALED:" + bytes(reversed(data))

    def unprotect(self, data: bytes) -> bytes:
        assert data.startswith(b"SEALED:"), "a blob was stored without protect"
        return bytes(reversed(data[len(b"SEALED:"):]))


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class StateTablesTest(unittest.TestCase):
    def test_every_state_has_transitions_that_lead_to_known_states(self) -> None:
        self.assertEqual(set(RUN_TRANSITIONS), set(RUN_STATES))
        self.assertTrue(all(target in RUN_STATES for targets in RUN_TRANSITIONS.values() for target in targets))
        self.assertEqual((RUN_TRANSITIONS["done"], RUN_TRANSITIONS["cancelled"]), (set(), set()))

    def test_a_gate_is_decided_only_in_the_status_app_or_the_cli(self) -> None:
        self.assertEqual((GATES, GATE_CHANNELS), (("plan", "diff"), ("status-app", "cli")))


class RunStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "jobs.sqlite3"
        self.clock = Clock()
        self.store = JobStore(self.path, protector=FakeProtector(), clock=self.clock, retention_days=30)
        self.addCleanup(self.store.close)

    def raw(self, sql: str, *params) -> list[tuple]:
        connection = sqlite3.connect(self.path)
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def new_run(self, **changes) -> str:
        return self.store.create_run("analyze-ticket", f"read AB-123 {SECRET}", **changes)

    # --- tables on an existing database ---------------------------------------------------------------------

    def test_the_run_tables_join_an_existing_job_database_and_keep_its_rows(self) -> None:
        old = Path(self.path.parent) / "old.sqlite3"
        connection = sqlite3.connect(old)
        connection.executescript("""
            CREATE TABLE jobs (job_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, state TEXT NOT NULL,
                request_blob BLOB, summary_blob BLOB, expires_at TEXT NOT NULL);
            INSERT INTO jobs VALUES ('old-job', '2026-12-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00', 'completed', NULL, NULL,
                '2027-01-01T00:00:00+00:00');
        """)
        connection.commit()
        connection.close()
        store = JobStore(old, protector=FakeProtector(), clock=self.clock)
        self.addCleanup(store.close)
        self.assertEqual(store.get_job("old-job")["state"], "completed")
        reader = sqlite3.connect(old)
        try:
            tables = {row[0] for row in reader.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            reader.close()
        self.assertTrue({"runs", "run_steps", "run_evidence", "run_gates"} <= tables)

    def test_opening_the_store_twice_changes_nothing(self) -> None:
        run_id = self.new_run()
        self.store.close()
        again = JobStore(self.path, protector=FakeProtector(), clock=self.clock)
        self.addCleanup(again.close)
        self.assertEqual(again.get_run(run_id)["pipeline"], "analyze-ticket")

    # --- runs -----------------------------------------------------------------------------------------------

    def test_a_new_run_starts_planning_with_its_request_sealed(self) -> None:
        run_id = self.new_run(project="orders", env="dev")
        self.assertRegex(run_id, r"^run_[0-9a-f]{32}$")
        run = self.store.get_run(run_id)
        self.assertEqual((run["state"], run["pipeline"], run["project"], run["env"]), ("planning", "analyze-ticket", "orders", "dev"))
        self.assertEqual((run["request"], run["workflow"], run["report"], run["question"]), (f"read AB-123 {SECRET}", None, None, None))
        self.assertEqual((run["partial"], run["failed"], run["choices"]), (False, False, []))

    def test_the_request_workflow_report_and_question_are_sealed_in_the_file(self) -> None:
        run_id = self.new_run()
        self.store.save_run_workflow(run_id, {"pipeline": "analyze-ticket", "note": SECRET})
        self.store.save_run_report(run_id, f"report {SECRET}")
        self.store.set_run_state(run_id, "running")
        self.store.set_run_state(run_id, "awaiting_choice", choices=["stop"], question={"text": f"next? {SECRET}"})
        for table in ("runs",):
            for row in self.raw(f"SELECT * FROM {table}"):
                for value in row:
                    self.assertNotIn(SECRET.encode(), value if isinstance(value, bytes) else str(value).encode())
        run = self.store.get_run(run_id)
        self.assertEqual(run["workflow"]["note"], SECRET)
        self.assertEqual((run["report"], run["question"]["text"]), (f"report {SECRET}", f"next? {SECRET}"))

    def test_an_unknown_run_is_a_key_error(self) -> None:
        with self.assertRaises(KeyError):
            self.store.get_run("run_nope")
        with self.assertRaises(KeyError):
            self.store.set_run_state("run_nope", "running")

    def run_at(self, state: str) -> str:
        """A new run walked to `state` along the shortest allowed path."""
        paths = {"planning": (), "running": ("running",), "awaiting_choice": ("running", "awaiting_choice"),
                 "done": ("running", "awaiting_choice", "done")}
        run_id = self.new_run()
        for step in paths[state]:
            self.store.set_run_state(run_id, step, choices=["stop"] if step == "awaiting_choice" else None)
        return run_id

    def test_the_states_follow_the_state_machine(self) -> None:
        run_id = self.new_run()
        for state in ("running", "awaiting_input", "running", "awaiting_gate", "running", "awaiting_choice", "done"):
            self.store.set_run_state(run_id, state, choices=["stop"] if state == "awaiting_choice" else None)
        self.assertEqual(self.store.get_run(run_id)["state"], "done")

    def test_a_change_the_state_machine_does_not_allow_is_refused(self) -> None:
        for source, target in (("planning", "done"), ("running", "done"), ("awaiting_choice", "running"), ("done", "running")):
            with self.subTest(source=source, target=target), self.assertRaises(ValueError):
                self.store.set_run_state(self.run_at(source), target)

    def test_every_non_final_state_can_be_cancelled_and_cancelled_is_final(self) -> None:
        for path in ((), ("running",), ("running", "awaiting_input"), ("running", "awaiting_gate"),
                     ("running", "awaiting_choice")):
            run_id = self.new_run()
            for state in path:
                self.store.set_run_state(run_id, state, choices=["stop"] if state == "awaiting_choice" else None)
            self.store.set_run_state(run_id, "cancelled")
            with self.assertRaises(ValueError):
                self.store.set_run_state(run_id, "running")

    def test_awaiting_choice_needs_choices_and_keeps_the_partial_and_failed_flags(self) -> None:
        run_id = self.new_run()
        self.store.set_run_state(run_id, "running")
        with self.assertRaisesRegex(ValueError, "choices"):
            self.store.set_run_state(run_id, "awaiting_choice")
        self.store.set_run_state(run_id, "awaiting_choice", choices=["investigate-more", "stop"], partial=True, failed=True)
        run = self.store.get_run(run_id)
        self.assertEqual((run["partial"], run["failed"], run["choices"]), (True, True, ["investigate-more", "stop"]))

    def test_a_state_change_returns_the_state_it_left_and_the_pipeline_can_be_set_after_planning(self) -> None:
        run_id = self.store.create_run("", "request")
        self.assertEqual(self.store.set_run_state(run_id, "running"), "planning")
        self.store.set_run_pipeline(run_id, "analyze-ticket")
        self.assertEqual(self.store.get_run(run_id)["pipeline"], "analyze-ticket")
        with self.assertRaises(KeyError):
            self.store.set_run_pipeline("run_nope", "x")

    def test_a_run_waiting_for_input_may_ask_again(self) -> None:
        run_id = self.new_run()
        self.store.set_run_state(run_id, "awaiting_input", question={"text": "which project?"})
        self.store.set_run_state(run_id, "awaiting_input", question={"text": "which environment?"})
        self.assertEqual(self.store.get_run(run_id)["question"]["text"], "which environment?")

    def test_an_unknown_state_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.store.set_run_state(self.new_run(), "flying")

    def test_runs_can_be_listed_by_state_newest_first(self) -> None:
        first, second = self.new_run(), self.new_run()
        self.clock.now += timedelta(seconds=5)
        third = self.new_run()
        self.store.set_run_state(second, "running")
        self.assertEqual([r["run_id"] for r in self.store.list_runs()], [third, second, first])
        self.assertEqual([r["run_id"] for r in self.store.list_runs(state="running")], [second])
        with self.assertRaises(ValueError):
            self.store.list_runs(state="flying")

    def test_a_run_started_through_a_job_keeps_the_job_id(self) -> None:
        job_id = insert_legacy_job(self.store, project="orders", question="why", env="dev")
        run_id = self.new_run(job_id=job_id)
        self.assertEqual(self.store.get_run(run_id)["job_id"], job_id)

    # --- steps ----------------------------------------------------------------------------------------------

    def test_a_step_records_the_digest_of_its_exact_input_and_seals_input_and_output(self) -> None:
        run_id = self.new_run()
        self.store.save_step(run_id, "source", agent="source", state="running", input_text=f"task {SECRET}")
        self.store.save_step(run_id, "source", agent="source", state="ok", input_text=f"task {SECRET}",
                             output={"summary": SECRET}, calls=3, duration_ms=1200)
        (step,) = self.store.list_steps(run_id)
        self.assertEqual((step["step_id"], step["agent"], step["round"], step["state"], step["calls"], step["duration_ms"]),
                         ("source", "source", 1, "ok", 3, 1200))
        self.assertEqual(step["input_digest"], hashlib.sha256(f"task {SECRET}".encode()).hexdigest())
        self.assertEqual((step["input"], step["output"]), (f"task {SECRET}", {"summary": SECRET}))
        for row in self.raw("SELECT * FROM run_steps"):
            self.assertNotIn(SECRET.encode(), b"".join(v if isinstance(v, bytes) else str(v).encode() for v in row))

    def test_each_round_of_a_step_is_its_own_row(self) -> None:
        run_id = self.new_run()
        self.store.save_step(run_id, "write", agent="writer", state="ok", input_text="one", round=1)
        self.store.save_step(run_id, "write", agent="writer", state="ok", input_text="two", round=2)
        self.assertEqual([(s["round"], s["input"]) for s in self.store.list_steps(run_id)], [(1, "one"), (2, "two")])

    def test_a_step_state_must_be_known(self) -> None:
        with self.assertRaises(ValueError):
            self.store.save_step(self.new_run(), "x", agent="source", state="odd")

    # --- evidence -------------------------------------------------------------------------------------------

    def test_evidence_is_sealed_listed_in_order_and_paged(self) -> None:
        run_id = self.new_run()
        self.store.save_evidence(run_id, "source-1", agent="source", tool="source__read", summary=f"found {SECRET} " + "x" * 50)
        self.store.save_evidence(run_id, "ticket-1", agent="ticket", tool="jira__read_ticket", summary="ticket text", result_id="r-abc")
        listed = self.store.list_evidence(run_id)
        self.assertEqual([(e["source_id"], e["agent"], e["tool"], e["result_id"]) for e in listed],
                         [("source-1", "source", "source__read", None), ("ticket-1", "ticket", "jira__read_ticket", "r-abc")])
        self.assertNotIn("summary", listed[0])  # a listing holds no content
        page = self.store.get_evidence_page(run_id, "source-1", offset=0, limit=20)
        self.assertEqual((page["offset"], page["next_offset"], len(page["content"])), (0, 20, 20))
        last = self.store.get_evidence_page(run_id, "source-1", offset=20, limit=500)
        self.assertIsNone(last["next_offset"])
        for row in self.raw("SELECT summary FROM run_evidence"):
            self.assertNotIn(SECRET.encode(), row[0])
        with self.assertRaises(KeyError):
            self.store.get_evidence_page(run_id, "nope", offset=0, limit=10)

    def test_the_same_source_id_in_another_run_is_separate(self) -> None:
        first, second = self.new_run(), self.new_run()
        self.store.save_evidence(first, "source-1", agent="source", tool="t", summary="one")
        self.store.save_evidence(second, "source-1", agent="source", tool="t", summary="two")
        self.assertEqual(self.store.get_evidence_page(second, "source-1", offset=0, limit=10)["content"], "two")

    # --- gates ----------------------------------------------------------------------------------------------

    def test_a_gate_is_pending_with_the_digest_of_what_was_shown(self) -> None:
        run_id = self.new_run()
        digest = self.store.create_gate(run_id, "plan", f"the plan {SECRET}")
        self.assertEqual(digest, hashlib.sha256(f"the plan {SECRET}".encode()).hexdigest())
        gate = self.store.get_gate(run_id, "plan")
        self.assertEqual((gate["state"], gate["subject_digest"], gate["subject"], gate["decided_at"], gate["channel"]),
                         ("pending", digest, f"the plan {SECRET}", None, None))
        for row in self.raw("SELECT subject FROM run_gates"):
            self.assertNotIn(SECRET.encode(), row[0])

    def test_an_approval_is_valid_only_for_the_digest_that_was_shown(self) -> None:
        run_id = self.new_run()
        digest = self.store.create_gate(run_id, "diff", "diff v1")
        with self.assertRaisesRegex(ValueError, "digest"):
            self.store.decide_gate(run_id, "diff", "approve", "0" * 64, channel="cli")
        self.assertEqual(self.store.get_gate(run_id, "diff")["state"], "pending")
        self.assertEqual(self.store.decide_gate(run_id, "diff", "approve", digest, channel="status-app"), "approved")
        gate = self.store.get_gate(run_id, "diff")
        self.assertEqual((gate["state"], gate["channel"]), ("approved", "status-app"))
        self.assertIsNotNone(gate["decided_at"])

    def test_a_gate_is_decided_once(self) -> None:
        run_id = self.new_run()
        digest = self.store.create_gate(run_id, "plan", "p")
        self.store.decide_gate(run_id, "plan", "reject", digest, channel="cli")
        self.assertEqual(self.store.get_gate(run_id, "plan")["state"], "rejected")
        with self.assertRaisesRegex(ValueError, "already"):
            self.store.decide_gate(run_id, "plan", "approve", digest, channel="cli")

    def test_a_gate_is_decided_only_through_the_status_app_or_the_cli(self) -> None:
        run_id = self.new_run()
        digest = self.store.create_gate(run_id, "plan", "p")
        for channel in ("mcp", "flow__answer", ""):
            with self.subTest(channel), self.assertRaisesRegex(ValueError, "channel"):
                self.store.decide_gate(run_id, "plan", "approve", digest, channel=channel)
        with self.assertRaisesRegex(ValueError, "action"):
            self.store.decide_gate(run_id, "plan", "maybe", digest, channel="cli")

    def test_only_plan_and_diff_are_gates_and_a_gate_is_created_once_per_subject(self) -> None:
        run_id = self.new_run()
        with self.assertRaises(ValueError):
            self.store.create_gate(run_id, "merge", "x")
        self.store.create_gate(run_id, "plan", "first")
        second = self.store.create_gate(run_id, "plan", "revised")  # a new subject replaces the pending one
        self.assertEqual(self.store.get_gate(run_id, "plan")["subject_digest"], second)

    def test_a_gate_that_waited_too_long_expires(self) -> None:
        run_id = self.new_run()
        digest = self.store.create_gate(run_id, "plan", "p")
        self.clock.now += timedelta(minutes=31)
        expired = self.store.expire_gates(timedelta(minutes=30))
        self.assertEqual(expired, [(run_id, "plan")])
        self.assertEqual(self.store.get_gate(run_id, "plan")["state"], "expired")
        with self.assertRaisesRegex(ValueError, "already|expired"):
            self.store.decide_gate(run_id, "plan", "approve", digest, channel="cli")

    def test_pending_gates_are_listed_for_the_status_app(self) -> None:
        first, second = self.new_run(), self.new_run()
        self.store.create_gate(first, "plan", "a")
        self.store.create_gate(second, "diff", "b")
        self.store.decide_gate(second, "diff", "reject", self.store.get_gate(second, "diff")["subject_digest"], channel="cli")
        self.assertEqual([(g["run_id"], g["gate"]) for g in self.store.list_pending_gates()], [(first, "plan")])

    # --- retention ------------------------------------------------------------------------------------------

    def test_an_expired_run_and_everything_of_it_is_purged(self) -> None:
        old, young = self.new_run(), None
        self.store.save_step(old, "source", agent="source", state="ok", input_text="i")
        self.store.save_evidence(old, "source-1", agent="source", tool="t", summary="s")
        self.store.create_gate(old, "plan", "p")
        self.clock.now += timedelta(days=20)
        young = self.new_run()
        self.clock.now += timedelta(days=11)  # the old run is 31 days old, the young one 11
        self.store.purge_expired()
        self.assertEqual([r["run_id"] for r in self.store.list_runs()], [young])
        for table in ("run_steps", "run_evidence", "run_gates"):
            self.assertEqual(self.raw(f"SELECT COUNT(*) FROM {table}"), [(0,)])

    def test_the_existing_job_retention_is_unchanged(self) -> None:
        job_id = insert_legacy_job(self.store, project="orders", question="why", env="dev")
        self.clock.now += timedelta(days=31)
        self.assertEqual(self.store.purge_expired(), 1)
        with self.assertRaises(KeyError):
            self.store.get_job(job_id)


if __name__ == "__main__":
    unittest.main()
