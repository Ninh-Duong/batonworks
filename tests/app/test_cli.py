"""The `baton` command line: run, status, answer, over the running service (spec 011 T073), and the gate commands (T095)."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from urllib.error import HTTPError, URLError

from batonworks.app import cli
from batonworks.app.cli import AdminClient, CliError
from tests.helpers.desktop import DesktopFakeResponse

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

    def test_the_workflow_shows_its_agents_budget_gates_and_the_agents_that_are_not_available(self) -> None:
        shown = {**WORKFLOW, "agents": ["ticket", "source", "analyst"], "budget": {"seconds": 600, "calls": 30, "rounds": 8}, "gates": [],
                 "unavailable": [{"agent": "runtime", "reason": "no model is configured for it"}]}
        flow = FakeFlow(**{"flow__start": {"run_id": "run_3", "state": "done", "workflow": shown}})
        text = "\n".join(run(["read AB-123"], flow)[1])
        for line in ("agents, in order: ticket, source, analyst", "budget: 600 seconds, 30 calls, 8 rounds per agent", "gates: none",
                     "not available: runtime (no model is configured for it)"):
            self.assertIn(line, text)
        gated = {**shown, "gates": ["plan", "diff"]}
        flow = FakeFlow(**{"flow__start": {"run_id": "run_3", "state": "done", "workflow": gated}})
        self.assertIn("gates: plan, diff", "\n".join(run(["implement AB-123"], flow)[1]))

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
                     ["status", "run_1", "run_2"]):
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


ADMIN_TOKEN = "admin-token-never-print-" + "z" * 24
DIGEST = "d" * 64
PLAN = "Add a retry to the order sync.\nFiles: sync.py."


class FakeAdmin:
    """The admin client the CLI is given: scripted pages and answers, every call recorded."""

    def __init__(self, pages: list[dict[str, Any]] | None = None, **script: Any) -> None:
        self.pages = pages if pages is not None else [{"gate": "plan", "digest": DIGEST, "state": "pending", "subject": PLAN, "next_offset": None}]
        self.script, self.calls = script, []

    def pending(self) -> list[dict[str, Any]]:
        self.calls.append(("pending",))
        return self.script.get("pending", [])

    def gate_page(self, run_id: str, gate: str, offset: int) -> dict[str, Any]:
        self.calls.append(("gate_page", run_id, gate, offset))
        page = next(page for page in self.pages if page.get("at", 0) == offset)
        return {key: value for key, value in page.items() if key != "at"}

    def decide(self, run_id: str, gate: str, action: str, digest: str, *, channel: str) -> dict[str, Any]:
        self.calls.append(("decide", run_id, gate, action, digest, channel))
        answer = self.script.get("decide", {"state": "approved" if action == "approve" else "rejected"})
        if isinstance(answer, Exception):
            raise answer
        return answer

    def remove_worktree(self, run_id: str) -> dict[str, Any]:
        self.calls.append(("remove_worktree", run_id))
        answer = self.script.get("remove_worktree", {"removed": True, "path": "work/run_1"})
        if isinstance(answer, Exception):
            raise answer
        return answer

    def sent(self) -> list[tuple[Any, ...]]:
        return [call for call in self.calls if call[0] == "decide"]


def run_admin(argv: list[str], admin: Any, *answers: str) -> tuple[int, list[str], list[str]]:
    """Run a gate command; `answers` are what the user types at each prompt (none: the input ends)."""
    lines, prompts, typed = [], [], list(answers)

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        if not typed:
            raise EOFError
        return typed.pop(0)

    code = cli.main(argv, client_factory=lambda: FakeFlow(), admin_factory=lambda: admin, out=lines.append, ask=ask, interactive=lambda: True)
    return code, lines, prompts


class DecideTest(unittest.TestCase):
    def test_a_decision_needs_a_terminal_so_a_piped_y_decides_nothing(self) -> None:
        for command in ("approve", "reject"):
            admin, lines, asked = FakeAdmin(), [], []
            code = cli.main([command, "run_1", "plan"], admin_factory=lambda admin=admin: admin, out=lines.append,
                            ask=lambda prompt, asked=asked: asked.append(prompt) or "y", interactive=lambda: False)
            self.assertEqual(code, 1)
            self.assertIn("needs a terminal", lines[-1])
            self.assertEqual((admin.calls, asked), ([], []))  # the service was not even asked for the subject

    def test_the_real_check_is_that_stdin_and_stdout_are_a_terminal(self) -> None:
        from unittest import mock

        admin, lines = FakeAdmin(), []
        with mock.patch.object(cli.sys, "stdin", mock.Mock(isatty=lambda: False)):
            code = cli.main(["approve", "run_1", "plan"], admin_factory=lambda: admin, out=lines.append, ask=lambda _: "y")
        self.assertEqual((code, admin.sent()), (1, []))

    def test_control_characters_in_the_subject_cannot_redraw_what_is_approved(self) -> None:
        page = [{"gate": "diff", "digest": DIGEST, "state": "pending", "subject": "+ safe line" + chr(27) + "[1A" + chr(27) + "[2K" + chr(13) + "bidi" + chr(0x202E) + "\n+ next\ttab", "next_offset": None}]
        code, lines, _ = run_admin(["approve", "run_1", "diff"], FakeAdmin(page), "n")
        shown = "\n".join(lines)
        self.assertEqual(code, 0)
        self.assertNotIn(chr(27), shown)
        self.assertNotIn(chr(13), shown)
        self.assertNotIn(chr(0x202E), shown)
        self.assertIn("+ safe line[1A[2Kbidi\n+ next\ttab", shown)

    def test_the_subject_is_shown_then_only_a_y_sends_the_decision_with_the_digest_shown_and_the_channel_cli(self) -> None:
        admin = FakeAdmin()
        code, lines, prompts = run_admin(["approve", "run_1", "plan"], admin, "y")
        self.assertEqual(code, 0)
        text = "\n".join(lines)
        self.assertLess(text.index("Add a retry to the order sync."), text.index("the plan gate is approved"))
        self.assertEqual(prompts, ["Approve the plan of run_1? [y/N] "])
        self.assertEqual(admin.sent(), [("decide", "run_1", "plan", "approve", DIGEST, "cli")])
        self.assertIn("run_1: the plan gate is approved", text)

    def test_reject_sends_a_rejection(self) -> None:
        admin = FakeAdmin(pages=[{"gate": "diff", "digest": DIGEST, "state": "pending", "subject": "diff --git a/x b/x", "next_offset": None}])
        code, lines, prompts = run_admin(["reject", "run_1", "diff"], admin, "Y")
        self.assertEqual((code, prompts), (0, ["Reject the diff of run_1? [y/N] "]))
        self.assertEqual(admin.sent(), [("decide", "run_1", "diff", "reject", DIGEST, "cli")])
        self.assertIn("the diff gate is rejected", "\n".join(lines))

    def test_anything_but_a_y_sends_nothing(self) -> None:
        for answer in ("n", "N", "", "yes", "no", "x", "  "):
            with self.subTest(answer=answer):
                admin = FakeAdmin()
                code, lines, _ = run_admin(["approve", "run_1", "plan"], admin, answer)
                self.assertEqual((code, admin.sent()), (0, []))
                self.assertIn("Nothing was sent", "\n".join(lines))

    def test_an_input_that_ends_at_the_prompt_is_a_no(self) -> None:
        admin = FakeAdmin()
        code, lines, prompts = run_admin(["approve", "run_1", "plan"], admin)
        self.assertEqual((code, len(prompts), admin.sent()), (0, 1, []))
        self.assertIn("Nothing was sent", "\n".join(lines))

    def test_a_refused_decision_prints_the_reason_and_exits_one(self) -> None:
        admin = FakeAdmin(decide=CliError("The plan gate was already approved."))
        code, lines, _ = run_admin(["approve", "run_1", "plan"], admin, "y")
        self.assertEqual(code, 1)
        self.assertEqual(lines[-1], "Error: The plan gate was already approved.")

    def test_a_gate_that_was_decided_already_is_not_offered(self) -> None:
        admin = FakeAdmin(pages=[{"gate": "plan", "digest": DIGEST, "state": "expired", "subject": PLAN, "next_offset": None}])
        code, lines, prompts = run_admin(["approve", "run_1", "plan"], admin, "y")
        self.assertEqual((code, prompts, admin.sent()), (1, [], []))
        self.assertEqual(lines, ["Error: The plan gate of run_1 was already expired."])

    def test_a_long_subject_is_read_page_by_page_and_shown_whole(self) -> None:
        pages = [{"gate": "plan", "digest": DIGEST, "state": "pending", "subject": "first ", "next_offset": 6},
                 {"at": 6, "gate": "plan", "digest": DIGEST, "state": "pending", "subject": "second ", "next_offset": 13},
                 {"at": 13, "gate": "plan", "digest": DIGEST, "state": "pending", "subject": "third", "next_offset": None}]
        admin = FakeAdmin(pages=pages)
        _, lines, _ = run_admin(["approve", "run_1", "plan"], admin, "y")
        self.assertEqual([call[3] for call in admin.calls if call[0] == "gate_page"], [0, 6, 13])
        self.assertIn("first second third", "\n".join(lines))
        self.assertEqual(admin.sent(), [("decide", "run_1", "plan", "approve", DIGEST, "cli")])

    def test_a_subject_that_changes_while_it_is_read_sends_nothing(self) -> None:
        pages = [{"gate": "plan", "digest": DIGEST, "state": "pending", "subject": "first ", "next_offset": 6},
                 {"at": 6, "gate": "plan", "digest": "e" * 64, "state": "pending", "subject": "second", "next_offset": None}]
        admin = FakeAdmin(pages=pages)
        code, lines, prompts = run_admin(["approve", "run_1", "plan"], admin, "y")
        self.assertEqual((code, prompts, admin.sent()), (1, [], []))
        self.assertIn("changed while it was being read", lines[-1])

    def test_a_service_that_does_not_advance_the_page_is_not_followed_for_ever(self) -> None:
        admin = FakeAdmin(pages=[{"gate": "plan", "digest": DIGEST, "state": "pending", "subject": "x", "next_offset": 0}])
        code, lines, _ = run_admin(["approve", "run_1", "plan"], admin, "y")
        self.assertEqual((code, len(admin.calls)), (1, 1))
        self.assertIn("did not answer as expected", lines[-1])

    def test_a_service_that_is_not_running_is_one_plain_line(self) -> None:
        def down() -> Any:
            raise CliError(cli.NOT_RUNNING)

        lines: list[str] = []
        code = cli.main(["approve", "run_1", "plan"], admin_factory=down, out=lines.append, ask=lambda _: "y", interactive=lambda: True)
        self.assertEqual((code, lines), (1, [f"Error: {cli.NOT_RUNNING}"]))


class OtherAdminCommandsTest(unittest.TestCase):
    def test_status_without_a_run_id_lists_the_runs_that_wait_for_a_gate(self) -> None:
        waiting = [{"run_id": "run_1", "pipeline": "ticket-to-pr", "gate": "plan", "digest": DIGEST, "summary": "Add a retry"},
                   {"run_id": "run_2", "pipeline": "ticket-to-pr", "gate": "diff", "digest": DIGEST, "summary": "diff --git"}]
        admin = FakeAdmin(pending=waiting)
        code, lines, _ = run_admin(["status"], admin)
        text = "\n".join(lines)
        self.assertEqual((code, admin.calls), (0, [("pending",)]))
        self.assertIn("run_1: plan gate (ticket-to-pr) Add a retry", text)
        self.assertIn("run_2: diff gate (ticket-to-pr) diff --git", text)
        self.assertIn("baton approve <run_id> <gate>", text)

    def test_status_without_waiting_gates_says_so(self) -> None:
        self.assertEqual(run_admin(["status"], FakeAdmin())[:2], (0, ["No run is waiting for a gate."]))

    def test_status_with_a_run_id_keeps_using_the_flow_tools(self) -> None:
        admin, flow = FakeAdmin(), FakeFlow(flow__status=DONE)
        lines: list[str] = []
        code = cli.main(["status", "run_1"], client_factory=lambda: flow, admin_factory=lambda: admin, out=lines.append)
        self.assertEqual((code, admin.calls, [call[0] for call in flow.calls]), (0, [], ["flow__status"]))

    def test_the_worktree_is_removed_or_the_run_is_said_to_have_none(self) -> None:
        admin = FakeAdmin()
        code, lines, _ = run_admin(["worktree", "remove", "run_1"], admin)
        self.assertEqual((code, admin.calls), (0, [("remove_worktree", "run_1")]))
        self.assertEqual(lines, ["Removed the worktree of run_1: work/run_1"])
        none = FakeAdmin(remove_worktree={"removed": False, "path": None})
        self.assertEqual(run_admin(["worktree", "remove", "run_1"], none)[1], ["run_1 has no worktree to remove."])
        refused = FakeAdmin(remove_worktree=CliError("There is no such run."))
        self.assertEqual(run_admin(["worktree", "remove", "run_x"], refused)[:2], (1, ["Error: There is no such run."]))

    def test_a_wrong_gate_command_is_a_usage_error_that_touches_no_service(self) -> None:
        for argv in (["approve"], ["approve", "run_1"], ["approve", "run_1", "other"], ["reject", "run_1", "plan", "extra"],
                     ["approve", "run_1", "plan", "--env", "dev"], ["worktree"], ["worktree", "run_1"], ["worktree", "remove"],
                     ["worktree", "drop", "run_1"], ["status", "run_1", "run_2"]):
            with self.subTest(argv=argv):
                admin = FakeAdmin()
                code, lines, prompts = run_admin(argv, admin, "y")
                self.assertEqual((code, admin.calls, prompts), (2, [], []))
                self.assertIn("Usage", "\n".join(lines))

    def test_the_usage_text_names_the_gate_commands(self) -> None:
        usage = "\n".join(cli.USAGE)
        for command in ("baton status [<run_id>]", "baton approve <run_id> plan|diff", "baton reject", "baton worktree remove <run_id>"):
            self.assertIn(command, usage)


class AdminOpener:
    """Answers by (method, path); a value that is an exception is raised. Records every request."""

    def __init__(self, answers: dict[tuple[str, str], Any]) -> None:
        self.answers, self.requests = answers, []

    def __call__(self, request: Any, timeout: float) -> Any:
        method, path = request.get_method(), request.full_url.removeprefix("http://127.0.0.1:8765")
        self.requests.append(SimpleNamespace(
            method=method, path=path, timeout=timeout, body=json.loads(request.data) if request.data else None,
            headers={key.lower(): value for key, value in request.header_items()},
        ))
        answer = self.answers[(method, path)]
        if isinstance(answer, Exception):
            raise answer
        return DesktopFakeResponse(answer) if not isinstance(answer, bytes) else _Raw(answer)


class _Raw(DesktopFakeResponse):
    def __init__(self, body: bytes) -> None:
        self.body = body


def refusal(code: int, body: bytes) -> HTTPError:
    return HTTPError("http://127.0.0.1:8765/x", code, "refused", {}, io.BytesIO(body))  # type: ignore[arg-type]


class AdminClientTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "connection.json"
        self.path.write_text(json.dumps({"version": 1, "url": "http://127.0.0.1:8765", "token": ADMIN_TOKEN}), encoding="utf-8")

    def client(self, answers: dict[tuple[str, str], Any]) -> tuple[AdminClient, AdminOpener]:
        opener = AdminOpener(answers)
        return AdminClient(opener=opener, connection_file=self.path), opener

    def test_each_call_sends_the_admin_token_and_only_a_decision_names_its_channel(self) -> None:
        gate = "/dashboard/api/runs/run_1/gates/plan"
        client, opener = self.client({
            ("GET", "/dashboard/api/runs?state=awaiting_gate"): {"runs": [{"run_id": "run_1"}]},
            ("GET", f"{gate}?offset=5&limit=10000"): {"gate": "plan", "digest": DIGEST, "state": "pending", "subject": "x", "next_offset": None},
            ("POST", gate): {"state": "approved"},
            ("POST", "/dashboard/api/runs/run_1/worktree/remove"): {"removed": True, "path": "work/run_1"},
        })
        self.assertEqual(client.pending(), [{"run_id": "run_1"}])
        self.assertEqual(client.gate_page("run_1", "plan", 5)["digest"], DIGEST)
        self.assertEqual(client.decide("run_1", "plan", "approve", DIGEST, channel="cli"), {"state": "approved"})
        self.assertEqual(client.remove_worktree("run_1"), {"removed": True, "path": "work/run_1"})
        self.assertTrue(all(request.headers["authorization"] == f"Bearer {ADMIN_TOKEN}" for request in opener.requests))
        self.assertEqual([request.headers.get("x-batonworks-channel") for request in opener.requests], [None, None, "cli", None])
        decision = opener.requests[2]
        self.assertEqual((decision.body, decision.headers["content-type"]), ({"action": "approve", "digest": DIGEST}, "application/json"))
        self.assertTrue(all(request.timeout == cli.ADMIN_TIMEOUT_SECONDS for request in opener.requests))

    def test_a_run_id_is_quoted_into_the_path(self) -> None:
        client, opener = self.client({("POST", "/dashboard/api/runs/run%2F..%2Fx/worktree/remove"): {"removed": False, "path": None}})
        client.remove_worktree("run/../x")
        self.assertEqual(len(opener.requests), 1)

    def test_a_refusal_gives_the_services_sentence_or_its_status(self) -> None:
        gate = "/dashboard/api/runs/run_1/gates/plan"
        client, _ = self.client({
            ("POST", gate): refusal(409, b'{"error": "The plan gate was already approved."}'),
            ("GET", "/dashboard/api/runs?state=awaiting_gate"): refusal(401, b"Unauthorized"),
            ("POST", "/dashboard/api/runs/run_1/worktree/remove"): refusal(500, b'["not", "an", "object"]'),
        })
        with self.assertRaisesRegex(CliError, "^The plan gate was already approved.$"):
            client.decide("run_1", "plan", "approve", DIGEST, channel="cli")
        with self.assertRaisesRegex(CliError, r"refused the request \(HTTP 401\)"):
            client.pending()
        with self.assertRaisesRegex(CliError, r"\(HTTP 500\)"):
            client.remove_worktree("run_1")

    def test_a_service_that_is_down_or_answers_badly_is_a_plain_error(self) -> None:
        client, _ = self.client({
            ("GET", "/dashboard/api/runs?state=awaiting_gate"): URLError("connection refused"),
            ("POST", "/dashboard/api/runs/run_1/worktree/remove"): b"<html>not json</html>",
        })
        with self.assertRaisesRegex(CliError, "batonctl start"):
            client.pending()
        with self.assertRaisesRegex(CliError, "did not answer as expected"):
            client.remove_worktree("run_1")

    def test_a_missing_connection_file_says_the_service_is_not_running(self) -> None:
        with self.assertRaisesRegex(CliError, "batonctl start"):
            AdminClient(opener=AdminOpener({}), connection_file=self.path.with_name("absent.json"))

    def test_the_token_is_never_printed_not_on_success_and_not_on_a_failure(self) -> None:
        gate = "/dashboard/api/runs/run_1/gates/plan"
        page = {"gate": "plan", "digest": DIGEST, "state": "pending", "subject": PLAN, "next_offset": None}
        for decision in ({"state": "approved"}, refusal(409, b'{"error": "The plan gate was already approved."}'), URLError("down")):
            with self.subTest(decision=type(decision).__name__):
                client, _ = self.client({("GET", f"{gate}?offset=0&limit=10000"): page, ("POST", gate): decision})
                lines: list[str] = []
                code = cli.main(["approve", "run_1", "plan"], out=lines.append, ask=lambda _: "y", interactive=lambda: True, admin_factory=lambda client=client: client)
                self.assertEqual(code, 0 if isinstance(decision, dict) else 1)
                self.assertTrue(lines)
                self.assertNotIn(ADMIN_TOKEN, "\n".join(lines))
        lines = []
        absent = self.path.with_name("absent.json")
        cli.main(["status"], out=lines.append, admin_factory=lambda: AdminClient(opener=AdminOpener({}), connection_file=absent))
        self.assertNotIn(ADMIN_TOKEN, "\n".join(lines))


class ReadyFlowTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_run_without_a_ready_flow_says_what_to_configure_and_calls_nothing(self) -> None:
        client = cli.McpFlowClient()
        client._client = SimpleNamespace(list_tools=AsyncMock(return_value=SimpleNamespace(tools=[])), call_tool=AsyncMock())
        with self.assertRaisesRegex(CliError, "agents.json"):
            await client.call("flow__start", {"request": "x"})
        client._client.call_tool.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
