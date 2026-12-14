"""Planner follow-up questions to a reader, within the run budget (spec 011 T080, FR-035)."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from batonworks.flow.budget import BudgetExceeded
from batonworks.flow.engine import AgentCall, AgentResult, Evidence, FlowEngine, FollowUpRequest
from batonworks.flow.store import JobStore
from tests.helpers.runs import Clock, FakeProtector, FakeTeam, analyze_pipeline, workflow

WAIT = 5
AGENTS = ("ticket", "source", "analyst")


class FollowUpTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = JobStore(Path(folder.name) / "jobs.sqlite3", protector=FakeProtector(), clock=Clock())
        self.addCleanup(self.store.close)
        self.team = FakeTeam()
        self.asked: list[FollowUpRequest] = []
        self.answers: list[list[tuple[str, str]] | Exception] = []  # what the Planner answers, round by round

    async def follow_up(self, request: FollowUpRequest) -> list[tuple[str, str]]:
        self.asked.append(request)
        answer = self.answers.pop(0) if self.answers else []
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, float):  # a Planner that takes this many seconds to answer
            await asyncio.sleep(answer)
            return [("source", "never asked")]
        return answer

    async def run_to_end(self, *, follow_ups: int = 2, enabled: bool = True, planner_timeout: float | None = None, **pipeline) -> dict:
        async def plan(request):
            return workflow()

        engine = FlowEngine(self.store, {"analyze-ticket": analyze_pipeline(follow_ups=follow_ups, **pipeline)},
                            self.team.agents(*AGENTS), plan, follow_up=self.follow_up if enabled else None,
                            **({"planner_timeout": planner_timeout} if planner_timeout else {}))
        self.addAsyncCleanup(engine.close)
        started = await engine.start("read ticket AB-123 and analyze it")
        await asyncio.wait_for(engine.wait(started["run_id"]), WAIT)
        self.run_id = started["run_id"]
        return await engine.status(self.run_id)

    def rounds(self, step_id: str) -> list[int]:
        return sorted(step["round"] for step in self.store.list_steps(self.run_id) if step["step_id"] == step_id)


class AskTest(FollowUpTestCase):
    async def test_the_planner_sees_the_findings_and_the_readers_it_may_ask_after_the_first_round(self) -> None:
        await self.run_to_end()
        request = self.asked[0]
        self.assertEqual((request.round, request.rounds_left, sorted(request.readers)), (2, 2, ["source", "ticket"]))
        self.assertEqual(sorted(item["agent"] for item in request.findings), ["source", "ticket"])
        self.assertEqual(request.request, "read ticket AB-123 and analyze it")
        self.assertEqual(request.workflow.pipeline, "analyze-ticket")

    async def test_a_question_runs_that_reader_again_as_round_two_with_the_question_in_its_inputs(self) -> None:
        self.answers = [[("source", "Where is the retry capped?")]]
        status = await self.run_to_end(follow_ups=1)
        self.assertEqual((status["state"], status["failed"], status["partial"]), ("awaiting_choice", False, False))
        self.assertEqual((self.team.count("source"), self.team.count("ticket")), (2, 1))
        second = [call for call in self.team.calls if call.step.agent == "source"][1]
        self.assertEqual(second.inputs["follow_up"], "Where is the retry capped?")
        self.assertNotIn("follow_up", self.team.of("ticket").inputs)
        self.assertEqual((self.rounds("source"), self.rounds("ticket")), ([1, 2], [1]))

    async def test_the_analyst_gets_every_round_of_a_reader_as_one_finding(self) -> None:
        self.answers = [[("source", "More?")]]

        async def source(call: AgentCall) -> AgentResult:
            number = 2 if "follow_up" in call.inputs else 1
            await call.add_evidence(Evidence(f"source-{number}", "source", "source__read", f"text {number}"))
            return AgentResult({"summary": f"answer {number}", "limitation": "cut" if number == 2 else None}, calls=1)

        self.team.script["source"] = source
        await self.run_to_end(follow_ups=1)
        (finding,) = [item for item in self.team.of("analyst").inputs["evidence"] if item["agent"] == "source"]
        self.assertEqual(finding["summary"], "answer 1\n\nanswer 2")
        self.assertEqual(finding["limitation"], "cut")
        self.assertEqual([item["source_id"] for item in finding["evidence"]], ["source-1", "source-2"])

    async def test_the_planner_may_ask_again_until_the_pipeline_allows_no_more(self) -> None:
        question = [("source", "again")]
        self.answers = [question, question, question]
        await self.run_to_end(follow_ups=2)
        self.assertEqual([request.round for request in self.asked], [2, 3])  # never a round beyond follow_ups + 1
        self.assertEqual(self.rounds("source"), [1, 2, 3])

    async def test_an_empty_answer_ends_the_follow_ups(self) -> None:
        self.answers = [[("ticket", "q")], []]
        await self.run_to_end(follow_ups=2)
        self.assertEqual(len(self.asked), 2)
        self.assertEqual(self.rounds("ticket"), [1, 2])

    async def test_only_the_readers_of_the_wave_are_asked_one_question_each(self) -> None:
        self.answers = [[("analyst", "no"), ("data", "no"), ("source", "first"),
                         ("source", "second"), ("ticket", "  ")]]
        await self.run_to_end(follow_ups=1)
        self.assertEqual((self.team.count("source"), self.team.count("ticket"), self.team.count("analyst")), (2, 1, 1))
        asked = [call.inputs["follow_up"] for call in self.team.calls if "follow_up" in call.inputs]
        self.assertEqual(asked, ["first"])


class NoQuestionTest(FollowUpTestCase):
    async def test_a_pipeline_without_follow_ups_never_asks(self) -> None:
        await self.run_to_end(follow_ups=0)
        self.assertEqual(self.asked, [])

    async def test_an_engine_without_a_planner_function_never_asks(self) -> None:
        status = await self.run_to_end(enabled=False)
        self.assertEqual((status["state"], self.team.count("source")), ("awaiting_choice", 1))

    async def test_a_planner_that_fails_costs_the_run_nothing(self) -> None:
        self.answers = [RuntimeError("model down")]
        status = await self.run_to_end(follow_ups=1)
        self.assertEqual((status["state"], status["failed"], status["partial"]), ("awaiting_choice", False, False))
        self.assertEqual((self.team.count("source"), self.team.count("analyst")), (1, 1))

    async def test_a_planner_that_does_not_answer_in_time_costs_the_run_nothing(self) -> None:
        self.answers = [30.0]  # takes 30 s to answer; the deadline is 0.1 s
        status = await self.run_to_end(follow_ups=1, planner_timeout=0.1)
        self.assertEqual((status["state"], status["failed"], status["partial"]), ("awaiting_choice", False, False))
        self.assertEqual((self.team.count("source"), self.team.count("analyst")), (1, 1))

    async def test_no_question_is_asked_after_a_failed_reader(self) -> None:
        async def fails(call: AgentCall) -> AgentResult:
            return AgentResult(failed="boom")

        self.team.script["source"] = fails
        status = await self.run_to_end(follow_ups=1)
        self.assertEqual((status["failed"], self.asked), (True, []))


class BudgetTest(FollowUpTestCase):
    async def test_a_spent_call_budget_stops_the_follow_ups_and_the_run_is_partial(self) -> None:
        async def costly(call: AgentCall) -> AgentResult:
            call.budget.take_call()  # one call: the two readers together use the whole budget of 2
            return AgentResult({"summary": "found", "limitation": None}, calls=1)

        self.team.script["ticket"] = costly
        self.team.script["source"] = costly
        self.answers = [[("source", "more")]]
        status = await self.run_to_end(budget={"max_seconds": 30, "max_calls": 2, "max_rounds_per_agent": 3, "review_rounds": 0})
        self.assertEqual(self.asked, [])
        self.assertEqual((status["state"], status["partial"]), ("awaiting_choice", True))

    async def test_a_follow_up_that_runs_out_of_calls_ends_the_run_partial_with_its_earlier_rounds_kept(self) -> None:
        async def reader(call: AgentCall) -> AgentResult:
            try:
                call.budget.take_call()
            except BudgetExceeded as spent:
                return AgentResult({"summary": "stopped", "limitation": "budget"}, budget_hit=spent.kind)
            return AgentResult({"summary": "found", "limitation": None}, calls=1)

        self.team.script["ticket"] = reader
        self.team.script["source"] = reader
        self.answers = [[("source", "more"), ("ticket", "more")]]
        status = await self.run_to_end(follow_ups=1, budget={"max_seconds": 30, "max_calls": 3, "max_rounds_per_agent": 3, "review_rounds": 0})
        self.assertEqual((status["state"], status["partial"]), ("awaiting_choice", True))
        self.assertEqual((self.rounds("source"), self.rounds("ticket")), ([1, 2], [1, 2]))
        states = {(step["step_id"], step["round"]): step["state"] for step in self.store.list_steps(self.run_id)}
        self.assertEqual(states[("source", 1)], "ok")  # round one stays as it was

    async def test_a_time_out_in_round_two_does_not_overwrite_round_one(self) -> None:
        async def slow_second(call: AgentCall) -> AgentResult:
            if "follow_up" in call.inputs:
                await asyncio.sleep(30)
            return AgentResult({"summary": "first answer", "limitation": None}, calls=0)

        self.team.script["source"] = slow_second
        self.answers = [[("source", "more")]]
        status = await self.run_to_end(follow_ups=1, budget={"max_seconds": 0.5, "max_calls": 5, "max_rounds_per_agent": 3, "review_rounds": 0})
        self.assertTrue(status["partial"])
        saved = {step["round"]: (step["state"], step["output"]) for step in self.store.list_steps(self.run_id) if step["step_id"] == "source"}
        self.assertEqual(saved[1][0], "ok")
        self.assertEqual(saved[1][1]["summary"], "first answer")
        self.assertEqual(saved[2][0], "skipped")


if __name__ == "__main__":
    unittest.main()
