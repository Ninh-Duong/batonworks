"""The flow__* tools: start, status, detail, answer, cancel (spec 011 T071, contracts/tools-and-api.md)."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from mcp.types import CallToolResult

from batonworks.core.extensions import ToolProvider
from batonworks.core.projects import ProjectConfig
from batonworks.flow.engine import FlowEngine, PlanRequest
from batonworks.flow.flow_tools import FlowTools
from batonworks.flow.planner_contract import Workflow
from batonworks.flow.store import JobStore
from tests.helpers.runs import Clock, FakeProtector, FakeTeam, analyze_pipeline, workflow

PROJECTS = {"orders": ProjectConfig("orders", ("dev", "stg", "prod"), "dev")}
WAIT = 5


def body(result: CallToolResult) -> dict[str, Any]:
    return json.loads(result.content[0].text)


class FlowToolsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = JobStore(Path(folder.name) / "jobs.sqlite3", protector=FakeProtector(), clock=Clock())
        self.addCleanup(self.store.close)
        self.team = FakeTeam()
        self.workflow = workflow()
        self.pipelines = {"analyze-ticket": analyze_pipeline()}
        self.engine = FlowEngine(self.store, self.pipelines, self.team.agents("ticket", "source", "data", "runtime", "pr", "analyst"),
                                 self.plan, projects=PROJECTS)
        self.addAsyncCleanup(self.engine.close)
        self.tools = FlowTools(self.engine, self.store)

    async def plan(self, request: PlanRequest) -> Workflow:
        return self.workflow

    async def call(self, name: str, **arguments: Any) -> CallToolResult:
        return await self.tools.call_tool(name, arguments)

    async def finished_run(self) -> str:
        run_id = body(await self.call("flow__start", request="read AB-123"))["run_id"]
        await asyncio.wait_for(self.engine.wait(run_id), WAIT)
        return run_id

    async def test_the_longest_request_follows_the_setting(self) -> None:
        tools = FlowTools(self.engine, self.store, request_chars=8)
        start = next(tool for tool in tools.tool_definitions() if tool.name == "flow__start")
        self.assertEqual(start.input_schema["properties"]["request"]["maxLength"], 8)
        refused = await tools.call_tool("flow__start", {"request": "read AB-123"})
        self.assertTrue(refused.is_error)

    # --- the definitions ------------------------------------------------------------------------------------

    def test_it_is_a_tool_provider_with_the_five_flow_tools(self) -> None:
        self.assertIsInstance(self.tools, ToolProvider)
        tools = {tool.name: tool for tool in self.tools.tool_definitions()}
        self.assertEqual(sorted(tools), ["flow__answer", "flow__cancel", "flow__detail", "flow__start", "flow__status"])
        self.assertEqual(tools["flow__start"].input_schema["required"], ["request"])
        self.assertEqual(sorted(tools["flow__start"].input_schema["properties"]), ["env", "project", "request"])
        self.assertEqual(tools["flow__detail"].input_schema["required"], ["run_id", "part"])
        self.assertEqual(tools["flow__detail"].input_schema["properties"]["part"]["enum"], ["report", "evidence", "diff", "workflow"])
        for name in ("flow__status", "flow__detail"):
            self.assertTrue(tools[name].annotations.read_only_hint, name)
        for name in ("flow__start", "flow__answer", "flow__cancel"):
            self.assertFalse(tools[name].annotations.read_only_hint, name)

    def test_there_is_no_tool_that_approves_a_gate(self) -> None:
        for tool in self.tools.tool_definitions():
            self.assertNotIn("approve", tool.name)
            self.assertNotIn("gate", json.dumps(tool.input_schema))
        answer = next(t for t in self.tools.tool_definitions() if t.name == "flow__answer")
        self.assertEqual(sorted(answer.input_schema["properties"]), ["choice", "input", "run_id"])

    # --- start and status -----------------------------------------------------------------------------------

    async def test_start_returns_the_run_its_state_and_the_workflow_to_show(self) -> None:
        started = body(await self.call("flow__start", request="read ticket AB-123 and analyze it", project="orders"))
        self.assertRegex(started["run_id"], r"^run_")
        self.assertEqual((started["state"], started["workflow"]["pipeline"]), ("running", "analyze-ticket"))
        await asyncio.wait_for(self.engine.wait(started["run_id"]), WAIT)

    async def test_status_returns_the_state_the_steps_the_flags_and_the_question(self) -> None:
        run_id = await self.finished_run()
        status = body(await self.call("flow__status", run_id=run_id))
        self.assertEqual((status["state"], status["partial"], status["failed"]), ("awaiting_choice", False, False))
        self.assertEqual(status["step_states"], {"plan": "ok", "ticket": "ok", "source": "ok", "analyze": "ok"})
        self.assertEqual([c["id"] for c in status["question"]["choices"]], ["implement", "investigate-more", "write-tests", "stop"])

    async def test_a_missing_input_is_a_question_in_the_status(self) -> None:
        self.workflow = workflow(project=None)
        started = body(await self.call("flow__start", request="read AB-123"))
        self.assertEqual((started["state"], started["question"]["fields"]), ("awaiting_input", ["project"]))

    async def test_bad_start_arguments_are_tool_errors(self) -> None:
        for arguments in ({}, {"request": ""}, {"request": "   "}, {"request": 5}, {"request": "x" * 5001}, {"request": "x", "project": 3}):
            with self.subTest(arguments=arguments):
                result = await self.call("flow__start", **arguments)
                self.assertTrue(result.is_error)
                self.assertIn("error", body(result))

    async def test_too_many_runs_working_is_refused(self) -> None:
        release = asyncio.Event()

        async def hold(call):
            await asyncio.wait_for(release.wait(), WAIT)
            return await self.team._reader("source", call)

        self.team.script["source"] = hold
        engine = FlowEngine(self.store, self.pipelines, self.team.agents("ticket", "source", "analyst"), self.plan, projects=PROJECTS, max_active=1)
        self.addAsyncCleanup(engine.close)
        tools = FlowTools(engine, self.store)
        first = json.loads((await tools.call_tool("flow__start", {"request": "one"})).content[0].text)
        second = await tools.call_tool("flow__start", {"request": "two"})
        self.assertTrue(second.is_error)
        self.assertIn("working", body(second)["error"])
        release.set()
        await asyncio.wait_for(engine.wait(first["run_id"]), WAIT)

    # --- detail ----------------------------------------------------------------------------------------------

    async def test_the_report_is_paged(self) -> None:
        run_id = await self.finished_run()
        first = body(await self.call("flow__detail", run_id=run_id, part="report", limit=10))
        self.assertEqual((first["part"], first["offset"], len(first["content"])), ("report", 0, 10))
        self.assertEqual(first["next_offset"], 10)
        rest = body(await self.call("flow__detail", run_id=run_id, part="report", offset=10, limit=10000))
        self.assertIsNone(rest["next_offset"])
        self.assertTrue((first["content"] + rest["content"]).startswith("# Report"))

    async def test_the_evidence_is_listed_and_read_by_source_id(self) -> None:
        run_id = await self.finished_run()
        listing = body(await self.call("flow__detail", run_id=run_id, part="evidence"))
        self.assertEqual(sorted(item["source_id"] for item in listing["items"]), ["source-1", "ticket-1"])
        self.assertNotIn("content", listing["items"][0])
        pages = body(await self.call("flow__detail", run_id=run_id, part="evidence", source_ids=["ticket-1"]))
        self.assertEqual(pages["items"][0]["content"], "ticket evidence text")

    async def test_the_workflow_is_shown(self) -> None:
        run_id = await self.finished_run()
        shown = body(await self.call("flow__detail", run_id=run_id, part="workflow"))
        self.assertEqual(shown["workflow"]["pipeline"], "analyze-ticket")

    async def test_a_part_the_run_does_not_have_is_a_tool_error(self) -> None:
        run_id = await self.finished_run()
        diff = await self.call("flow__detail", run_id=run_id, part="diff")
        self.assertTrue(diff.is_error)
        self.assertIn("no diff", body(diff)["error"])
        unknown = await self.call("flow__detail", run_id=run_id, part="secrets")
        self.assertTrue(unknown.is_error)
        missing = await self.call("flow__detail", run_id=run_id, part="evidence", source_ids=["nope-1"])
        self.assertTrue(missing.is_error)

    # --- answer and cancel ----------------------------------------------------------------------------------

    async def test_a_choice_closes_the_run(self) -> None:
        run_id = await self.finished_run()
        answered = body(await self.call("flow__answer", run_id=run_id, choice="stop"))
        self.assertEqual((answered["run_id"], answered["state"]), (run_id, "done"))

    async def test_a_choice_that_starts_a_pipeline_returns_the_new_run_id(self) -> None:
        self.pipelines["investigate"] = analyze_pipeline(id="investigate", requires=[])
        run_id = await self.finished_run()
        self.workflow = workflow(pipeline="investigate")
        answered = body(await self.call("flow__answer", run_id=run_id, choice="investigate-more"))
        self.assertNotEqual(answered["run_id"], run_id)
        await asyncio.wait_for(self.engine.wait(answered["run_id"]), WAIT)

    async def test_an_input_answer_resumes_a_waiting_run(self) -> None:
        self.workflow = workflow(project=None)
        started = body(await self.call("flow__start", request="read AB-123"))
        answered = body(await self.call("flow__answer", run_id=started["run_id"], input={"project": "orders"}))
        self.assertEqual(answered["state"], "running")
        await asyncio.wait_for(self.engine.wait(started["run_id"]), WAIT)

    async def test_an_answer_cannot_approve_a_gate(self) -> None:
        run_id = await self.finished_run()
        digest = self.store.create_gate(run_id, "plan", "the plan")
        for choice in ("approve", "approve plan", "plan", digest):
            with self.subTest(choice=choice):
                result = await self.call("flow__answer", run_id=run_id, choice=choice)
                self.assertTrue(result.is_error)
        self.assertEqual(self.store.get_gate(run_id, "plan")["state"], "pending")

    async def test_a_bad_answer_is_a_tool_error_with_a_reason(self) -> None:
        run_id = await self.finished_run()
        for arguments in ({}, {"choice": "stop", "input": {"project": "orders"}}, {"choice": "launch"}, {"choice": 5}, {"input": "x"}):
            with self.subTest(arguments=arguments):
                result = await self.call("flow__answer", run_id=run_id, **arguments)
                self.assertTrue(result.is_error)
                self.assertTrue(body(result)["error"])

    async def test_cancel_returns_the_cancelled_state(self) -> None:
        self.workflow = workflow(project=None)
        run_id = body(await self.call("flow__start", request="read AB-123"))["run_id"]
        self.assertEqual(body(await self.call("flow__cancel", run_id=run_id))["state"], "cancelled")
        again = await self.call("flow__cancel", run_id=run_id)
        self.assertTrue(again.is_error)

    # --- errors ---------------------------------------------------------------------------------------------

    async def test_an_unknown_run_or_tool_is_a_tool_error(self) -> None:
        for name in ("flow__status", "flow__cancel"):
            result = await self.call(name, run_id="run_nope")
            self.assertEqual((result.is_error, body(result)["error"]), (True, "Unknown run."))
        self.assertTrue((await self.call("flow__status")).is_error)
        self.assertTrue((await self.call("flow__nothing")).is_error)

    async def test_an_error_never_carries_a_stack_trace_or_an_internal_name(self) -> None:
        text = (await self.call("flow__status", run_id="run_nope")).content[0].text
        self.assertNotIn("Traceback", text)
        self.assertNotIn("KeyError", text)


if __name__ == "__main__":
    unittest.main()
