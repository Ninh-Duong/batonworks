"""The flow engine's state machine, with scripted agents (spec 011 T063, data-model.md)."""
from __future__ import annotations

import asyncio
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from batonworks.core.projects import ProjectConfig
from batonworks.flow.budget import BudgetExceeded
from batonworks.flow.engine import AgentCall, AgentResult, Evidence, FlowEngine, PlanFailed, PlanRequest
from batonworks.flow.pipelines import load_pipelines
from batonworks.flow.planner_contract import OptionalChoice, Question, Workflow
from batonworks.flow.store import JobStore
from tests.helpers.runs import Clock, FakeProtector, FakeTeam, analyze_pipeline, workflow

PROJECTS = {"orders": ProjectConfig("orders", ("dev", "stg", "prod"), "dev"), "billing": ProjectConfig("billing", ("dev",), "dev"),
            "ledger": ProjectConfig("ledger", ("dev", "prod"))}  # no default environment
ALL_AGENTS = ("ticket", "source", "data", "runtime", "pr", "analyst")
WAIT = 5  # seconds: every wait in a test is bounded


class EngineTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = JobStore(Path(folder.name) / "jobs.sqlite3", protector=FakeProtector(), clock=Clock())
        self.addCleanup(self.store.close)
        self.team = FakeTeam()
        self.workflow = workflow()
        self.plan_requests: list[PlanRequest] = []
        self.audit = MagicMock()
        self.pipelines = {"analyze-ticket": analyze_pipeline()}
        self.engine = self.make_engine()
        self.addAsyncCleanup(self.engine.close)

    async def plan(self, request: PlanRequest) -> Workflow:
        self.plan_requests.append(request)
        return self.workflow

    def make_engine(self, *, agents: tuple[str, ...] = ALL_AGENTS, **options) -> FlowEngine:
        return FlowEngine(self.store, self.pipelines, self.team.agents(*agents), self.plan, projects=PROJECTS,
                          audit=self.audit, **options)

    async def run_to_end(self, request: str = "read ticket AB-123 and analyze it") -> dict:
        started = await self.engine.start(request)
        await asyncio.wait_for(self.engine.wait(started["run_id"]), WAIT)
        return await self.engine.status(started["run_id"])

    def states(self, run_id: str) -> dict[str, str]:
        return {step["step_id"]: step["state"] for step in self.store.list_steps(run_id)}


class OrderTest(EngineTestCase):
    async def test_readers_run_together_and_the_analyst_runs_after_both(self) -> None:
        started = {"ticket": asyncio.Event(), "source": asyncio.Event()}

        async def reader(name: str, other: str, call: AgentCall) -> AgentResult:
            started[name].set()
            await asyncio.wait_for(started[other].wait(), WAIT)  # a deadlock here means the two did not overlap
            return await self.team._reader(name, call)

        self.team.script["ticket"] = lambda call: reader("ticket", "source", call)
        self.team.script["source"] = lambda call: reader("source", "ticket", call)
        status = await self.run_to_end()
        self.assertEqual(status["state"], "awaiting_choice")
        self.assertEqual([call.step.agent for call in self.team.calls][-1], "analyst")
        self.assertEqual(self.team.count("analyst"), 1)

    async def test_the_start_returns_after_planning_with_the_workflow_and_the_run_still_working(self) -> None:
        gate = asyncio.Event()

        async def slow(call: AgentCall) -> AgentResult:
            await asyncio.wait_for(gate.wait(), WAIT)
            return await self.team._reader("ticket", call)

        self.team.script["ticket"] = slow
        started = await self.engine.start("read AB-123")
        self.assertEqual(started["state"], "running")
        self.assertEqual(started["workflow"]["pipeline"], "analyze-ticket")
        self.assertEqual(self.plan_requests[0].request, "read AB-123")  # the text as typed
        gate.set()
        await asyncio.wait_for(self.engine.wait(started["run_id"]), WAIT)

    async def test_no_approval_is_asked_for_a_read_only_run(self) -> None:
        status = await self.run_to_end()
        self.assertEqual(status["state"], "awaiting_choice")
        self.assertNotIn("gate", status)
        self.assertEqual(self.store.list_pending_gates(), [])


