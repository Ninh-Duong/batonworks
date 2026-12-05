"""The `baton` command line: run, status, answer, over the running service (spec 011 T073)."""
from __future__ import annotations

import json
import unittest
from typing import Any

from batonworks.app import cli
from batonworks.app.cli import CliError

SECRET = "tok-never-print-this"


class FakeFlow:
    """A flow client that answers each tool from a script and records every call."""

    def __init__(self, **script: Any) -> None:
        self.script, self.calls = script, []

    async def __aenter__(self) -> FakeFlow:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool, arguments))
        answer = self.script[tool]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


WORKFLOW = {"pipeline": "analyze-ticket", "project": "orders", "env": None, "inputs": {"issue_key": "AB-123"},
            "optional_agents": [{"agent": "data", "reason": "A stored procedure is named."}], "questions": [], "explanation": ""}
CHOICES = [{"id": "implement", "label": "Implement it"}, {"id": "stop", "label": "Stop"}]
DONE = {"run_id": "run_1", "state": "awaiting_choice", "partial": False, "failed": False, "step_states": {"ticket": "ok", "source": "ok"},
        "question": {"text": "The analysis is ready. What would you like to do next?", "choices": CHOICES}}


def run(argv: list[str], flow: FakeFlow) -> tuple[int, list[str]]:
    lines: list[str] = []

    async def no_wait(_: float) -> None:
        return None

    code = cli.main(argv, client_factory=lambda: flow, out=lines.append, sleep=no_wait)
    return code, lines


class RunTest(unittest.TestCase):
    def flow(self) -> FakeFlow:
        working = {"run_id": "run_1", "state": "running", "partial": False, "failed": False, "step_states": {"ticket": "running", "source": "ok"}}
        return FakeFlow(**{
            "flow__start": {"run_id": "run_1", "state": "running", "workflow": WORKFLOW},
            "flow__status": [working, DONE],
            "flow__detail": {"part": "report", "offset": 0, "limit": 2000, "content": "# Report\nAll good.", "next_offset": None},
        })

    def test_a_request_is_passed_as_typed_the_workflow_is_shown_and_the_run_is_followed_to_its_question(self) -> None:
        flow = self.flow()
        code, lines = run(["read ticket AB-123 and analyze it for me"], flow)
        self.assertEqual(code, 0)
        self.assertEqual(flow.calls[0], ("flow__start", {"request": "read ticket AB-123 and analyze it for me"}))
        text = "\n".join(lines)
        self.assertIn("analyze-ticket", text)
        self.assertIn("issue_key: AB-123", text)
        self.assertIn("data: A stored procedure is named.", text)
        self.assertEqual([c[0] for c in flow.calls], ["flow__start", "flow__status", "flow__status", "flow__detail"])
        self.assertIn("All good.", text)
        self.assertIn("What would you like to do next?", text)
        self.assertIn("implement: Implement it", text)
        self.assertIn("baton answer run_1 <choice>", text)

    def test_the_run_command_and_loose_words_mean_the_same_and_flags_set_the_scope(self) -> None:
        for argv in (["run", "look", "at", "AB-123"], ["look", "at", "AB-123"]):
            flow = self.flow()
            run(argv, flow)
            self.assertEqual(flow.calls[0][1]["request"], "look at AB-123")
        flow = self.flow()
        run(["run", "x", "--project", "orders", "--env", "dev"], flow)
        self.assertEqual(flow.calls[0], ("flow__start", {"request": "x", "project": "orders", "env": "dev"}))

    def test_a_run_that_needs_input_says_what_and_how_to_answer(self) -> None:
        flow = FakeFlow(**{"flow__start": {"run_id": "run_2", "state": "awaiting_input", "workflow": WORKFLOW,
                                           "question": {"text": "Which environment?", "fields": ["env"]}}})
        code, lines = run(["read AB-123"], flow)
        text = "\n".join(lines)
        self.assertEqual(code, 0)
        self.assertIn("Which environment?", text)
        self.assertIn("baton answer run_2 --input env=<value>", text)
        self.assertEqual([c[0] for c in flow.calls], ["flow__start"])

    def test_a_partial_or_failed_run_says_so_and_still_asks(self) -> None:
        flow = self.flow()
        flow.script["flow__status"] = [{**DONE, "partial": True}]
        self.assertIn("partial", "\n".join(run(["read AB-123"], flow)[1]).lower())
        flow = self.flow()
        flow.script["flow__status"] = [{**DONE, "failed": True}]
        self.assertIn("failed", "\n".join(run(["read AB-123"], flow)[1]).lower())

    def test_a_run_with_no_report_prints_no_report(self) -> None:
        flow = self.flow()
        flow.script["flow__detail"] = CliError("The run has no report yet.")
        code, lines = run(["read AB-123"], flow)
        self.assertEqual(code, 0)
        self.assertIn("What would you like to do next?", "\n".join(lines))

    def test_a_long_report_is_read_page_by_page(self) -> None:
        flow = self.flow()
        flow.script["flow__detail"] = [{"part": "report", "offset": 0, "limit": 5, "content": "first ", "next_offset": 6},
                                       {"part": "report", "offset": 6, "limit": 5, "content": "second", "next_offset": None}]
        _, lines = run(["read AB-123"], flow)
        self.assertIn("first second", "".join(lines).replace("\n", ""))
        offsets = [c[1].get("offset", 0) for c in flow.calls if c[0] == "flow__detail"]
        self.assertEqual(offsets, [0, 6])

    def test_a_missing_request_is_a_usage_error(self) -> None:
        code, lines = run([], FakeFlow())
        self.assertEqual(code, 2)
        self.assertIn("Usage", "\n".join(lines))


