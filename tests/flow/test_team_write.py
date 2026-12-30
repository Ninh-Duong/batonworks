"""The Team's functions for the write pipeline: the Test agent, the Writer and the findings of the Code reviewer (spec 011 T094)."""
from __future__ import annotations

import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

from batonworks.agents.code_reviewer import Finding, Review
from batonworks.agents.roster import load_roster
from batonworks.agents.test_agent import TestAgentFailed, TestFiles
from batonworks.core.settings import JobSettings
from batonworks.flow import team as team_module
from batonworks.flow.budget import Budget
from batonworks.flow.pipelines import BudgetLimits, Step
from batonworks.flow.planner_contract import Workflow
from batonworks.flow.team import Team
from batonworks.runners.coding_cli import CliResult

LIMITS = JobSettings(provider_output_tokens=77, tool_result_chars=555)


@asynccontextmanager
async def session(run_id: str, agent: str):
    yield object()


def call(agent: str, budget: Budget | None = None, **inputs):
    from batonworks.flow.engine import AgentCall

    async def add_evidence(item) -> None:
        pass

    step = Step(agent, agent, None, None, (), ())
    return AgentCall("run_1", step, "implement AB-1", Workflow("ticket-to-pr", "orders", None, {"issue_key": "AB-1"}), inputs,
                     budget or Budget(BudgetLimits(120, 30, 5, 2)), add_evidence)


class TestAgentFunctionTest(unittest.IsolatedAsyncioTestCase):
    def team(self) -> Team:
        return Team(load_roster(), {"test": object()}, session, {}, limits=LIMITS, redact=lambda text, limit: text.replace("SECRET", "[masked]"))

    async def test_it_is_available_only_with_a_model(self) -> None:
        self.assertIn("test", self.team().agents())
        self.assertNotIn("test", Team(load_roster(), {}, session, {}).agents())

    async def test_the_agent_gets_the_criteria_and_the_signatures_and_nothing_else(self) -> None:
        written = TestFiles({"tests/test_a.py": "def test_a(): pass\n"}, "one test")
        with patch.object(team_module, "run_test_agent", AsyncMock(return_value=written)) as run:
            result = await self.team().agents()["test"](call("test", criteria="It says done.", signatures=["def f(x)"], plan="SECRET PLAN"))
        task = run.call_args.args[3]
        self.assertEqual((task.criteria, list(task.signatures)), ("It says done.", ["def f(x)"]))
        self.assertEqual(sorted(vars(task)), ["criteria", "framework", "signatures"])  # the plan the call carried never reaches the agent
        self.assertEqual(result.output, {"files": {"tests/test_a.py": "def test_a(): pass\n"}, "summary": "one test"})
        options = run.call_args.kwargs
        self.assertEqual(options["result_chars"], 555)
        self.assertNotIn("output_tokens", options)  # a reader's answer budget would cut whole test files: the agent keeps its own
        self.assertEqual(options["redactor"]("a SECRET b"), "a [masked] b")

    async def test_without_criteria_there_is_nothing_to_write_tests_from(self) -> None:
        with patch.object(team_module, "run_test_agent", AsyncMock()) as run:
            result = await self.team().agents()["test"](call("test", criteria="  ", signatures=["def f(x)"]))
        self.assertIn("No acceptance criteria", result.failed)
        run.assert_not_awaited()

    async def test_an_invalid_answer_is_a_failure_with_a_safe_message(self) -> None:
        with patch.object(team_module, "run_test_agent", AsyncMock(side_effect=TestAgentFailed("the answer has no files"))):
            result = await self.team().agents()["test"](call("test", criteria="It says done.", signatures=[]))
        self.assertEqual(result.failed, "the answer has no files")