class IsolationTest(EngineTestCase):
    async def test_a_reader_gets_no_other_agents_output_and_the_analyst_gets_all_of_it(self) -> None:
        await self.run_to_end()
        for name in ("ticket", "source"):
            self.assertEqual(dict(self.team.of(name).inputs), {})
        findings = self.team.of("analyst").inputs["evidence"]
        self.assertEqual(sorted(item["agent"] for item in findings), ["source", "ticket"])
        self.assertEqual(findings[0]["evidence"][0]["source_id"], f"{findings[0]['agent']}-1")

    async def test_the_agent_gets_the_workflow_and_the_budget_of_its_pipeline(self) -> None:
        await self.run_to_end("find AB-123")
        call = self.team.of("source")
        self.assertEqual((call.workflow.project, call.workflow.inputs["issue_key"], call.request), ("orders", "AB-123", "find AB-123"))
        self.assertEqual((call.budget.limits.max_calls, call.budget.limits.max_seconds), (5, 30))


class RecordTest(EngineTestCase):
    async def test_steps_evidence_and_the_report_are_saved(self) -> None:
        status = await self.run_to_end()
        run_id = status["run_id"]
        self.assertEqual(self.states(run_id), {"plan": "ok", "ticket": "ok", "source": "ok", "analyze": "ok"})
        evidence = self.store.list_evidence(run_id)
        self.assertEqual(sorted(e["source_id"] for e in evidence), ["source-1", "ticket-1"])
        report = self.store.get_run(run_id)["report"]
        self.assertTrue(report.startswith("# Report"))
        self.assertEqual(self.store.get_evidence_page(run_id, "ticket-1", offset=0, limit=100)["content"], "ticket evidence text")

    async def test_each_step_records_the_digest_of_its_exact_input(self) -> None:
        status = await self.run_to_end()
        steps = {step["step_id"]: step for step in self.store.list_steps(status["run_id"])}
        for name in ("ticket", "source", "analyze"):
            self.assertRegex(steps[name]["input_digest"], r"^[0-9a-f]{64}$")
        self.assertEqual(steps["ticket"]["input_digest"], hashlib.sha256(steps["ticket"]["input"].encode()).hexdigest())
        self.assertNotEqual(steps["ticket"]["input_digest"], steps["source"]["input_digest"])  # the agent is part of the input

    async def test_the_project_and_the_pipeline_are_saved_on_the_run(self) -> None:
        run = self.store.get_run((await self.run_to_end())["run_id"])
        self.assertEqual((run["pipeline"], run["project"], run["workflow"]["pipeline"]), ("analyze-ticket", "orders", "analyze-ticket"))

    async def test_a_state_change_is_audited_with_the_run_id(self) -> None:
        status = await self.run_to_end()
        changes = [c.kwargs for c in self.audit.write.call_args_list if c.args[0] == "flow.run.state"]
        self.assertEqual([c["to_state"] for c in changes], ["planning", "running", "awaiting_choice"])
        self.assertTrue(all(c["run_id"] == status["run_id"] for c in changes))
        self.assertNotIn("request", changes[0])  # never the content


class OptionalAgentsTest(EngineTestCase):
    async def test_an_optional_agent_the_planner_adds_joins_the_read_wave_and_its_evidence_reaches_the_analyst(self) -> None:
        self.workflow = workflow(env="dev", optional_agents=(OptionalChoice("data", "The ticket names a stored procedure."),))
        status = await self.run_to_end()
        self.assertEqual(self.team.count("data"), 1)
        self.assertEqual(self.states(status["run_id"])["data"], "ok")
        self.assertIn("data", {item["agent"] for item in self.team.of("analyst").inputs["evidence"]})

    async def test_an_optional_agent_with_no_model_is_skipped_not_failed(self) -> None:
        self.workflow = workflow(env="dev", optional_agents=(OptionalChoice("data", "stored procedure"),))
        self.engine = self.make_engine(agents=("ticket", "source", "analyst"))
        status = await self.run_to_end()
        self.assertEqual((status["state"], status["failed"]), ("awaiting_choice", False))
        self.assertEqual(self.states(status["run_id"])["data"], "skipped")

    async def test_the_analyst_is_told_which_optional_readers_were_not_available(self) -> None:
        self.engine = self.make_engine(agents=("ticket", "source", "analyst", "pr"))
        await self.run_to_end()
        findings = {item["agent"]: item for item in self.team.of("analyst").inputs["evidence"]}
        self.assertEqual(sorted(findings), ["data", "runtime", "source", "ticket"])  # the pr reader can run, so it is not reported
        for agent in ("data", "runtime"):
            self.assertEqual((findings[agent]["limitation"], findings[agent]["evidence"]), (f"{agent} was not available; its area is not covered", []))
        for agent in ("source", "ticket"):
            self.assertIsNone(findings[agent]["limitation"])  # a reader that ran is not reported as missing

    async def test_the_analyst_is_told_of_no_missing_reader_when_all_of_them_can_run(self) -> None:
        await self.run_to_end()
        self.assertEqual(sorted(item["agent"] for item in self.team.of("analyst").inputs["evidence"]), ["source", "ticket"])

    async def test_a_required_agent_with_no_model_ends_the_run_before_any_step_and_says_so(self) -> None:
        self.engine = self.make_engine(agents=("ticket", "analyst"))
        started = await self.engine.start("read AB-123")
        self.assertEqual(started["state"], "awaiting_choice")
        self.assertIn("source", started["question"]["text"])
        self.assertIn("agents.json", started["question"]["text"])
        self.assertEqual(self.team.calls, [])