class StatusAndAnswerTest(unittest.TestCase):
    def test_status_shows_the_state_the_steps_and_the_question(self) -> None:
        code, lines = run(["status", "run_1"], FakeFlow(flow__status=DONE))
        text = "\n".join(lines)
        self.assertEqual(code, 0)
        self.assertIn("run_1: awaiting_choice", text)
        self.assertIn("ticket: ok", text)
        self.assertIn("implement: Implement it", text)

    def test_status_shows_a_waiting_gate_and_how_to_approve_it(self) -> None:
        gate = {"gate": "plan", "digest": "abc", "how_to_approve": "Approve it in batonworks Status, or run: baton approve run_1 plan"}
        _, lines = run(["status", "run_1"], FakeFlow(flow__status={**DONE, "state": "awaiting_gate", "gate": gate}))
        self.assertIn("baton approve run_1 plan", "\n".join(lines))

    def test_answer_sends_a_choice(self) -> None:
        flow = FakeFlow(flow__answer={"run_id": "run_1", "state": "done"})
        code, lines = run(["answer", "run_1", "stop"], flow)
        self.assertEqual((code, flow.calls), (0, [("flow__answer", {"run_id": "run_1", "choice": "stop"})]))
        self.assertIn("run_1: done", "\n".join(lines))

    def test_answer_sends_input_as_key_value_pairs(self) -> None:
        flow = FakeFlow(flow__answer={"run_id": "run_1", "state": "running"})
        run(["answer", "run_1", "--input", "project=orders", "--input", "env=dev"], flow)
        self.assertEqual(flow.calls, [("flow__answer", {"run_id": "run_1", "input": {"project": "orders", "env": "dev"}})])

    def test_an_answer_that_starts_another_run_names_it(self) -> None:
        _, lines = run(["answer", "run_1", "investigate-more"], FakeFlow(flow__answer={"run_id": "run_9", "state": "running"}))
        self.assertIn("run_9", "\n".join(lines))

    def test_a_note_from_the_service_is_shown(self) -> None:
        _, lines = run(["answer", "run_1", "implement"], FakeFlow(flow__answer={"run_id": "run_1", "state": "awaiting_choice", "note": "The ticket-to-pr pipeline is not available in this version."}))
        self.assertIn("ticket-to-pr pipeline is not available", "\n".join(lines))

    def test_bad_answers_and_usage_errors_exit_with_a_message(self) -> None:
        for argv in (["answer"], ["answer", "run_1"], ["answer", "run_1", "stop", "--input", "a=b"], ["answer", "run_1", "--input", "novalue"],
                     ["status"]):
            with self.subTest(argv=argv):
                code, lines = run(argv, FakeFlow())
                self.assertEqual(code, 2)
                self.assertTrue(lines)


class ErrorTest(unittest.TestCase):
    def test_a_service_error_is_printed_and_exits_one(self) -> None:
        code, lines = run(["status", "run_nope"], FakeFlow(flow__status=CliError("Unknown run.")))
        self.assertEqual((code, lines), (1, ["Error: Unknown run."]))

    def test_a_service_that_is_not_running_says_how_to_start_it(self) -> None:
        class Down:
            async def __aenter__(self):
                raise CliError("The batonworks service did not answer. Is it running? Start it with: batonctl start")

            async def __aexit__(self, *exc: object) -> None:
                return None

        lines: list[str] = []
        code = cli.main(["status", "run_1"], client_factory=Down, out=lines.append)
        self.assertEqual(code, 1)
        self.assertIn("batonctl start", lines[0])

    def test_nothing_secret_is_ever_printed(self) -> None:
        flow = FakeFlow(flow__status={**DONE, "token": SECRET})
        _, lines = run(["status", "run_1"], flow)
        self.assertNotIn(SECRET, "\n".join(lines))


class ClientTest(unittest.TestCase):
    def test_the_json_a_tool_returns_is_decoded_and_an_error_result_raises(self) -> None:
        from mcp.types import CallToolResult, TextContent

        ok = CallToolResult(content=[TextContent(type="text", text=json.dumps({"run_id": "r"}))])
        bad = CallToolResult(content=[TextContent(type="text", text=json.dumps({"error": "Unknown run."}))], is_error=True)
        self.assertEqual(cli.decode(ok), {"run_id": "r"})
        with self.assertRaisesRegex(CliError, "Unknown run."):
            cli.decode(bad)
        with self.assertRaisesRegex(CliError, "did not answer"):
            cli.decode(CallToolResult(content=[TextContent(type="text", text="not json")]))


if __name__ == "__main__":
    unittest.main()
