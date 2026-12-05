"""P4: plan metadata is saved by one coalescing writer, not once per workflow call."""
from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from batonworks.core.config import HubConfig
from batonworks.hub.planning import hub_plan
from batonworks.hub.planning.policy import CallFacts, PlanCatalog
from batonworks.hub.server import HubRuntime
from batonworks.core.settings import PolicySettings, Settings

CATALOG = PlanCatalog({"logs__query": CallFacts("logs__query", "logs-child", True, False)})


def _plan_args(task: str) -> dict:
    return {"task": task, "servers": ["logs-child"], "steps": ["logs__query"]}


class PlanSnapshotWriterTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.audit = MagicMock()
        self.runtime = HubRuntime(
            HubConfig(root / "hub.json", {}, ()), self.audit, Settings(policy=PolicySettings(mode="off")),
            plan_path=root / "plans.json",
        )
        interval = patch.object(hub_plan, "_SNAPSHOT_INTERVAL_SECONDS", 0.01)
        interval.start()
        self.addCleanup(interval.stop)

    async def settle(self) -> None:
        while self.runtime._plan_writer is not None and not self.runtime._plan_writer.done():
            await asyncio.sleep(0.01)

    async def test_a_burst_of_changes_is_written_a_few_times_not_once_per_change(self) -> None:
        written: list[int] = []
        with patch.object(hub_plan, "write_snapshot", lambda path, entries: written.append(len(entries))),                 patch.object(hub_plan, "_SNAPSHOT_INTERVAL_SECONDS", 0.3):
            for index in range(50):
                if index == 49:
                    self.runtime.plans.create(_plan_args("last"), CATALOG)
                self.runtime._schedule_plan_save()
                await asyncio.sleep(0)
            await self.settle()
        self.assertLessEqual(len(written), 4)
        self.assertEqual(written[-1], 1)  # the write that ended the burst holds the latest state

    async def test_a_failed_write_is_audited_and_the_next_change_still_saves(self) -> None:
        calls: list[int] = []

        def flaky(path: Path, entries: list) -> None:
            calls.append(1)
            if len(calls) == 1:
                raise PermissionError("denied")

        with patch.object(hub_plan, "write_snapshot", flaky):
            self.runtime._schedule_plan_save()
            await self.settle()
            self.runtime._schedule_plan_save()
            await self.settle()
        self.assertEqual(len(calls), 2)
        failed = [c for c in self.audit.write.call_args_list if c.args[0] == "plan.snapshot.failed"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0].kwargs["error_type"], "PermissionError")

    async def test_closing_the_children_writes_a_pending_snapshot(self) -> None:
        written: list[int] = []
        with patch.object(hub_plan, "write_snapshot", lambda path, entries: written.append(len(entries))), \
                patch.object(hub_plan, "_SNAPSHOT_INTERVAL_SECONDS", 30.0):
            self.runtime._schedule_plan_save()
            await asyncio.sleep(0.05)  # the first write is done; the writer now waits out its interval
            self.runtime.plans.create(_plan_args("late"), CATALOG)
            self.runtime._schedule_plan_save()
            await self.runtime.close_children()
        self.assertEqual(written, [0, 1])

    async def test_flush_during_a_running_write_never_lets_the_older_snapshot_land_last(self) -> None:
        release = threading.Event()
        started = threading.Event()
        landed: list[int] = []

        def slow_first(path: Path, entries: list) -> None:
            if not landed and not started.is_set():
                started.set()
                release.wait(5)  # the first write is still running when shutdown flushes
            landed.append(len(entries))

        with patch.object(hub_plan, "write_snapshot", slow_first):
            self.runtime._schedule_plan_save()
            while not started.is_set():
                await asyncio.sleep(0.005)
            self.runtime.plans.create(_plan_args("newer"), CATALOG)
            self.runtime._schedule_plan_save()
            flush = asyncio.ensure_future(self.runtime.flush_plan_snapshot())
            await asyncio.sleep(0.1)
            release.set()
            await flush
            await asyncio.sleep(0.1)  # a thread that outlived its cancelled await would land here
        self.assertEqual(landed[-1], 1)

    def test_a_write_with_an_older_sequence_than_the_last_one_is_skipped(self) -> None:
        written: list[int] = []
        with patch.object(hub_plan, "write_snapshot", lambda path, entries: written.append(len(entries))):
            path = Path(self.tmp.name) / "plans.json"
            self.runtime._write_plan_snapshot(path, [{}, {}], 2)
            self.runtime._write_plan_snapshot(path, [{}], 1)
        self.assertEqual(written, [2])


class PlanSnapshotWithoutLoopTest(unittest.TestCase):
    def test_without_a_running_loop_the_snapshot_is_written_at_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = HubRuntime(
                HubConfig(root / "hub.json", {}, ()), MagicMock(), Settings(policy=PolicySettings(mode="off")),
                plan_path=root / "plans.json",
            )
            written: list[int] = []
            with patch.object(hub_plan, "write_snapshot", lambda path, entries: written.append(len(entries))):
                runtime._schedule_plan_save()
            self.assertEqual(written, [0])


if __name__ == "__main__":
    unittest.main()