class InputTest(EngineTestCase):
    async def test_a_missing_project_is_asked_for_once_and_the_run_resumes_after_the_answer(self) -> None:
        self.workflow = workflow(project=None, questions=(Question("project", "Which project is AB-123 in?"),))
        started = await self.engine.start("read AB-123")
        self.assertEqual(started["state"], "awaiting_input")
        self.assertEqual(started["question"]["text"], "Which project is AB-123 in?")
        self.assertEqual(started["question"]["fields"], ["project"])
        self.assertEqual(self.team.calls, [])
        answered = await self.engine.answer(started["run_id"], input={"project": "orders"})
        self.assertEqual(answered["state"], "running")
        await asyncio.wait_for(self.engine.wait(started["run_id"]), WAIT)
        status = await self.engine.status(started["run_id"])
        self.assertEqual(status["state"], "awaiting_choice")
        self.assertEqual(self.team.of("source").workflow.project, "orders")

    async def test_an_input_the_pipeline_needs_is_asked_even_if_the_planner_forgot_it(self) -> None:
        self.workflow = workflow(inputs={})
        started = await self.engine.start("read the ticket")
        self.assertEqual((started["state"], started["question"]["fields"]), ("awaiting_input", ["issue_key"]))

    async def test_an_agent_that_needs_a_window_asks_for_it_and_never_infers_one(self) -> None:
        self.workflow = workflow(env="dev", optional_agents=(OptionalChoice("runtime", "The ticket names a 500 error."),))
        started = await self.engine.start("read AB-123")
        self.assertEqual((started["state"], started["question"]["fields"]), ("awaiting_input", ["window_start", "window_end"]))
        await self.engine.answer(started["run_id"], input={"window_start": "2026-12-04T00:00:00+00:00", "window_end": "2026-12-04T01:00:00+00:00"})
        await asyncio.wait_for(self.engine.wait(started["run_id"]), WAIT)
        call = self.team.of("runtime")
        self.assertEqual((call.workflow.inputs["window_start"], call.workflow.inputs["window_end"]),
                         ("2026-12-04T00:00:00+00:00", "2026-12-04T01:00:00+00:00"))

    async def test_a_partial_answer_asks_again_for_the_rest(self) -> None:
        self.workflow = workflow(env="dev", optional_agents=(OptionalChoice("runtime", "error"),))
        started = await self.engine.start("read AB-123")
        again = await self.engine.answer(started["run_id"], input={"window_start": "2026-12-04T00:00:00+00:00"})
        self.assertEqual((again["state"], again["question"]["fields"]), ("awaiting_input", ["window_end"]))

    async def test_an_answer_that_is_not_valid_is_refused_and_the_run_keeps_waiting(self) -> None:
        self.workflow = workflow(project=None)
        started = await self.engine.start("read AB-123")
        for bad in ({"project": "ghost"}, {"env": "moon"}, {"colour": "red"}, {}, {"project": 5}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                await self.engine.answer(started["run_id"], input=bad)
        self.assertEqual((await self.engine.status(started["run_id"]))["state"], "awaiting_input")

    async def test_an_environment_must_be_one_the_project_allows(self) -> None:
        self.workflow = workflow(project="billing", env=None, optional_agents=(OptionalChoice("data", "stored procedure"),))
        started = await self.engine.start("read AB-123")
        self.assertEqual(started["question"]["fields"], ["env"])
        with self.assertRaisesRegex(ValueError, "Environment must be one of: dev"):
            await self.engine.answer(started["run_id"], input={"env": "prod"})

    async def test_a_project_with_no_default_environment_is_asked_for_one_before_any_reader_runs(self) -> None:
        self.workflow = workflow(project="ledger", env=None)
        started = await self.engine.start("read AB-123")
        self.assertEqual((started["state"], started["question"]["fields"]), ("awaiting_input", ["env"]))
        self.assertIn("ledger allows: dev, prod", started["question"]["text"])
        self.assertEqual(self.team.calls, [])
        answered = await self.engine.answer(started["run_id"], input={"env": "prod"})
        self.assertEqual(answered["state"], "running")
        await asyncio.wait_for(self.engine.wait(started["run_id"]), WAIT)
        self.assertEqual(self.team.of("source").workflow.env, "prod")

    async def test_an_environment_the_request_named_or_a_default_one_means_no_question(self) -> None:
        for planned in (workflow(project="ledger", env="dev"), workflow(project="orders", env=None)):
            with self.subTest(project=planned.project):
                self.workflow = planned
                self.assertEqual((await self.run_to_end())["state"], "awaiting_choice")

    async def test_a_window_must_be_a_real_window(self) -> None:
        self.workflow = workflow(env="dev", optional_agents=(OptionalChoice("runtime", "error"),))
        started = await self.engine.start("read AB-123")
        with self.assertRaises(ValueError):
            await self.engine.answer(started["run_id"], input={"window_start": "2026-12-04T02:00:00+00:00", "window_end": "2026-12-04T01:00:00+00:00"})

    async def test_an_answer_to_a_run_that_is_not_waiting_for_input_is_refused(self) -> None:
        status = await self.run_to_end()
        with self.assertRaisesRegex(ValueError, "not waiting for input"):
            await self.engine.answer(status["run_id"], input={"project": "orders"})


class FailureTest(EngineTestCase):
    async def test_a_failing_agent_is_retried_once_and_then_the_run_ends_failed_and_asks(self) -> None:
        async def failing(call: AgentCall) -> AgentResult:
            return AgentResult(failed="The model did not answer.")

        self.team.script["source"] = failing
        status = await self.run_to_end()
        self.assertEqual(self.team.count("source"), 2)
        self.assertEqual((status["state"], status["failed"], status["partial"]), ("awaiting_choice", True, False))
        self.assertEqual(self.states(status["run_id"])["source"], "failed")
        self.assertEqual(self.team.count("analyst"), 0)
        self.assertEqual(status["question"]["choices"], [{"id": "investigate-more", "label": "Investigate more"}, {"id": "stop", "label": "Stop"}])

    async def test_a_failure_that_the_retry_cures_goes_on_as_if_nothing_happened(self) -> None:
        attempts: list[int] = []

        async def flaky(call: AgentCall) -> AgentResult:
            attempts.append(1)
            if len(attempts) == 1:
                return AgentResult(failed="try again")
            return await self.team._reader("source", call)

        self.team.script["source"] = flaky
        status = await self.run_to_end()
        self.assertEqual((len(attempts), status["failed"], status["state"]), (2, False, "awaiting_choice"))
        self.assertEqual(self.team.count("analyst"), 1)

    async def test_an_agent_that_raises_is_a_failure_and_its_message_is_not_kept(self) -> None:
        async def crashing(call: AgentCall) -> AgentResult:
            raise RuntimeError("secret token 12345 leaked in the message")

        self.team.script["ticket"] = crashing
        status = await self.run_to_end()
        self.assertTrue(status["failed"])
        step = next(s for s in self.store.list_steps(status["run_id"]) if s["step_id"] == "ticket")
        self.assertEqual(step["output"], {"error": "RuntimeError"})
        self.assertNotIn("12345", str(step["output"]))

    async def test_a_planner_that_fails_ends_with_its_explanation_and_the_question(self) -> None:
        async def refusing(request: PlanRequest) -> Workflow:
            raise PlanFailed("I could not turn that into a workflow. I can run: analyze-ticket.")

        self.engine = FlowEngine(self.store, self.pipelines, self.team.agents(*ALL_AGENTS), refusing, projects=PROJECTS)
        started = await self.engine.start("do something odd")
        self.assertEqual(started["state"], "awaiting_choice")
        self.assertIn("analyze-ticket", started["question"]["text"])
        self.assertEqual([c["id"] for c in started["question"]["choices"]], ["stop"])
        self.assertEqual(self.team.calls, [])

    async def test_a_planner_that_does_not_answer_in_time_ends_with_planner_timeout_and_the_question(self) -> None:
        async def silent(request: PlanRequest) -> Workflow:
            await asyncio.sleep(30)

        engine = FlowEngine(self.store, self.pipelines, self.team.agents(*ALL_AGENTS), silent, projects=PROJECTS, planner_timeout=0.1)
        self.addAsyncCleanup(engine.close)
        started = await asyncio.wait_for(engine.start("read ticket AB-123"), 5)
        self.assertEqual(started["state"], "awaiting_choice")
        self.assertIn("planner_timeout", started["question"]["text"])
        self.assertEqual([c["id"] for c in started["question"]["choices"]], ["stop"])
        self.assertEqual(self.team.calls, [])

    async def test_no_pipeline_fits_is_an_explanation_and_the_question(self) -> None:
        self.workflow = Workflow(pipeline=None, explanation="No pipeline reads a spreadsheet. I can run: analyze-ticket.")
        started = await self.engine.start("analyze my spreadsheet")
        self.assertEqual(started["state"], "awaiting_choice")
        self.assertIn("spreadsheet", started["question"]["text"])

    async def test_a_pipeline_that_is_not_installed_is_an_explanation_and_the_question(self) -> None:
        self.workflow = workflow(pipeline="review-pr")
        started = await self.engine.start("review this PR")
        self.assertEqual(started["state"], "awaiting_choice")
        self.assertIn("review-pr", started["question"]["text"])


class BudgetTest(EngineTestCase):
    async def test_a_budget_hit_ends_partial_and_the_analyst_still_writes_from_what_exists(self) -> None:
        async def greedy(call: AgentCall) -> AgentResult:
            await call.add_evidence(Evidence("source-1", "source", "source__read", "half of it"))
            try:
                for _ in range(10):
                    call.budget.take_call()
            except BudgetExceeded as exceeded:
                return AgentResult(output={"summary": "partial [source-1]", "limitation": "budget", "evidence_ids": ["source-1"]},
                                   budget_hit=exceeded.kind)
            return AgentResult()

        self.team.script["source"] = greedy
        status = await self.run_to_end()
        self.assertEqual((status["state"], status["partial"], status["failed"]), ("awaiting_choice", True, False))
        self.assertEqual(self.team.count("analyst"), 1)
        self.assertIsNotNone(self.store.get_run(status["run_id"])["report"])
        self.assertEqual([c["id"] for c in status["question"]["choices"]], ["investigate-more", "stop"])
        self.assertIn("calls", status["question"]["text"])

    async def test_a_time_overrun_stops_the_readers_and_ends_partial_with_the_evidence_so_far(self) -> None:
        self.pipelines["analyze-ticket"] = analyze_pipeline(budget={"max_seconds": 0.3, "max_calls": 5, "max_rounds_per_agent": 3, "review_rounds": 0})
        cancelled: list[bool] = []

        async def hangs(call: AgentCall) -> AgentResult:
            await call.add_evidence(Evidence("source-1", "source", "source__read", "found before the hang"))
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.append(True)
                raise
            return AgentResult()

        self.team.script["source"] = hangs
        status = await self.run_to_end()
        self.assertEqual((status["state"], status["partial"]), ("awaiting_choice", True))
        self.assertEqual(cancelled, [True])
        self.assertEqual(self.states(status["run_id"])["source"], "skipped")
        self.assertEqual(self.team.count("analyst"), 1)
        self.assertIn("time", status["question"]["text"])
        findings = self.team.of("analyst").inputs["evidence"]
        self.assertIn("source-1", [e["source_id"] for item in findings for e in item["evidence"]])

    async def test_a_budget_hit_with_no_evidence_writes_no_report(self) -> None:
        async def empty(call: AgentCall) -> AgentResult:
            return AgentResult(output={"summary": "", "limitation": "budget", "evidence_ids": []}, budget_hit="calls")

        self.team.script["ticket"] = empty
        self.team.script["source"] = empty
        status = await self.run_to_end()
        self.assertEqual((status["partial"], self.team.count("analyst")), (True, 0))
        self.assertIsNone(self.store.get_run(status["run_id"])["report"])


class EndTest(EngineTestCase):
    async def test_every_end_goes_through_the_question(self) -> None:
        ok = await self.run_to_end()
        self.assertEqual(ok["state"], "awaiting_choice")
        self.assertEqual([c["id"] for c in ok["question"]["choices"]], ["implement", "investigate-more", "write-tests", "stop"])
        self.assertIn("What would you like to do next", ok["question"]["text"])
        self.assertEqual((ok["partial"], ok["failed"]), (False, False))

    async def test_stop_closes_the_run_and_a_closed_run_takes_no_answer(self) -> None:
        status = await self.run_to_end()
        done = await self.engine.answer(status["run_id"], choice="stop")
        self.assertEqual(done["state"], "done")
        with self.assertRaisesRegex(ValueError, "not waiting for a choice"):
            await self.engine.answer(status["run_id"], choice="stop")

    async def test_a_choice_that_was_not_offered_is_refused(self) -> None:
        status = await self.run_to_end()
        for choice in ("approve", "", "IMPLEMENT"):
            with self.subTest(choice=choice), self.assertRaisesRegex(ValueError, "not one of the offered choices"):
                await self.engine.answer(status["run_id"], choice=choice)
        self.assertEqual((await self.engine.status(status["run_id"]))["state"], "awaiting_choice")

    async def test_an_answer_needs_a_choice_or_an_input_and_not_both(self) -> None:
        status = await self.run_to_end()
        with self.assertRaisesRegex(ValueError, "either a choice or an input"):
            await self.engine.answer(status["run_id"])
        with self.assertRaisesRegex(ValueError, "either a choice or an input"):
            await self.engine.answer(status["run_id"], choice="stop", input={"project": "orders"})

    async def test_a_choice_whose_pipeline_is_not_installed_keeps_the_question_and_says_so(self) -> None:
        status = await self.run_to_end()
        answered = await self.engine.answer(status["run_id"], choice="implement")
        self.assertEqual(answered["state"], "awaiting_choice")
        self.assertIn("ticket-to-pr", answered["note"])
        self.assertEqual(answered["run_id"], status["run_id"])

    async def test_a_choice_that_starts_a_pipeline_returns_a_new_run_and_closes_the_old_one(self) -> None:
        investigate = analyze_pipeline(id="investigate", requires=[])
        self.pipelines["investigate"] = investigate
        status = await self.run_to_end()
        self.workflow = workflow(pipeline="investigate")
        answered = await self.engine.answer(status["run_id"], choice="investigate-more")
        self.assertNotEqual(answered["run_id"], status["run_id"])
        self.assertEqual(answered["state"], "running")
        await asyncio.wait_for(self.engine.wait(answered["run_id"]), WAIT)
        self.assertEqual((await self.engine.status(status["run_id"]))["state"], "done")
        self.assertEqual(self.plan_requests[-1].pipeline, "investigate")
        self.assertEqual((self.plan_requests[-1].project, self.plan_requests[-1].env), ("orders", None))


class CancelTest(EngineTestCase):
    async def test_cancel_stops_a_running_run_and_its_agents(self) -> None:
        stopped: list[bool] = []

        async def forever(call: AgentCall) -> AgentResult:
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                stopped.append(True)
                raise
            return AgentResult()

        self.team.script["source"] = forever
        started = await self.engine.start("read AB-123")
        await asyncio.wait_for(self.team.started.setdefault("source", asyncio.Event()).wait(), WAIT)
        cancelled = await self.engine.cancel(started["run_id"])
        self.assertEqual(cancelled["state"], "cancelled")
        await asyncio.wait_for(self.engine.wait(started["run_id"]), WAIT)
        self.assertEqual(stopped, [True])
        self.assertEqual(self.team.count("analyst"), 0)
        self.assertEqual((await self.engine.status(started["run_id"]))["state"], "cancelled")

    async def test_cancel_works_while_waiting_and_a_finished_run_cannot_be_cancelled(self) -> None:
        self.workflow = workflow(project=None)
        waiting = await self.engine.start("read AB-123")
        self.assertEqual((await self.engine.cancel(waiting["run_id"]))["state"], "cancelled")
        self.workflow = workflow()
        done = await self.run_to_end()
        await self.engine.answer(done["run_id"], choice="stop")
        with self.assertRaisesRegex(ValueError, "already finished"):
            await self.engine.cancel(done["run_id"])

    async def test_close_cancels_the_runs_still_working(self) -> None:
        async def forever(call: AgentCall) -> AgentResult:
            await asyncio.sleep(60)
            return AgentResult()

        self.team.script["source"] = forever
        started = await self.engine.start("read AB-123")
        await asyncio.wait_for(self.team.started.setdefault("source", asyncio.Event()).wait(), WAIT)
        await asyncio.wait_for(self.engine.close(), WAIT)
        self.assertEqual(self.engine.active_runs, 0)
        self.assertNotEqual((await self.engine.status(started["run_id"]))["state"], "done")


class RecoverTest(EngineTestCase):
    async def test_runs_a_restart_left_working_end_failed_with_the_question(self) -> None:
        planning = self.store.create_run("", "left in planning")
        running = self.store.create_run("analyze-ticket", "left running")
        self.store.set_run_state(running, "running")
        waiting = self.store.create_run("analyze-ticket", "waiting for input")
        self.store.set_run_state(waiting, "awaiting_input")
        self.assertEqual(await self.engine.recover(), 2)
        for run_id in (planning, running):
            status = await self.engine.status(run_id)
            self.assertEqual((status["state"], status["failed"]), ("awaiting_choice", True))
            self.assertIn("restarted", status["question"]["text"])
        self.assertEqual((await self.engine.status(waiting))["state"], "awaiting_input")


class StatusTest(EngineTestCase):
    async def test_the_status_lists_every_step_with_its_state(self) -> None:
        status = await self.run_to_end()
        self.assertEqual(status["step_states"], {"plan": "ok", "ticket": "ok", "source": "ok", "analyze": "ok"})
        self.assertEqual(status["pipeline"], "analyze-ticket")

    async def test_the_workflow_shows_the_agents_in_order_the_budget_the_gates_and_the_optional_agents_that_cannot_run(self) -> None:
        self.workflow = workflow(env="dev", optional_agents=(OptionalChoice("pr", "The ticket links a pull request."),))
        self.engine = self.make_engine(agents=("ticket", "source", "pr", "analyst"))
        started = await self.engine.start("read AB-123")
        await asyncio.wait_for(self.engine.wait(started["run_id"]), WAIT)
        shown = (await self.engine.status(started["run_id"]))["workflow"]
        self.assertEqual(shown["agents"], ["ticket", "source", "pr", "analyst"])  # the Planner's own step is not listed
        self.assertEqual(shown["budget"], {"seconds": 30, "calls": 5, "rounds": 3})
        self.assertEqual(shown["gates"], [])
        self.assertEqual(shown["unavailable"], [{"agent": "data", "reason": "no model is configured for it"},
                                                {"agent": "runtime", "reason": "no model is configured for it"}])
        self.assertEqual((shown["pipeline"], shown["project"], shown["optional_agents"][0]["agent"]), ("analyze-ticket", "orders", "pr"))
        self.assertEqual(started["workflow"], shown)  # `start` shows the same workflow, before the other agents have run

    async def test_a_pipeline_that_writes_shows_its_gates(self) -> None:
        self.pipelines["ticket-to-pr"] = load_pipelines()["ticket-to-pr"]
        engine = self.make_engine()
        run_id = self.store.create_run("ticket-to-pr", "implement AB-123")
        self.store.save_run_workflow(run_id, workflow(pipeline="ticket-to-pr").to_json())
        shown = (await engine.status(run_id))["workflow"]
        self.assertEqual(shown["gates"], ["plan", "diff"])
        self.assertIn("writer", shown["agents"])

    async def test_an_unknown_run_is_a_key_error(self) -> None:
        with self.assertRaises(KeyError):
            await self.engine.status("run_nope")

    async def test_a_pending_gate_is_shown_with_how_to_approve_it(self) -> None:
        status = await self.run_to_end()
        run_id = self.store.create_run("ticket-to-pr", "implement AB-1")  # a run that waits at a gate
        self.store.set_run_state(run_id, "running")
        self.store.set_run_state(run_id, "awaiting_gate")
        digest = self.store.create_gate(run_id, "plan", "the plan")
        gate = (await self.engine.status(run_id))["gate"]
        self.assertEqual((gate["gate"], gate["digest"]), ("plan", digest))
        self.assertIn(f"baton approve {run_id} plan", gate["how_to_approve"])
        self.assertIn("batonworks Status", gate["how_to_approve"])
        self.store.create_gate(status["run_id"], "diff", "an old gate row of a run that is not waiting")
        self.assertNotIn("gate", await self.engine.status(status["run_id"]))  # only a run that waits at a gate shows one


if __name__ == "__main__":
    unittest.main()
