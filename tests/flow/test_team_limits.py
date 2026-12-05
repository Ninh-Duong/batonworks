"""The tunables of settings.jobs reach the agents of the team, and every model input is masked with the audit log's redactor
(these are the checks that moved from the old job runner's settings-wiring tests)."""
from __future__ import annotations

import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

from batonworks.agents.analyst import AnalystReport
from batonworks.agents.code_reviewer import Review
from batonworks.agents.readers import ReaderOutcome
from batonworks.agents.roster import load_roster
from batonworks.core.settings import JobSettings
from batonworks.flow import team as team_module
from batonworks.flow.budget import Budget
from batonworks.flow.engine import AgentCall, FollowUpRequest, PlanRequest
from batonworks.flow.pipelines import BudgetLimits, Step
from batonworks.flow.planner_contract import Workflow
from batonworks.flow.team import REVIEW_INPUT_FACTOR, Team

LIMITS = JobSettings(context_chars=1234, provider_output_tokens=77, tool_result_chars=555, coordinator_output_tokens=88,
                     coordinator_input_chars=999)
BUDGET = Budget(BudgetLimits(30, 30, 5, 0))


@asynccontextmanager
async def session(run_id: str, agent: str):
    yield object()


def masked(text: str, limit: int) -> str:
    return text.replace("SECRET", "[masked]")[:limit]


def call(agent: str, **inputs) -> AgentCall:
    async def add_evidence(item) -> None:
        pass

    workflow = Workflow("analyze-ticket", "orders", "dev", {"issue_key": "AB-1"})
    return AgentCall("run_1", Step(agent, agent, None, None, (), ()), "question", workflow, inputs, BUDGET, add_evidence)


class TeamLimitsTest(unittest.IsolatedAsyncioTestCase):
    def team(self) -> Team:
        providers = {name: object() for name in ("planner", "source", "analyst", "code-reviewer")}
        return Team(load_roster(), providers, session, {}, limits=LIMITS, redact=masked)

    def assertMasks(self, redactor) -> None:
        self.assertEqual(redactor("a SECRET b"), "a [masked] b")

    async def test_a_reader_gets_the_context_token_and_result_limits_of_the_settings(self) -> None:
        outcome = ReaderOutcome("found", None, (), 0)
        with patch.object(team_module, "run_reader", AsyncMock(return_value=outcome)) as run:
            await self.team().agents()["source"](call("source"))
        options = run.call_args.kwargs
        self.assertEqual((options["context_chars"], options["output_tokens"], options["result_chars"], options["max_rounds"]), (1234, 77, 555, 5))
        self.assertMasks(options["redactor"])

    async def test_the_analyst_gets_the_coordinator_limits_of_the_settings(self) -> None:
        with patch.object(team_module, "run_analyst", AsyncMock(return_value=AnalystReport("report", "default", ()))) as run:
            await self.team().agents()["analyst"](call("analyst", evidence=[], standard="investigation"))
        options = run.call_args.kwargs
        self.assertEqual((options["output_tokens"], options["input_chars"], options["result_chars"], options["max_rounds"]), (88, 999, 555, 5))
        self.assertMasks(options["redactor"])
        self.assertEqual(run.call_args.args[3].standard, "investigation")  # the AnalystInput of the pipeline's standard

    async def test_the_code_reviewer_gets_the_coordinator_limits_of_the_settings(self) -> None:
        with patch.object(team_module, "run_code_reviewer", AsyncMock(return_value=Review((), "none", 0))) as run:
            await self.team().agents()["code-reviewer"](call("code-reviewer", diff=[]))
        options = run.call_args.kwargs
        self.assertEqual((options["output_tokens"], options["input_chars"]), (88, 999 * REVIEW_INPUT_FACTOR))  # a diff is read at four times the report budget
        self.assertMasks(options["redactor"])

    async def test_the_planner_gets_the_provider_limits_of_the_settings_for_a_plan_and_for_a_follow_up(self) -> None:
        workflow = Workflow("analyze-ticket", "orders", "dev", {"issue_key": "AB-1"})
        with patch.object(team_module, "run_planner", AsyncMock(return_value=workflow)) as plan:
            await self.team().plan(PlanRequest("run_1", "question", None, None, {}))
        with patch.object(team_module, "run_follow_up", AsyncMock(return_value=[])) as follow_up:
            await self.team().follow_up(FollowUpRequest("question", workflow, [], ("source",), 2, 1))
        for options in (plan.call_args.kwargs, follow_up.call_args.kwargs):
            self.assertEqual((options["output_tokens"], options["result_chars"]), (77, 555))
            self.assertMasks(options["redactor"])

    async def test_without_a_redactor_nothing_is_masked_and_the_default_limits_are_the_settings_defaults(self) -> None:
        team = Team(load_roster(), {"source": object()}, session, {})
        self.assertEqual(team.limits, JobSettings())
        self.assertIsNone(team._redactor())