class WriterFunctionTest(unittest.IsolatedAsyncioTestCase):
    def team(self, runner: str | None = "claude-code") -> Team:
        return Team(load_roster(), {}, session, {}, limits=LIMITS, writer_runner=runner, writer_model="writer-model")

    async def test_the_writer_is_available_only_with_a_runner_whose_cli_is_there(self) -> None:
        with patch.object(team_module, "availability", return_value=None):
            self.assertIn("writer", self.team().agents())
            self.assertNotIn("writer", self.team(None).agents())
        with patch.object(team_module, "availability", return_value="claude is not installed"):
            self.assertNotIn("writer", self.team().agents())

    async def test_one_round_runs_the_cli_in_the_worktree_with_the_plan_the_locked_tests_and_the_feedback(self) -> None:
        ran = CliResult(True, 0, False, "I changed src/feature.txt", None)
        with tempfile.TemporaryDirectory() as folder, patch.object(team_module, "availability", return_value=None), \
                patch.object(team_module, "run_writer", AsyncMock(return_value=ran)) as run:
            result = await self.team().agents()["writer"](call(
                "writer", plan="PLAN TEXT", tests=["tests/test_feature.py"], worktree=folder, round=2,
                review=["src/feature.txt:1: not covered"], check_failures="test: FAILED",
            ))
        runner, request, cwd = run.call_args.args
        self.assertEqual((runner, cwd, run.call_args.kwargs["model"]), ("claude-code", Path(folder), "writer-model"))
        self.assertTrue(request.startswith(load_roster()["writer"].prompt.strip()))  # editing skills/writer.md changes the Writer
        for text in ("PLAN TEXT", "tests/test_feature.py", "src/feature.txt:1: not covered", "test: FAILED"):
            self.assertIn(text, request)
        self.assertGreater(run.call_args.kwargs["timeout"], 0)
        self.assertEqual(result.output, {"summary": "I changed src/feature.txt"})

    async def test_a_cli_that_fails_times_out_or_is_missing_is_a_failure_that_names_why(self) -> None:
        cases = {"timed out": CliResult(False, None, True, "", None), "exit code 2": CliResult(False, 2, False, "boom", None),
                 "not available": CliResult(False, None, False, "", "claude is not installed")}
        for expected, ran in cases.items():
            with self.subTest(expected), tempfile.TemporaryDirectory() as folder, patch.object(team_module, "availability", return_value=None), \
                    patch.object(team_module, "run_writer", AsyncMock(return_value=ran)):
                result = await self.team().agents()["writer"](call("writer", plan="p", tests=[], worktree=folder))
            self.assertIn(expected, result.failed)

    async def test_what_the_cli_said_is_not_in_the_failure_text(self) -> None:
        ran = CliResult(False, 1, False, "secret output of the tool", None)
        with tempfile.TemporaryDirectory() as folder, patch.object(team_module, "availability", return_value=None), \
                patch.object(team_module, "run_writer", AsyncMock(return_value=ran)):
            result = await self.team().agents()["writer"](call("writer", plan="p", tests=[], worktree=folder))
        self.assertNotIn("secret", result.failed)


class ReviewerFindingsTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_step_output_carries_the_findings_the_engine_feeds_back_to_the_writer(self) -> None:
        finding = Finding("blocking", "src/a.py", 4, None, "Not capped.", "diff-1-1")
        team = Team(load_roster(), {"code-reviewer": object()}, session, {}, limits=JobSettings())
        with patch.object(team_module, "run_code_reviewer", AsyncMock(return_value=Review((finding,), "One issue.", 0))) as run:
            result = await team.agents()["code-reviewer"](call("code-reviewer", diff=[], plan="the plan", **{"test-results": "test: passed"}))
        review_input = run.call_args.args[2]
        self.assertEqual((review_input.plan, review_input.test_results), ("the plan", "test: passed"))
        self.assertEqual(result.output["findings"], [{"severity": "blocking", "file": "src/a.py", "line": 4, "hunk": None,
                                                      "source_id": "diff-1-1", "text": "Not capped."}])
        self.assertIn("Not capped.", result.output["summary"])


if __name__ == "__main__":
    unittest.main()
