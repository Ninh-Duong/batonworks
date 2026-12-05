"""The controller of the plan and diff gates (spec 011 T095, FR-047, AC-5)."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from typing import Any

from batonworks.flow.gates import GateController, GateError, expire_loop
from batonworks.flow.store import JobStore
from tests.helpers.runs import Clock, FakeProtector

SUBJECT = "Add a retry to the order sync.\nFiles: sync.py, sync_test.py."
WAIT = timedelta(minutes=30)


class FakeEngine:
    """Records what the controller tells the engine."""

    def __init__(self) -> None:
        self.decided: list[tuple[str, str, bool]] = []
        self.expired: list[tuple[str, str]] = []
        self.failing: set[str] = set()
        self.worktrees = {"run_with_tree": "work/run_with_tree"}

    async def gate_decided(self, run_id: str, gate: str, approved: bool) -> None:
        self.decided.append((run_id, gate, approved))

    async def gate_expired(self, run_id: str, gate: str) -> None:
        if run_id in self.failing:
            raise RuntimeError("the engine failed")
        self.expired.append((run_id, gate))

    async def remove_worktree(self, run_id: str) -> dict[str, Any]:
        if run_id == "run_unknown":
            raise KeyError(run_id)
        return {"removed": run_id in self.worktrees, "path": self.worktrees.get(run_id)}


class GateTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.clock = Clock()
        self.store = JobStore(Path(folder.name) / "jobs.sqlite3", protector=FakeProtector(), clock=self.clock, retention_days=30)
        self.addCleanup(self.store.close)
        self.engine = FakeEngine()
        self.controller = GateController(self.store, self.engine, wait=WAIT)

    def new_gate(self, gate: str = "plan", subject: str = SUBJECT, *, state: str = "awaiting_gate") -> tuple[str, str]:
        run_id = self.store.create_run("ticket-to-pr", "implement AB-123")
        if state != "planning":
            self.store.set_run_state(run_id, state)
        return run_id, self.store.create_gate(run_id, gate, subject)

    async def refused(self, awaitable: Any, status: int) -> GateError:
        with self.assertRaises(GateError) as caught:
            await awaitable
        self.assertEqual(caught.exception.status, status)
        return caught.exception

    def stored(self, run_id: str, gate: str = "plan") -> dict[str, Any]:
        return self.store.get_gate(run_id, gate)


class DecisionTest(GateTestCase):
    async def test_approve_and_reject_are_checked_against_the_digest_and_the_engine_hears_each_once(self) -> None:
        approved_run, approved_digest = self.new_gate()
        rejected_run, rejected_digest = self.new_gate("diff")
        self.assertEqual(await self.controller.decide(approved_run, "plan", "approve", approved_digest, channel="cli"),
                         {"state": "approved"})
        self.assertEqual(await self.controller.decide(rejected_run, "diff", "reject", rejected_digest, channel="status-app"),
                         {"state": "rejected"})
        self.assertEqual(self.engine.decided, [(approved_run, "plan", True), (rejected_run, "diff", False)])
        self.assertEqual(self.stored(approved_run)["state"], "approved")
        self.assertEqual(self.stored(rejected_run, "diff")["state"], "rejected")

    async def test_a_wrong_digest_is_refused_and_the_gate_stays_pending(self) -> None:
        run_id, digest = self.new_gate()
        error = await self.refused(self.controller.decide(run_id, "plan", "approve", "0" * 64, channel="cli"), 400)
        self.assertIn("digest", str(error))
        self.assertEqual(self.stored(run_id)["state"], "pending")
        self.assertEqual(self.engine.decided, [])
        await self.controller.decide(run_id, "plan", "approve", digest, channel="cli")  # the shown digest still works

    async def test_a_gate_reopened_with_a_new_subject_refuses_the_old_digest(self) -> None:
        run_id, old = self.new_gate()
        new = self.store.create_gate(run_id, "plan", SUBJECT + "\nAlso: update the docs.")
        await self.refused(self.controller.decide(run_id, "plan", "approve", old, channel="cli"), 400)
        self.assertEqual(await self.controller.decide(run_id, "plan", "approve", new, channel="cli"), {"state": "approved"})

    async def test_the_channel_is_stored_and_any_other_is_refused(self) -> None:
        first, first_digest = self.new_gate()
        second, second_digest = self.new_gate()
        await self.controller.decide(first, "plan", "approve", first_digest, channel="cli")
        await self.controller.decide(second, "plan", "reject", second_digest, channel="status-app")
        self.assertEqual((self.stored(first)["channel"], self.stored(second)["channel"]), ("cli", "status-app"))
        third, third_digest = self.new_gate()
        for channel in ("mcp", "", "CLI"):
            with self.subTest(channel=channel):
                await self.refused(self.controller.decide(third, "plan", "approve", third_digest, channel=channel), 400)
        self.assertEqual(self.stored(third)["state"], "pending")
        self.assertEqual(len(self.engine.decided), 2)

    async def test_a_bad_action_or_digest_is_refused_before_the_store(self) -> None:
        run_id, digest = self.new_gate()
        await self.refused(self.controller.decide(run_id, "plan", "maybe", digest, channel="cli"), 400)
        await self.refused(self.controller.decide(run_id, "plan", "approve", "", channel="cli"), 400)
        self.assertEqual(self.stored(run_id)["state"], "pending")

    async def test_a_second_decision_is_refused_and_the_first_stands(self) -> None:
        run_id, digest = self.new_gate()
        await self.controller.decide(run_id, "plan", "approve", digest, channel="cli")
        error = await self.refused(self.controller.decide(run_id, "plan", "reject", digest, channel="cli"), 409)
        self.assertIn("already approved", str(error))
        await self.refused(self.controller.decide(run_id, "plan", "approve", digest, channel="cli"), 409)
        self.assertEqual(self.stored(run_id)["state"], "approved")
        self.assertEqual(self.engine.decided, [(run_id, "plan", True)])

    async def test_two_decisions_at_once_let_exactly_one_win(self) -> None:
        run_id, digest = self.new_gate()
        results = await asyncio.gather(
            self.controller.decide(run_id, "plan", "approve", digest, channel="cli"),
            self.controller.decide(run_id, "plan", "reject", digest, channel="status-app"),
            return_exceptions=True,
        )
        self.assertEqual(sorted(isinstance(item, GateError) for item in results), [False, True])
        self.assertEqual(len(self.engine.decided), 1)

    async def test_an_unknown_run_or_gate_is_a_404(self) -> None:
        run_id, digest = self.new_gate()
        await self.refused(self.controller.decide("run_nope", "plan", "approve", digest, channel="cli"), 404)
        await self.refused(self.controller.decide(run_id, "diff", "approve", digest, channel="cli"), 404)
        await self.refused(self.controller.decide(run_id, "other", "approve", digest, channel="cli"), 404)
        await self.refused(self.controller.subject("run_nope", "plan"), 404)
        self.assertEqual(self.engine.decided, [])

    async def test_a_refusal_never_holds_the_subject(self) -> None:
        run_id, _ = self.new_gate(subject="SECRET-SUBJECT-TEXT")
        wrong_digest = await self.refused(self.controller.decide(run_id, "plan", "approve", "bad", channel="cli"), 400)
        wrong_gate = await self.refused(self.controller.decide(run_id, "diff", "approve", "bad", channel="cli"), 404)
        for error in (wrong_digest, wrong_gate):
            self.assertNotIn("SECRET-SUBJECT-TEXT", str(error))


class ExpiryTest(GateTestCase):
    async def test_an_old_gate_is_settled_the_engine_hears_it_and_a_later_approve_is_refused(self) -> None:
        old_run, old_digest = self.new_gate()
        self.clock.now += timedelta(minutes=20)
        young_run, young_digest = self.new_gate("diff")
        self.clock.now += timedelta(minutes=10)  # the first is 30 minutes old, the second 10
        self.assertEqual(await self.controller.expire(), [(old_run, "plan")])
        self.assertEqual(self.engine.expired, [(old_run, "plan")])
        self.assertEqual(self.stored(old_run)["state"], "expired")
        error = await self.refused(self.controller.decide(old_run, "plan", "approve", old_digest, channel="cli"), 409)
        self.assertIn("expired", str(error))
        self.assertEqual(self.engine.decided, [])
        await self.controller.decide(young_run, "diff", "approve", young_digest, channel="cli")  # still open
        self.assertEqual(await self.controller.expire(), [])
        self.assertEqual(self.engine.expired, [(old_run, "plan")])  # told once

    async def test_a_failing_engine_does_not_keep_the_other_runs_from_hearing(self) -> None:
        first, _ = self.new_gate()
        second, _ = self.new_gate()
        self.engine.failing.add(first)
        self.clock.now += WAIT
        with self.assertLogs("batonworks.flow.gates", level="WARNING") as logged:
            expired = await self.controller.expire()
        self.assertEqual(expired, [(first, "plan"), (second, "plan")])
        self.assertEqual(self.engine.expired, [(second, "plan")])
        self.assertNotIn("the engine failed", "\n".join(logged.output))

    async def test_the_loop_settles_each_round_survives_a_failed_one_and_ends_when_cancelled(self) -> None:
        class Controller:
            rounds = 0

            async def expire(self) -> list[tuple[str, str]]:
                self.rounds += 1
                if self.rounds == 2:
                    raise RuntimeError("the store was busy")
                return []

        sleeps: list[float] = []

        async def sleep(seconds: float) -> None:
            sleeps.append(seconds)
            if len(sleeps) == 3:
                raise asyncio.CancelledError

        controller = Controller()
        with self.assertLogs("batonworks.flow.gates", level="WARNING"), self.assertRaises(asyncio.CancelledError):
            await expire_loop(controller, 5.0, sleep=sleep)  # type: ignore[arg-type]
        self.assertEqual((controller.rounds, sleeps), (3, [5.0, 5.0, 5.0]))

    async def test_the_loop_settles_real_gates(self) -> None:
        run_id, _ = self.new_gate()
        self.clock.now += WAIT

        async def stop(_: float) -> None:
            raise asyncio.CancelledError

        with self.assertRaises(asyncio.CancelledError):
            await expire_loop(self.controller, sleep=stop)
        self.assertEqual(self.engine.expired, [(run_id, "plan")])


class ReadTest(GateTestCase):
    async def test_pending_lists_the_waiting_gates_oldest_first_with_a_one_line_summary(self) -> None:
        long_subject = "Plan\n\n" + "word " * 100
        first, first_digest = self.new_gate(subject=long_subject)
        self.clock.now += timedelta(minutes=1)
        second, second_digest = self.new_gate("diff", "diff --git a/x b/x\n+one line")
        self.new_gate(state="cancelled")  # a gate of a run that no longer waits is not listed
        listed = await self.controller.pending()
        self.assertEqual([(item["run_id"], item["gate"]) for item in listed], [(first, "plan"), (second, "diff")])
        self.assertEqual([item["digest"] for item in listed], [first_digest, second_digest])
        self.assertEqual({item["pipeline"] for item in listed}, {"ticket-to-pr"})
        self.assertEqual(set(listed[0]), {"run_id", "pipeline", "gate", "digest", "summary"})
        self.assertNotIn("\n", listed[0]["summary"])
        self.assertTrue(listed[0]["summary"].startswith("Plan word word"))
        self.assertLessEqual(len(listed[0]["summary"]), 200)
        self.assertEqual(listed[1]["summary"], "diff --git a/x b/x +one line")

    async def test_a_decided_gate_leaves_the_pending_list(self) -> None:
        run_id, digest = self.new_gate()
        await self.controller.decide(run_id, "plan", "reject", digest, channel="cli")
        self.assertEqual(await self.controller.pending(), [])

    async def test_the_subject_is_paged_by_characters_and_every_page_names_the_same_digest(self) -> None:
        text = "".join(f"line {number}\n" for number in range(40))
        run_id, digest = self.new_gate(subject=text)
        pages, offset = [], 0
        while offset is not None:
            page = await self.controller.subject(run_id, "plan", offset=offset, limit=50)
            self.assertEqual((page["gate"], page["digest"], page["state"]), ("plan", digest, "pending"))
            self.assertLessEqual(len(page["subject"]), 50)
            pages.append(page["subject"])
            offset = page["next_offset"]
        self.assertEqual("".join(pages), text)
        self.assertEqual(len(pages), -(-len(text) // 50))
        whole = await self.controller.subject(run_id, "plan")
        self.assertEqual((whole["subject"], whole["next_offset"]), (text, None))

    async def test_a_page_with_a_bad_offset_or_limit_is_refused(self) -> None:
        run_id, _ = self.new_gate()
        for offset, limit in ((-1, 10), (0, 0), (0, 10001)):
            with self.subTest(offset=offset, limit=limit):
                await self.refused(self.controller.subject(run_id, "plan", offset=offset, limit=limit), 400)

    async def test_a_decided_gate_still_shows_its_subject_and_state(self) -> None:
        run_id, digest = self.new_gate()
        await self.controller.decide(run_id, "plan", "approve", digest, channel="cli")
        page = await self.controller.subject(run_id, "plan")
        self.assertEqual((page["state"], page["subject"]), ("approved", SUBJECT))


class StateTest(GateTestCase):
    async def test_the_gate_of_a_cancelled_or_finished_run_cannot_be_decided(self) -> None:
        run_id, digest = self.new_gate()
        self.store.set_run_state(run_id, "cancelled")
        await self.refused(self.controller.decide(run_id, "plan", "approve", digest, channel="cli"), 409)
        self.assertEqual((self.stored(run_id)["state"], self.engine.decided), ("pending", []))  # nothing was recorded either

    async def test_a_decision_the_engine_cannot_carry_out_is_an_error_not_a_silent_success(self) -> None:
        run_id, digest = self.new_gate()

        async def fails(run: str, gate: str, approved: bool) -> None:
            raise RuntimeError("the engine failed")

        self.engine.gate_decided = fails
        error = await self.refused(self.controller.decide(run_id, "plan", "approve", digest, channel="cli"), 500)
        self.assertIn("recorded but the run could not go on", str(error))
        self.assertNotIn("engine failed", str(error))
        self.assertEqual(self.stored(run_id)["state"], "approved")  # the decision stays recorded


class WorktreeTest(GateTestCase):
    async def test_removal_goes_to_the_engine_and_an_unknown_run_is_a_404(self) -> None:
        self.assertEqual(await self.controller.remove_worktree("run_with_tree"), {"removed": True, "path": "work/run_with_tree"})
        self.assertEqual(await self.controller.remove_worktree("run_without"), {"removed": False, "path": None})
        await self.refused(self.controller.remove_worktree("run_unknown"), 404)

    async def test_a_run_that_is_still_working_is_a_409_and_not_a_server_error(self) -> None:
        async def busy(run_id: str) -> dict[str, Any]:
            raise ValueError("The run is still working.")

        self.engine.remove_worktree = busy
        error = await self.refused(self.controller.remove_worktree("run_with_tree"), 409)
        self.assertEqual(str(error), "The run is still working.")


class GateErrorTest(unittest.TestCase):
    def test_a_refusal_carries_its_sentence_and_status(self) -> None:
        error = GateError("There is no such gate on this run.", 404)
        self.assertEqual((str(error), error.status), ("There is no such gate on this run.", 404))


if __name__ == "__main__":
    unittest.main()