class TeamScopeAndMaskingTest(unittest.IsolatedAsyncioTestCase):
    def team(self) -> Team:
        return Team(load_roster(), {"planner": object(), "analyst": object()}, session, {}, limits=LIMITS, redact=masked)

    async def test_the_project_and_environment_the_caller_named_outrank_the_planners_and_the_planner_is_told_them(self) -> None:
        planned = Workflow("investigate", "billing", "prod", {"issue_key": "AB-1"})
        with patch.object(team_module, "run_planner", AsyncMock(return_value=planned)) as plan:
            workflow = await self.team().plan(PlanRequest("run_1", "prod errors in billing", "orders", "dev", {}, "investigate", {"rcid": "r-1"}))
        self.assertEqual((workflow.project, workflow.env), ("orders", "dev"))
        self.assertEqual(workflow.inputs, {"issue_key": "AB-1", "rcid": "r-1"})
        hints = plan.call_args.args[4].hints
        self.assertEqual(hints, {"rcid": "r-1", "project": "orders", "env": "dev"})

    async def test_what_the_planner_chose_stands_when_the_caller_named_nothing(self) -> None:
        planned = Workflow("investigate", "billing", "prod", {})
        with patch.object(team_module, "run_planner", AsyncMock(return_value=planned)):
            workflow = await self.team().plan(PlanRequest("run_1", "question", None, None, {}))
        self.assertEqual((workflow.project, workflow.env), ("billing", "prod"))

    async def test_a_window_the_planner_made_up_is_dropped_and_one_the_user_wrote_stays(self) -> None:
        window = {"window_start": "2026-12-04T09:00:00+07:00", "window_end": "2026-12-04T10:00:00+07:00"}
        planned = Workflow("investigate", "orders", "dev", {"rcid": "r-1", **window})
        for request, expected in (("errors in orders", {"rcid": "r-1"}), ("errors in orders on 2026-12-04 from 9am", {"rcid": "r-1", **window})):
            with self.subTest(request), patch.object(team_module, "run_planner", AsyncMock(return_value=planned)):
                workflow = await self.team().plan(PlanRequest("run_1", request, None, None, {}))
            self.assertEqual(workflow.inputs, expected)

    async def test_the_redactor_masks_without_cutting_so_a_long_planner_input_is_not_shortened(self) -> None:
        redactor = self.team()._redactor()
        text = "x" * 200_000 + " SECRET"
        self.assertEqual(redactor(text), "x" * 200_000 + " [masked]")

    async def test_the_report_is_masked_before_it_is_stored(self) -> None:
        report = AnalystReport("The key is SECRET", "default", ())
        with patch.object(team_module, "run_analyst", AsyncMock(return_value=report)):
            result = await self.team().agents()["analyst"](call("analyst", evidence=[], standard="investigation"))
        self.assertEqual(result.output, "The key is [masked]")


if __name__ == "__main__":
    unittest.main()
