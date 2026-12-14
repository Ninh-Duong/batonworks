"""The heartbeat keeps a long call alive for a client that sent a progress token, without a flood and without going backwards."""
from __future__ import annotations

import asyncio
import unittest

from batonworks.core.progress import Heartbeat


class Recorder:
    """A progress sender that records what it was given; `fail` makes it raise, as a client that left would."""

    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[float, float | None, str | None]] = []
        self.fail = fail

    async def __call__(self, progress: float, total: float | None, message: str | None) -> None:
        if self.fail:
            raise ConnectionError("client left")
        self.sent.append((progress, total, message))


class HeartbeatTest(unittest.IsolatedAsyncioTestCase):
    async def test_it_sends_a_notification_every_interval_with_growing_values(self) -> None:
        send = Recorder()
        async with Heartbeat(send, 0.05, "logs__search"):
            await asyncio.sleep(0.32)
        self.assertGreaterEqual(len(send.sent), 3)
        values = [value for value, _total, _message in send.sent]
        self.assertEqual(values, sorted(set(values)))
        self.assertTrue(all("logs__search" in (message or "") for _v, _t, message in send.sent))

    async def test_without_a_sender_or_with_interval_zero_nothing_runs(self) -> None:
        quiet = Recorder()
        for beat in (Heartbeat(None, 0.05, "x"), Heartbeat(quiet, 0, "x")):
            async with beat:
                await asyncio.sleep(0.12)
            self.assertIsNone(beat._task)
        self.assertEqual(quiet.sent, [])  # interval 0 sends nothing on its own

    async def test_a_childs_own_progress_holds_the_next_heartbeat_back(self) -> None:
        send = Recorder()
        async with Heartbeat(send, 0.15, "x") as beat:
            for step in range(1, 9):  # a child report every 0.03 s for about 0.24 s
                await beat.forward(float(step), 8.0, f"step {step}")
                await asyncio.sleep(0.03)
        self.assertEqual([message for _v, _t, message in send.sent], [f"step {n}" for n in range(1, 9)])

    async def test_a_heartbeat_after_a_childs_progress_goes_above_its_value(self) -> None:
        send = Recorder()
        beat = Heartbeat(send, 0.05, "x")
        await beat.forward(7.0, None, "child")
        await beat.notify("beat")
        await beat.notify("beat")
        self.assertEqual([value for value, _t, _m in send.sent], [7.0, 8.0, 9.0])

    async def test_a_failing_sender_is_swallowed_and_the_task_is_cleaned_up(self) -> None:
        beat = Heartbeat(Recorder(fail=True), 0.03, "x")
        async with beat:
            await asyncio.sleep(0.12)
            await beat.notify("direct")  # does not raise
        self.assertTrue(beat._task.done())

    async def test_the_ticker_stops_when_the_call_ends(self) -> None:
        send = Recorder()
        beat = Heartbeat(send, 0.03, "x")
        async with beat:
            await asyncio.sleep(0.1)
        count = len(send.sent)
        await asyncio.sleep(0.12)
        self.assertEqual(len(send.sent), count)
        self.assertTrue(beat._task.done())


if __name__ == "__main__":
    unittest.main()
