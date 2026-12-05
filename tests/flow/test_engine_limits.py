"""Engine edge cases found by the independent review of Phase D: the run cap with parallel starts, a start that is cancelled
or whose run is cancelled while planning, a failing follow-up, the closing report that runs out of time, and a choice that
keeps what the run was given."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from batonworks.core.config import PIPELINES_ROOT
from batonworks.flow.engine import AgentCall, AgentResult, FlowEngine, PlanRequest, TooManyRuns
from batonworks.flow.pipelines import load_pipelines
from batonworks.flow.planner_contract import Workflow
from batonworks.flow.store import JobStore
from tests.helpers.runs import Clock, FakeProtector, FakeTeam, analyze_pipeline, workflow

WAIT = 5
AGENTS = ("ticket", "source", "analyst")


class EngineCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = JobStore(Path(folder.name) / "jobs.sqlite3", protector=FakeProtector(), clock=Clock())
        self.addCleanup(self.store.close)
        self.team = FakeTeam()
        self.gate = asyncio.Event()
        self.gate.set()
        self.plan_requests: list[PlanRequest] = []

    async def plan(self, request: PlanRequest) -> Workflow:
        self.plan_requests.append(request)
        await self.gate.wait()
        return workflow(pipeline=request.pipeline or "analyze-ticket", inputs=dict(request.inputs) or {"issue_key": "AB-123"})

    def engine(self, pipelines=None, agents=AGENTS, **options) -> FlowEngine:
        engine = FlowEngine(self.store, pipelines or {"analyze-ticket": analyze_pipeline()}, self.team.agents(*agents), self.plan, **options)
        self.addAsyncCleanup(engine.close)
        return engine

    def states(self) -> list[str]:
        return [run["state"] for run in self.store.list_runs()]


class RunCapTest(EngineCase):
    async def test_parallel_starts_cannot_pass_the_cap_while_they_plan(self) -> None:
        engine = self.engine(max_active=1)
        self.gate.clear()
        starts = [asyncio.create_task(engine.start(f"request {n}")) for n in range(4)]
        await asyncio.sleep(0.05)  # all four are at the Planner or refused
        self.assertEqual(engine.active_runs, 1)
        self.gate.set()
        results = await asyncio.wait_for(asyncio.gather(*starts, return_exceptions=True), WAIT)
        refused = [item for item in results if isinstance(item, TooManyRuns)]
        started = [item for item in results if isinstance(item, dict)]
        self.assertEqual((len(started), len(refused)), (1, 3))
        self.assertIn("the limit is 1", str(refused[0]))
        await asyncio.wait_for(engine.wait(started[0]["run_id"]), WAIT)
        self.assertEqual(engine.active_runs, 0)
        self.assertEqual(len(self.store.list_runs()), 1)  # a refused start leaves no run behind

    async def test_a_run_waiting_for_a_person_does_not_count_as_working(self) -> None:
        engine = self.engine(max_active=1)
        first = await engine.start("a")  # no project in the workflow: it asks
        self.assertEqual(first["state"], "running")
        await asyncio.wait_for(engine.wait(first["run_id"]), WAIT)
        self.assertEqual(engine.active_runs, 0)
        self.assertEqual((await engine.start("b"))["state"], "running")


class CancelWhilePlanningTest(EngineCase):
    async def test_a_start_that_is_cancelled_leaves_a_cancelled_run_not_a_stuck_one(self) -> None:
        engine = self.engine()
        self.gate.clear()
        task = asyncio.create_task(engine.start("slow"))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(self.states(), ["cancelled"])
        self.assertEqual(engine.active_runs, 0)

    async def test_cancelling_the_run_while_it_plans_ends_the_start_quietly(self) -> None:
        engine = self.engine()
        self.gate.clear()
        task = asyncio.create_task(engine.start("slow"))
        await asyncio.sleep(0.05)
        (run,) = self.store.list_runs()
        await engine.cancel(run["run_id"])
        self.gate.set()
        status = await asyncio.wait_for(task, WAIT)
        self.assertEqual(status["state"], "cancelled")
        self.assertEqual(self.team.calls, [])  # nothing ran


class FailedFollowUpTest(EngineCase):
    async def test_a_follow_up_that_fails_keeps_round_one_and_the_run_still_reports(self) -> None:
        async def follow_up(request):
            return [("source", "more?")]

        async def source(call: AgentCall) -> AgentResult:
            if "follow_up" in call.inputs:
                return AgentResult(failed="boom")
            return AgentResult({"summary": "first answer", "limitation": None}, calls=0)

        self.team.script["source"] = source
        engine = self.engine({"analyze-ticket": analyze_pipeline(follow_ups=1)}, follow_up=follow_up)
        started = await engine.start("read it")
        await asyncio.wait_for(engine.wait(started["run_id"]), WAIT)
        status = await engine.status(started["run_id"])
        self.assertEqual((status["state"], status["failed"], status["partial"]), ("awaiting_choice", False, False))
        self.assertEqual(self.team.count("analyst"), 1)
        (finding,) = [item for item in self.team.of("analyst").inputs["evidence"] if item["agent"] == "source"]
        self.assertEqual(finding["summary"], "first answer")
        self.assertIn("follow-up question to this agent failed", finding["limitation"])

    async def test_a_first_round_failure_still_fails_the_run(self) -> None:
        async def broken(call: AgentCall) -> AgentResult:
            return AgentResult(failed="boom")

        self.team.script["source"] = broken
        engine = self.engine()
        started = await engine.start("read it")
        await asyncio.wait_for(engine.wait(started["run_id"]), WAIT)
        self.assertTrue((await engine.status(started["run_id"]))["failed"])
        self.assertEqual(self.team.count("analyst"), 0)


class ClosingReportTest(EngineCase):
    async def test_a_closing_report_that_runs_out_of_time_leaves_no_step_running(self) -> None:
        async def spent(call: AgentCall) -> AgentResult:
            return AgentResult({"summary": "partial", "limitation": None}, budget_hit="calls")

        async def slow(call: AgentCall) -> AgentResult:
            await asyncio.sleep(30)
            return AgentResult("never")

        self.team.script["ticket"], self.team.script["source"], self.team.script["analyst"] = spent, spent, slow
        engine = self.engine(closing_seconds=0.2)
        started = await engine.start("read it")
        await asyncio.wait_for(engine.wait(started["run_id"]), WAIT)
        status = await engine.status(started["run_id"])
        self.assertEqual((status["state"], status["partial"]), ("awaiting_choice", True))
        self.assertEqual(status["step_states"]["analyze"], "skipped")
        self.assertNotIn("running", status["step_states"].values())


class ChoiceKeepsInputsTest(EngineCase):
    async def test_investigate_more_starts_the_next_run_with_what_the_first_was_given(self) -> None:
        pipelines = {"analyze-ticket": analyze_pipeline(), "investigate": load_pipelines(PIPELINES_ROOT)["investigate"]}
        engine = self.engine(pipelines, agents=("ticket", "source", "runtime", "analyst"))
        started = await engine.start("read AB-123", inputs={"issue_key": "AB-123", "rcid": "r-1"})
        await asyncio.wait_for(engine.wait(started["run_id"]), WAIT)
        again = await engine.answer(started["run_id"], choice="investigate-more")
        self.assertNotEqual(again["run_id"], started["run_id"])
        second = self.plan_requests[1]
        self.assertEqual((second.pipeline, second.inputs), ("investigate", {"issue_key": "AB-123", "rcid": "r-1"}))
        await asyncio.wait_for(engine.wait(again["run_id"]), WAIT)


if __name__ == "__main__":
    unittest.main()
