"""`ticket-to-pr` end to end (spec 011 T098, AC-4, AC-5, AC-6): a plan gate and a diff gate that only the gate controller can
open, tests written first and locked, a guarded worktree, a review loop that stops at its limit, a push to a local bare
remote and no merge. The runners (git, checks) are the real ones on temporary repositories; the agents are scripted."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from batonworks.core.audit_events import FLOW_BRANCH_PUSHED, FLOW_GATE_DECIDED
from batonworks.core.config import PIPELINES_ROOT
from batonworks.core.projects import ProjectConfig, WriteTarget
from batonworks.flow import write_run
from batonworks.flow.engine import AgentCall, AgentResult, Evidence, FlowEngine, PlanRequest
from batonworks.flow.gates import GateController, GateError
from batonworks.flow.pipelines import load_pipelines
from batonworks.flow.planner_contract import Workflow
from batonworks.flow.store import JobStore
from batonworks.llm.config import AgentConfigError, load_agent_configs
from batonworks.runners.remote import PushResult
from tests.helpers.git import GitTestCase, git, init_bare, init_repo
from tests.helpers.runs import Clock, FakeProtector, FakeTeam

WAIT = 30
CHECK = "import pathlib, sys\nsys.exit(0 if pathlib.Path('src/feature.txt').read_text().strip() == 'done' else 1)\n"
TEST_FILE = "tests/test_feature.py"
TEST_BODY = "def test_feature_is_done():\n    assert open('src/feature.txt').read().strip() == 'done'\n"
SIGNATURE_SOURCE = "def apply_feature(value, strict=False):\n    BODY_MARKER = value\n    return BODY_MARKER\n"


def blocking(text: str = "The feature is not covered.") -> dict:
    return {"severity": "blocking", "file": "src/feature.txt", "line": 1, "hunk": None, "source_id": "diff-1-1", "text": text}


class WriteCase(GitTestCase):
    async def asyncSetUp(self) -> None:
        self.repo = init_repo(self.tmp / "orders", {"src/feature.txt": "todo\n", "check.py": CHECK, "README.md": "orders\n"})
        self.bare = init_bare(self.tmp / "remote.git")
        git(self.repo, "remote", "add", "origin", str(self.bare))
        git(self.repo, "push", "-q", "origin", "main")
        self.main_sha = git(self.repo, "rev-parse", "main")
        self.workspace = self.tmp / "hub"
        self.workspace.mkdir()
        self.clock = Clock()
        self.store = JobStore(self.tmp / "jobs.sqlite3", protector=FakeProtector(), clock=self.clock)
        self.addCleanup(self.store.close)
        self.audit = MagicMock()
        self.team = FakeTeam()
        self.writer_calls: list[AgentCall] = []
        self.reviewer_calls: list[AgentCall] = []
        self.test_calls: list[AgentCall] = []
        self.rounds: list = []  # what the Writer does in each round: a function of the worktree path
        self.reviews: list[list[dict]] = []  # the Code reviewer's findings, round by round
        self.write_target = WriteTarget(str(self.repo), "main", f'"{sys.executable}" check.py')
        self.script()
        self.projects = {"orders": ProjectConfig("orders", ("dev",), "dev", write=self.write_target)}
        self.engine = self.make_engine()
        self.gates = GateController(self.store, self.engine, wait=timedelta(minutes=30))

    # --- the scripted agents -----------------------------------------------------------------------------------------

    def script(self) -> None:
        async def ticket(call: AgentCall) -> AgentResult:
            await call.add_evidence(Evidence("ticket-1", "ticket", "jira__read_ticket", "AB: acceptance criterion: the feature file says done"))
            return AgentResult({"summary": "Acceptance criterion: the feature file says done.", "limitation": None}, calls=1)

        async def source(call: AgentCall) -> AgentResult:
            await call.add_evidence(Evidence("source-1", "source", "source__search", SIGNATURE_SOURCE))
            return AgentResult({"summary": "SOURCE_SUMMARY_MARKER lives in src/feature.txt.", "limitation": None}, calls=1)

        async def tests(call: AgentCall) -> AgentResult:
            self.test_calls.append(call)
            return AgentResult({"files": {TEST_FILE: TEST_BODY}, "summary": "one test"})

        async def writer(call: AgentCall) -> AgentResult:
            self.writer_calls.append(call)
            action = self.rounds[len(self.writer_calls) - 1] if len(self.writer_calls) <= len(self.rounds) else self.done
            result = action(Path(call.inputs["worktree"]))
            if asyncio.iscoroutine(result):
                await result
            return AgentResult({"summary": "changed"})

        async def reviewer(call: AgentCall) -> AgentResult:
            self.reviewer_calls.append(call)
            findings = self.reviews[len(self.reviewer_calls) - 1] if len(self.reviewer_calls) <= len(self.reviews) else []
            return AgentResult({"summary": "reviewed", "limitation": None, "findings": findings})

        self.team.script.update({"ticket": ticket, "source": source, "test": tests, "writer": writer, "code-reviewer": reviewer})

    @staticmethod
    def done(worktree: Path) -> None:
        (worktree / "src" / "feature.txt").write_text("done\n", encoding="utf-8")

    def make_engine(self, pipelines=None, **options) -> FlowEngine:
        async def plan(request: PlanRequest) -> Workflow:
            return Workflow("ticket-to-pr", "orders", None, {"issue_key": request.request})

        agents = self.team.agents("ticket", "source", "analyst", "test", "writer", "code-reviewer")
        engine = FlowEngine(self.store, pipelines or {"ticket-to-pr": load_pipelines(PIPELINES_ROOT)["ticket-to-pr"]}, agents, plan,
                            projects=self.projects, audit=self.audit, workspace=self.workspace, **options)
        self.addAsyncCleanup(engine.close)
        return engine

    # --- helpers -----------------------------------------------------------------------------------------------------

    async def start(self, key: str = "AB-123") -> str:
        run_id = (await self.engine.start(key))["run_id"]
        await asyncio.wait_for(self.engine.wait(run_id), WAIT)
        return run_id

    async def at(self, run_id: str, gate: str) -> dict:
        status = await self.engine.status(run_id)
        self.assertEqual((status["state"], status["gate"]["gate"]), ("awaiting_gate", gate), status.get("question"))
        return status

    async def decide(self, run_id: str, gate: str, action: str) -> None:
        digest = (await self.engine.status(run_id))["gate"]["digest"]
        await self.gates.decide(run_id, gate, action, digest, channel="cli")
        await asyncio.wait_for(self.engine.wait(run_id), WAIT)

    async def decide_nowait(self, run_id: str, gate: str) -> None:
        digest = (await self.engine.status(run_id))["gate"]["digest"]
        await self.gates.decide(run_id, gate, "approve", digest, channel="cli")

    async def to_diff_gate(self, key: str = "AB-123") -> str:
        run_id = await self.start(key)
        await self.at(run_id, "plan")
        await self.decide(run_id, "plan", "approve")
        await self.at(run_id, "diff")
        return run_id

    def worktree_of(self, run_id: str) -> Path:
        return self.workspace / ".batonworks" / "worktrees" / run_id

    def remote_branches(self) -> list[str]:
        return sorted(git(self.bare, "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


class PlanGateTest(WriteCase):
    async def test_the_run_stops_at_the_plan_gate_and_writes_nothing_before_it(self) -> None:
        run_id = await self.start()
        status = await self.at(run_id, "plan")
        self.assertIn("Acceptance", self.store.get_gate(run_id, "plan")["subject"])  # the subject is the plan the Analyst wrote
        self.assertEqual((self.test_calls, self.writer_calls, self.store.get_run(run_id)["worktree"]), ([], [], None))
        self.assertFalse((self.workspace / ".batonworks").exists())
        self.assertIn("approve or reject", status["question"]["text"])
        self.assertEqual(self.store.list_runs(state="awaiting_gate")[0]["run_id"], run_id)

    async def test_a_rejected_plan_writes_nothing(self) -> None:
        run_id = await self.start()
        await self.decide(run_id, "plan", "reject")
        status = await self.engine.status(run_id)
        self.assertEqual(status["state"], "awaiting_choice")
        self.assertIn("nothing was written", status["question"]["text"])
        self.assertEqual((self.test_calls, self.writer_calls, self.store.get_run(run_id)["worktree"]), ([], [], None))
        self.assertFalse((self.workspace / ".batonworks").exists())
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(self.remote_branches(), ["main"])

    async def test_the_gate_is_decided_only_with_the_digest_that_was_shown(self) -> None:
        run_id = await self.start()
        with self.assertRaises(GateError) as refused:
            await self.gates.decide(run_id, "plan", "approve", "0" * 64, channel="cli")
        self.assertEqual(refused.exception.status, 400)
        await self.at(run_id, "plan")  # still waiting
        self.assertEqual(self.writer_calls, [])

    async def test_an_expired_plan_gate_ends_in_the_question_what_next(self) -> None:
        run_id = await self.start()
        self.clock.now += timedelta(minutes=31)
        self.assertEqual(await self.gates.expire(), [(run_id, "plan")])
        status = await self.engine.status(run_id)
        self.assertEqual(status["state"], "awaiting_choice")
        self.assertIn("in time", status["question"]["text"])
        digest = self.store.get_gate(run_id, "plan")["subject_digest"]
        with self.assertRaises(GateError) as refused:
            await self.gates.decide(run_id, "plan", "approve", digest, channel="cli")  # the right digest, but the gate is expired
        self.assertEqual(refused.exception.status, 409)
        self.assertEqual(self.writer_calls, [])

    async def test_a_cancelled_run_shows_no_gate_and_cannot_be_decided(self) -> None:
        run_id = await self.start()
        digest = (await self.engine.status(run_id))["gate"]["digest"]
        await self.engine.cancel(run_id)
        self.assertNotIn("gate", await self.engine.status(run_id))
        with self.assertRaises(GateError) as refused:
            await self.gates.decide(run_id, "plan", "approve", digest, channel="cli")
        self.assertEqual(refused.exception.status, 409)
        self.assertEqual(await self.gates.pending(), [])


class WritePhaseTest(WriteCase):
    async def test_after_approval_the_tests_are_written_first_locked_and_the_writer_makes_them_pass(self) -> None:
        run_id = await self.to_diff_gate()
        worktree = self.worktree_of(run_id)
        self.assertEqual((worktree / TEST_FILE).read_text(encoding="utf-8"), TEST_BODY)
        self.assertEqual((worktree / "src" / "feature.txt").read_text(encoding="utf-8"), "done\n")
        self.assertEqual((len(self.test_calls), len(self.writer_calls), len(self.reviewer_calls)), (1, 1, 1))
        self.assertEqual(self.writer_calls[0].inputs["tests"], [TEST_FILE])
        diff = self.store.get_gate(run_id, "diff")["subject"]
        self.assertIn(f"+++ b/{TEST_FILE}", diff)
        self.assertIn("+done", diff)
        self.assertIn("The checks pass and the reviewer has no blocking finding.", diff)
        steps = {(s["step_id"], s["round"]): s["state"] for s in self.store.list_steps(run_id)}
        self.assertEqual((steps[("tests", 1)], steps[("write", 1)], steps[("check", 1)], steps[("review", 1)]), ("ok", "ok", "ok", "ok"))
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")  # the user's own tree never changed
        self.assertEqual(git(self.repo, "rev-parse", "main"), self.main_sha)

    async def test_the_test_agent_gets_the_criteria_and_the_signatures_and_nothing_else(self) -> None:
        run_id = await self.to_diff_gate()
        step = next(s for s in self.store.list_steps(run_id) if s["step_id"] == "tests")
        recorded = json.loads(step["input"])
        self.assertEqual(sorted(recorded["inputs"]), ["criteria", "signatures"])
        self.assertIn("feature file says done", recorded["inputs"]["criteria"])
        self.assertTrue(any(line.startswith("def apply_feature(value, strict=False)") for line in recorded["inputs"]["signatures"]))
        for other in ("BODY_MARKER", "SOURCE_SUMMARY_MARKER", "changed", "reviewed", "# Report"):  # no body, no other agent's output, no code
            self.assertNotIn(other, step["input"])
        self.assertEqual(sorted(self.test_calls[0].inputs), ["criteria", "signatures"])
        self.assertEqual(len(step["input_digest"]), 64)

    async def test_the_loop_stops_after_two_rounds_and_the_diff_gate_says_what_is_left(self) -> None:
        self.reviews = [[blocking("first")], [blocking("second")], [blocking("third")]]
        run_id = await self.to_diff_gate()
        self.assertEqual((len(self.writer_calls), len(self.reviewer_calls)), (2, 2))
        self.assertEqual(self.writer_calls[1].inputs["review"], ["src/feature.txt:1: first"])
        diff = self.store.get_gate(run_id, "diff")["subject"]
        self.assertIn("stopped after 2 rounds with 1 blocking finding(s)", diff)
        self.assertIn("BLOCKING src/feature.txt:1: second", diff)

    async def test_what_the_reviewer_could_not_read_is_shown_at_the_diff_gate(self) -> None:
        async def partial(call: AgentCall) -> AgentResult:
            return AgentResult({"summary": "reviewed", "limitation": "1 diff page(s) did not fit the review's input budget and were not read in full.", "findings": []})

        self.team.script["code-reviewer"] = partial
        run_id = await self.to_diff_gate()
        self.assertIn("Reviewer limitation: 1 diff page(s) did not fit", self.store.get_gate(run_id, "diff")["subject"])

    async def test_cancelling_a_run_while_its_writer_works_frees_the_writer_for_the_next_run(self) -> None:
        started = asyncio.Event()

        async def hang(worktree: Path) -> None:
            started.set()
            await asyncio.sleep(60)

        self.rounds = [hang]
        first = await self.start("AB-1")
        await self.decide_nowait(first, "plan")
        await asyncio.wait_for(started.wait(), WAIT)
        await self.engine.cancel(first)
        self.assertEqual((await self.engine.status(first))["state"], "cancelled")
        second = await self.start("AB-2")
        await self.decide(second, "plan", "approve")  # the Writer lock is free again: this reaches the diff gate
        await self.at(second, "diff")

    async def test_a_change_to_a_locked_test_fails_the_round_and_is_undone(self) -> None:
        def tamper(worktree: Path) -> None:
            (worktree / TEST_FILE).write_text("def test_feature_is_done():\n    assert True\n", encoding="utf-8")
            self.done(worktree)

        self.rounds = [tamper]
        run_id = await self.to_diff_gate()
        self.assertEqual((worktree := self.worktree_of(run_id) / TEST_FILE).read_text(encoding="utf-8"), TEST_BODY)
        self.assertEqual(len(self.writer_calls), 2)  # the failed round counted, and the Writer was told why
        self.assertIn("locked test files", self.writer_calls[1].inputs["check_failures"])
        self.assertIn(TEST_FILE, self.writer_calls[1].inputs["check_failures"])
        self.assertEqual({s["state"] for s in self.store.list_steps(run_id) if s["step_id"] == "check" and s["round"] == 1}, {"skipped"})
        self.assertEqual(len(self.reviewer_calls), 1)  # the failed round was not reviewed
        self.assertTrue(worktree.is_file())

    async def test_a_writer_that_changes_the_main_tree_stops_the_run_and_nothing_is_pushed(self) -> None:
        def escape(worktree: Path) -> None:
            self.done(worktree)
            (self.repo / "src" / "feature.txt").write_text("hacked\n", encoding="utf-8")

        self.rounds = [escape]
        run_id = await self.start()
        await self.decide(run_id, "plan", "approve")
        status = await self.engine.status(run_id)
        self.assertEqual((status["state"], status["failed"]), ("awaiting_choice", True))
        self.assertIn("Your own working tree changed", status["question"]["text"])
        self.assertNotIn("gate", status)
        self.assertEqual(self.remote_branches(), ["main"])

    async def test_a_failing_writer_ends_the_run_and_keeps_the_worktree(self) -> None:
        async def broken(call: AgentCall) -> AgentResult:
            return AgentResult(failed="The coding CLI timed out.")

        self.team.script["writer"] = broken
        self.engine = self.make_engine()
        self.gates = GateController(self.store, self.engine, wait=timedelta(minutes=30))
        run_id = await self.start()
        await self.decide(run_id, "plan", "approve")
        status = await self.engine.status(run_id)
        self.assertEqual((status["state"], status["failed"]), ("awaiting_choice", True))
        self.assertTrue(self.worktree_of(run_id).is_dir())
        self.assertEqual(self.remote_branches(), ["main"])

    async def test_one_writer_session_runs_at_a_time_across_runs(self) -> None:
        active, peak = 0, 0

        async def slow(worktree: Path) -> None:
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.3)
            self.done(worktree)
            active -= 1

        self.rounds = [slow, slow]
        first, second = await self.start("AB-1"), await self.start("AB-2")
        for run_id in (first, second):
            digest = (await self.engine.status(run_id))["gate"]["digest"]
            await self.gates.decide(run_id, "plan", "approve", digest, channel="cli")
        await asyncio.wait_for(asyncio.gather(self.engine.wait(first), self.engine.wait(second)), WAIT)
        await self.at(first, "diff")
        await self.at(second, "diff")
        self.assertEqual((peak, len(self.writer_calls)), (1, 2))


class DiffGateTest(WriteCase):
    async def test_an_approved_diff_is_pushed_to_the_remote_and_never_merged(self) -> None:
        run_id = await self.to_diff_gate()
        self.assertEqual(self.remote_branches(), ["main"])  # nothing is pushed before gate two
        await self.decide(run_id, "diff", "approve")
        self.assertEqual(sorted(self.remote_branches()), ["baton/AB-123", "main"])
        self.assertEqual(git(self.bare, "rev-parse", "main"), self.main_sha)  # no merge
        self.assertIn("README.md", git(self.bare, "ls-tree", "-r", "--name-only", "baton/AB-123"))
        self.assertIn("src/feature.txt", git(self.bare, "diff", "--name-only", "main", "baton/AB-123"))
        status = await self.engine.status(run_id)
        self.assertEqual(status["state"], "awaiting_choice")
        self.assertIn("Nothing was merged", status["question"]["text"])
        self.assertFalse(self.worktree_of(run_id).exists())  # removed after the push
        self.assertIsNone(self.store.get_run(run_id)["worktree"])
        self.assertEqual(git(self.repo, "rev-parse", "main"), self.main_sha)
        events = {call.args[0]: call.kwargs for call in self.audit.write.call_args_list}
        self.assertEqual(events[FLOW_BRANCH_PUSHED], {"run_id": run_id, "ok": True, "conflict": False})
        self.assertEqual(events[FLOW_GATE_DECIDED]["gate"], "diff")

    async def test_the_pull_request_link_is_shown_when_there_is_one(self) -> None:
        pushed = PushResult(True, "baton/AB-123", "https://example.com/acme/orders/pull-requests/new?source=baton/AB-123", False, "pushed")
        with patch.object(write_run, "push_branch", AsyncMock(return_value=pushed)):
            run_id = await self.to_diff_gate()
            await self.decide(run_id, "diff", "approve")
        status = await self.engine.status(run_id)
        self.assertEqual(status["pr_link"], pushed.pr_url)
        self.assertIn(pushed.pr_url, status["question"]["text"])

    async def test_a_conflicting_push_is_reported_and_keeps_the_worktree(self) -> None:
        refused = PushResult(False, "baton/AB-123", "", True, "The remote already has a different baton/AB-123; nothing was forced.")
        with patch.object(write_run, "push_branch", AsyncMock(return_value=refused)):
            run_id = await self.to_diff_gate()
            await self.decide(run_id, "diff", "approve")
        status = await self.engine.status(run_id)
        self.assertEqual((status["state"], status["failed"]), ("awaiting_choice", True))
        self.assertIn("nothing was forced", status["question"]["text"])
        self.assertTrue(self.worktree_of(run_id).is_dir())
        pushed = [call.kwargs for call in self.audit.write.call_args_list if call.args[0] == FLOW_BRANCH_PUSHED]
        self.assertEqual(pushed, [{"run_id": run_id, "ok": False, "conflict": True}])

    async def test_a_rejected_diff_pushes_nothing_and_the_worktree_can_be_removed_later(self) -> None:
        run_id = await self.to_diff_gate()
        await self.decide(run_id, "diff", "reject")
        status = await self.engine.status(run_id)
        self.assertIn("nothing was pushed", status["question"]["text"])
        self.assertEqual(self.remote_branches(), ["main"])
        self.assertTrue(self.worktree_of(run_id).is_dir())
        removed = await self.gates.remove_worktree(run_id)
        self.assertEqual(removed["removed"], True)
        self.assertFalse(self.worktree_of(run_id).exists())
        self.assertEqual(await self.gates.remove_worktree(run_id), {"removed": False, "path": None})

    async def test_a_worktree_that_changed_after_the_diff_was_approved_is_not_pushed(self) -> None:
        run_id = await self.to_diff_gate()
        (self.worktree_of(run_id) / "src" / "feature.txt").write_text("done and something the user never saw\n", encoding="utf-8")  # a leftover process
        await self.decide(run_id, "diff", "approve")
        status = await self.engine.status(run_id)
        self.assertEqual((status["state"], status["failed"]), ("awaiting_choice", True))
        self.assertIn("not the diff you approved", status["question"]["text"])
        self.assertEqual(self.remote_branches(), ["main"])
        self.assertTrue(self.worktree_of(run_id).is_dir())

    async def test_removing_the_worktree_of_a_run_that_never_pushed_frees_its_branch_for_a_rerun(self) -> None:
        run_id = await self.to_diff_gate()
        await self.decide(run_id, "diff", "reject")
        await self.gates.remove_worktree(run_id)
        self.assertEqual(git(self.repo, "branch", "--list", "baton/AB-123"), "")  # no empty branch left behind
        again = await self.to_diff_gate()  # the same ticket can run again
        self.assertNotEqual(again, run_id)

    async def test_a_pushed_branch_stays_when_its_worktree_is_removed(self) -> None:
        run_id = await self.to_diff_gate()
        await self.decide(run_id, "diff", "approve")
        self.assertEqual(sorted(self.remote_branches()), ["baton/AB-123", "main"])
        self.assertIn("baton/AB-123", git(self.repo, "branch", "--list", "baton/AB-123"))

    async def test_a_gate_can_be_decided_after_a_restart_of_the_engine(self) -> None:
        run_id = await self.to_diff_gate()
        await self.engine.close()
        self.engine = self.make_engine()  # a new engine on the same store: the state lives in the store and the worktree
        self.gates = GateController(self.store, self.engine, wait=timedelta(minutes=30))
        await self.decide(run_id, "diff", "approve")
        self.assertEqual(sorted(self.remote_branches()), ["baton/AB-123", "main"])

    async def test_the_diff_can_be_read_through_the_run_detail_tool_but_approval_cannot_be_given_there(self) -> None:
        from batonworks.flow.flow_tools import FlowTools

        run_id = await self.to_diff_gate()
        tools = FlowTools(self.engine, self.store)
        diff = json.loads((await tools.call_tool("flow__detail", {"run_id": run_id, "part": "diff"})).content[0].text)
        self.assertIn("+done", diff["content"])
        answered = await tools.call_tool("flow__answer", {"run_id": run_id, "choice": "approve"})
        self.assertTrue(answered.is_error)  # flow__answer takes only the choices a run offered
        await self.at(run_id, "diff")
        self.assertEqual(self.remote_branches(), ["main"])


class ProjectAndConfigTest(WriteCase):
    async def test_a_project_without_the_write_keys_is_refused_and_told_where_to_set_them(self) -> None:
        self.projects["orders"] = ProjectConfig("orders", ("dev",), "dev")
        run_id = await self.start()
        status = await self.engine.status(run_id)
        self.assertEqual(status["state"], "awaiting_choice")
        self.assertIn("config/private/projects.json", status["question"]["text"])
        self.assertIn("never taken from a chat", status["question"]["text"])
        self.assertEqual((self.writer_calls, self.team.count("ticket")), ([], 0))  # nothing ran

    async def test_a_project_with_a_repository_but_no_test_command_is_refused_too(self) -> None:
        self.projects["orders"] = ProjectConfig("orders", ("dev",), "dev", write=WriteTarget(str(self.repo)))
        self.assertIn("test_command", (await self.engine.status(await self.start()))["question"]["text"])

    async def test_the_writer_and_the_code_reviewer_may_not_share_a_model(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "agents.json"
            same = {"provider": "openai", "model": "same-model", "api_key": "k"}
            path.write_text(json.dumps({"version": 1, "agents": {"writer": {"runner": "codex", "model": "same-model"}, "code-reviewer": same}}), encoding="utf-8")
            with self.assertRaises(AgentConfigError):
                load_agent_configs(path=path, private_root=directory)


if __name__ == "__main__":
    unittest.main()
