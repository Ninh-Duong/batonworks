"""The write phase of a `ticket-to-pr` run (spec 011 FR-012, FR-034, FR-042, FR-043, FR-047, FR-051, FR-052).

After the read phase the run stops at the **plan gate**; only the user opens it (batonworks Status or `baton`, never an MCP
tool). On approval the engine makes an isolated worktree, has the Test agent write the tests from the criteria and the public
signatures alone, locks them, then repeats Writer, guard, checks and Code reviewer for at most `review_rounds` rounds. The
run then stops at the **diff gate**. On approval the branch is committed and pushed (the one write to an outside system) and
the pull request link is shown; nothing is ever merged. A rejected gate writes nothing more, and a run that is waiting at a
gate costs no budget and holds no active slot.

Two variations of the same run. With the run input `mode` set to `tests-only` (the choice "write test cases only") the phase
ends after the Test agent: no Writer, no review and no checks (the tests are expected to fail until the code exists), and the
diff gate shows only the new test files. A repository without the remote that `push_branch` uses is told at the diff gate:
approving then commits the branch in the repository and pushes nothing.

`WriteMixin` gives `FlowEngine` these steps; it relies on the engine's store, projects, audit, `_run_step`, `_ask_choice`,
`_set_state` and `_spawn`.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.audit_events import FLOW_BRANCH_PUSHED, FLOW_GATE_DECIDED, FLOW_WORKTREE_GUARD
from ..runners.checks import run_checks
from ..runners.remote import DEFAULT_REMOTE, has_remote, push_branch
from ..runners.worktree import GuardReport, Worktree, WorktreeError, split_diff
from .common import store_call
from .planner_contract import Workflow

WRITE_PHASE_AGENTS = ("test", "writer", "code-reviewer")
TESTS_ONLY = "tests-only"  # the value of the run input `mode` that the choice "write-tests" sets
MAX_NOTE_CHARS = 3000
_NOT_APPROVED = {
    "plan": "The plan was not approved, so nothing was written.",
    "diff": "The diff was not approved, so nothing was pushed. The worktree stays until you remove it with `baton worktree remove`.",
}
_TESTS_ONLY_PLAN = ("Tests only: approving this plan has the Test agent write test files from it. The Writer does not run "
                    "and no code changes.")
_TESTS_ONLY_DIFF = ("Tests only: the Writer, the review and the checks did not run, because the tests are expected to fail "
                    "until the code exists.")
_NO_REMOTE = (f"No `{DEFAULT_REMOTE}` remote: approving commits the branch in your repository but does not push it, "
              "and no pull request link is made.")


def is_tests_only(workflow: Workflow) -> bool:
    """True for a run that writes the tests and nothing else (`mode` is `tests-only`)."""
    return workflow.value("mode") == TESTS_ONLY


@dataclass
class _Outcome:
    """What the Writer rounds left for the diff gate: why to stop (or ""), notes that must outlive their round, and the
    summary of the last round."""
    stop: str = ""
    notes: list[str] = field(default_factory=list)
    summary: list[str] = field(default_factory=list)


class WriteMixin:
    """Methods of `FlowEngine` for the runs that write."""

    # --- before the run: what a write run needs ---------------------------------------------------------------------

    def _write_problem(self, workflow: Any) -> str | None:
        """Why this project cannot take a code change, or None. The keys come only from the private project file."""
        project = (self.projects or {}).get(workflow.project or "")
        target = project.write if project else None
        if target is None or not target.test_command:
            return (f"Project {workflow.project} is not set up for code changes. Add `repo` and `test_command` for it in "
                    "config/private/projects.json, then start again. They are never taken from a chat.")
        return None

    # --- the gates --------------------------------------------------------------------------------------------------

    async def _open_gate(self, ctx: Any, gate: str, subject: str, text: str) -> None:
        """Stop the run at a gate until the user decides; the subject is what they read (the plan or the diff)."""
        await store_call(self.store.create_gate, ctx.run_id, gate, subject)
        marks = {"partial": True} if ctx.progress.partial else {}  # a budget that ran out stays on the run until it ends
        await self._set_state(ctx.run_id, "awaiting_gate", question={"text": text, "gate": gate}, **marks)

    async def _open_plan_gate(self, ctx: Any, plan: str) -> None:
        """Gate 1: the plan the Analyst wrote; a tests-only run says that approving writes tests and nothing else."""
        text = "Read it in batonworks Status or with `baton`, then approve or reject it."
        if is_tests_only(ctx.workflow):
            return await self._open_gate(ctx, "plan", f"{_TESTS_ONLY_PLAN}\n\n{plan}",
                                         f"The plan is ready, for tests only. {text} Approving has only the Test agent write test files.")
        await self._open_gate(ctx, "plan", plan, f"The plan is ready. {text}")

    async def _ask_stop(self, run_id: str, text: str, *, failed: bool = False) -> None:
        """Ask "what next" with only `stop`; a run that ran out of budget in the write phase stays marked partial."""
        partial = bool((await store_call(self.store.get_run, run_id))["partial"]) and not failed
        await self._ask_choice(run_id, text, ("stop",), partial=partial, failed=failed)

    async def gate_decided(self, run_id: str, gate: str, approved: bool) -> None:
        """The user decided a gate (called by `GateController`): go on, or ask what next."""
        if (await store_call(self.store.get_run, run_id))["state"] != "awaiting_gate":
            return
        if self.audit is not None:
            self.audit.write(FLOW_GATE_DECIDED, run_id=run_id, gate=gate, approved=approved)
        if not approved:
            return await self._ask_stop(run_id, f"{_NOT_APPROVED[gate]} What would you like to do next?")
        await self._set_state(run_id, "running")
        self._spawn(run_id, self._run_write if gate == "plan" else self._publish)

    async def gate_expired(self, run_id: str, gate: str) -> None:
        if (await store_call(self.store.get_run, run_id))["state"] == "awaiting_gate":
            await self._ask_stop(run_id, f"Nobody decided the {gate} gate in time, so the run stopped. What would you like to do next?")

    async def remove_worktree(self, run_id: str) -> dict[str, Any]:
        """Remove the worktree of a run (`baton worktree remove`); the pushed branch stays."""
        run = await store_call(self.store.get_run, run_id)
        if run["state"] == "running":
            raise ValueError("The run is still working.")
        if not run["worktree"]:
            return {"removed": False, "path": None}
        worktree = await self._reopen(run)
        steps = _write_steps(self.pipelines[run["pipeline"]])
        pushed = any(s["step_id"] == steps["publish"].id and s["state"] == "ok" for s in await store_call(self.store.list_steps, run_id))
        await worktree.remove(delete_branch=not pushed)  # an empty branch of a run that never pushed would block the next run of that ticket
        await store_call(self.store.set_run_worktree, run_id, None)
        return {"removed": True, "path": run["worktree"]}

    # --- after the plan gate ----------------------------------------------------------------------------------------

    async def _run_write(self, run_id: str) -> None:
        ctx = await self._context(run_id)
        target = self.projects[ctx.run["project"]].write
        steps = _write_steps(ctx.pipeline)
        key = ctx.workflow.value("issue_key") or run_id
        try:
            worktree = await Worktree.create(Path(target.repo), self._worktree_root(), run_id, key, target.base_branch)
        except WorktreeError as problem:
            return await self._ask_stop(run_id, f"The isolated copy for the change could not be made: {problem}", failed=True)
        await store_call(self.store.set_run_worktree, run_id, self._relative(worktree.path))
        await store_call(self.store.save_step, run_id, steps["worktree"].id, agent="worktree", state="ok",
                         output={"branch": worktree.branch, "base": worktree.base})  # the base commit, so the diff stays put if main moves
        # The tests come first, from the criteria and the signatures alone, and are locked before the Writer starts.
        written = await self._run_step(ctx, steps["test"])
        if written is None or written.failed:
            ctx.progress.failed = True
            return await self._conclude(ctx)
        try:
            worktree.lock(await worktree.write_files(written.output["files"]))
        except WorktreeError as problem:
            return await self._ask_stop(run_id, f"The tests could not be placed in the worktree: {problem}", failed=True)
        outcome = await self._write_outcome(ctx, steps, worktree, target, sorted(written.output["files"]))
        if outcome.stop:
            return await self._ask_stop(run_id, outcome.stop, failed=True)
        await self._open_diff_gate(ctx, steps, worktree, outcome)

    async def _write_outcome(self, ctx: Any, steps: dict[str, Any], worktree: Worktree, target: Any, locked: list[str]) -> _Outcome:
        """After the tests: the Writer rounds, or nothing more when the run is tests only."""
        if is_tests_only(ctx.workflow):
            return _Outcome(summary=[_TESTS_ONLY_DIFF])
        commands = {"test": target.test_command, **({"lint": target.lint_command} if target.lint_command else {})}
        return await self._write_rounds(ctx, steps, worktree, ctx.run["report"] or "", locked, commands)

    async def _open_diff_gate(self, ctx: Any, steps: dict[str, Any], worktree: Worktree, outcome: _Outcome) -> None:
        """Gate 2: the notes, the last round's summary, then the diff itself, and what approving will do about the remote."""
        tests_only = is_tests_only(ctx.workflow)
        diff = await worktree.diff()
        if not diff.strip():
            nothing = "The Test agent wrote no test file" if tests_only else "The Writer made no change"
            return await self._ask_stop(ctx.run_id, f"{nothing}, so there is no diff to approve. What would you like to do next?", failed=True)
        remote = await has_remote(worktree.path)  # what the user sees here is what approving does: the answer is stored with the diff
        await store_call(self.store.save_step, ctx.run_id, steps["publish"].id, agent="remote", state="queued",
                         output={"diff_sha": hashlib.sha256(diff.encode("utf-8")).hexdigest(), "remote": remote})
        lines = [*outcome.notes, *outcome.summary, *([] if remote else [_NO_REMOTE])]
        await self._open_gate(ctx, "diff", "\n".join([*lines, "", diff]), _diff_gate_text(tests_only, remote))

    async def _write_rounds(self, ctx: Any, steps: dict[str, Any], worktree: Worktree, plan: str, locked: list[str], commands: dict[str, str]) -> _Outcome:
        """Writer, guard, checks and Code reviewer, at most `review_rounds` times; returns what the diff gate shows, or why to stop."""
        limit = max(1, ctx.pipeline.budget.review_rounds)
        feedback: list[str] = []
        failures = ""
        outcome = _Outcome()
        for round_number in range(1, limit + 1):
            if ctx.budget.exceeded:
                ctx.progress.partial, ctx.progress.budget_kind = True, ctx.budget.exceeded  # the mark a read phase that ran out gets
                outcome.summary.append(f"The {ctx.budget.exceeded} budget ran out before round {round_number}.")
                break
            ctx.budget.pause()  # waiting for the one Writer session is not this run's time
            async with self._writer_lock:
                ctx.budget.start()
                wrote = await self._run_step(ctx, steps["write"], round_number, extra={
                    "worktree": str(worktree.path), "plan": plan, "tests": locked, "review": feedback, "check_failures": failures, "round": round_number,
                })
            if wrote is None or wrote.failed:
                return _Outcome(stop="The Writer could not finish its work. The worktree stays for you to look at. What would you like to do next?")
            stop, reverted = await self._guard_round(ctx, worktree, round_number)
            if stop:
                return _Outcome(stop=stop)
            if reverted:  # a changed locked test fails the round
                failures = "You changed locked test files, which were restored: " + ", ".join(reverted) + ". The tests are the specification: do not edit them."
                feedback = []
                outcome.notes.append(f"Round {round_number}: the Writer changed locked tests ({len(reverted)}); they were restored and the round failed.")
                await store_call(self.store.save_step, ctx.run_id, steps["check"].id, agent="checks", state="skipped", round=round_number,
                                 output={"reverted": list(reverted)})
                continue
            results, results_text, reviewed = await self._check_and_review(ctx, steps, worktree, plan, commands, round_number)
            if reviewed is None or reviewed.failed:
                return _Outcome(stop="The Code reviewer could not review the change, so the run stopped. The worktree stays. What would you like to do next?")
            checks_ok = all(item.ok for item in results)
            blocking = [item for item in reviewed.output.get("findings", []) if item["severity"] == "blocking"]
            outcome.summary = _round_summary(round_number, limit, results, reviewed.output)
            if checks_ok and not blocking:
                outcome.summary.append("The checks pass and the reviewer has no blocking finding.")
                break
            feedback = [f"{item['file']}:{item.get('line') or item.get('hunk')}: {item['text']}" for item in blocking]
            failures = "" if checks_ok else results_text
            if round_number == limit:
                outcome.summary.append(f"The loop stopped after {limit} rounds with {len(blocking)} blocking finding(s) and "
                                       f"{'passing' if checks_ok else 'failing'} checks: you decide.")
                outcome.summary.extend(f"- BLOCKING {line}" for line in feedback)
        return outcome

    async def _guard_round(self, ctx: Any, worktree: Worktree, round_number: int) -> tuple[str, tuple[str, ...]]:
        """Check the worktree after a Writer round: the reason to stop (or ""), and the locked files that were restored."""
        guard = await worktree.guard()
        self._audit_guard(ctx.run_id, round_number, guard)
        if guard.escaped:
            return "The Writer changed something outside its isolated copy, so the run stopped. Nothing was pushed.", ()
        if guard.main_changed:
            return ("Your own working tree changed while the Writer ran (the Writer, or you), so the run stopped to be safe. "
                    "Nothing was pushed. The worktree stays; start again when your tree is quiet."), ()
        return "", guard.reverted

    def _audit_guard(self, run_id: str, round_number: int, guard: GuardReport) -> None:
        """Audit what a guard check found: a count and two yes/no answers, never a path or a file name. A clean check writes nothing."""
        if self.audit is not None and not guard.ok:
            self.audit.write(FLOW_WORKTREE_GUARD, logging.WARNING, run_id=run_id, round=round_number, reverted=len(guard.reverted),
                             escaped=bool(guard.escaped), main_changed=guard.main_changed)

    async def _check_and_review(self, ctx: Any, steps: dict[str, Any], worktree: Worktree, plan: str, commands: dict[str, str], round_number: int) -> tuple[list[Any], str, Any]:
        """The project's own checks, then the Code reviewer on the diff, the plan and the check results; both are stored as steps."""
        results = await run_checks(worktree.path, commands, timeout=max(1.0, ctx.budget.remaining_seconds))
        await store_call(self.store.save_step, ctx.run_id, steps["check"].id, agent="checks", state="ok" if all(item.ok for item in results) else "failed",
                         round=round_number, output={"results": [{"name": item.name, "ok": item.ok, "exit_code": item.exit_code, "timed_out": item.timed_out,
                                                                  "tail": item.output_tail} for item in results]})
        text = _results_text(results)
        pages = [{"source_id": f"diff-{round_number}-{number}", "tool": "git diff", "text": part} for number, part in enumerate(split_diff(await worktree.diff()), 1)]
        return results, text, await self._run_step(ctx, steps["review"], round_number, extra={"diff": pages, "plan": plan, "test-results": text})

    # --- after the diff gate ----------------------------------------------------------------------------------------

    async def _publish(self, run_id: str) -> None:
        """Commit the approved diff, then push the branch and show the pull request link (or keep the branch local when the
        diff gate said there is no remote), and remove the worktree. Never merges."""
        run = await store_call(self.store.get_run, run_id)
        steps = _write_steps(self.pipelines[run["pipeline"]])
        worktree = await self._reopen(run)
        workflow = Workflow.from_json(run["workflow"] or {})
        queued = next((s["output"] for s in await store_call(self.store.list_steps, run_id)
                       if s["step_id"] == steps["publish"].id and s["output"]), {})
        if problem := await self._commit_approved(run_id, steps, worktree, workflow, queued.get("diff_sha")):
            return await self._ask_stop(run_id, problem, failed=True)
        if queued.get("remote", True):  # a run that was queued before the remote was checked pushes, as it always did
            await self._push(run_id, steps, worktree, is_tests_only(workflow))
        else:
            await self._keep_local(run_id, steps, worktree)

    async def _commit_approved(self, run_id: str, steps: dict[str, Any], worktree: Worktree, workflow: Workflow, approved: str | None) -> str | None:
        """Commit the worktree when it still holds exactly the approved diff; else the sentence that says why not."""
        try:
            worktree.lock(await self._locked_paths(run_id, steps))  # a reopened worktree locks nothing until told: the tests must reach the commit
            await worktree.snapshot()
            guard = await worktree.guard()  # staging follows links: look before anything is staged
            self._audit_guard(run_id, 0, guard)
            if not guard.ok or hashlib.sha256((await worktree.diff()).encode("utf-8")).hexdigest() != approved:
                return ("The worktree is not the diff you approved (it changed while the gate waited), so nothing was pushed. "
                        "The worktree stays. What would you like to do next?")
            await worktree.commit(_commit_message(workflow.value("issue_key") or run_id, run_id, is_tests_only(workflow)))
        except WorktreeError as problem:
            return f"The change could not be committed: {problem}"
        return None

    async def _push(self, run_id: str, steps: dict[str, Any], worktree: Worktree, tests_only: bool) -> None:
        """The one write to an outside system: push the committed branch (never forced), audit it, show the link."""
        result = await push_branch(worktree.path, worktree.branch)
        if self.audit is not None:
            self.audit.write(FLOW_BRANCH_PUSHED, run_id=run_id, ok=result.ok, conflict=result.conflict)
        await store_call(self.store.save_step, run_id, steps["publish"].id, agent="remote", state="ok" if result.ok else "failed",
                         output={"ok": result.ok, "conflict": result.conflict, "message": result.message})
        if not result.ok:
            return await self._ask_stop(run_id, f"The branch was not pushed: {result.message} The worktree stays. What would you like to do next?", failed=True)
        if result.pr_url:
            await store_call(self.store.set_run_pr_link, run_id, result.pr_url)
        await worktree.remove()
        await store_call(self.store.set_run_worktree, run_id, None)
        link = f"Open the pull request: {result.pr_url}" if result.pr_url else "Create the pull request in your Git host: no link could be built."
        pushed = "The branch was pushed with the tests only (no code change)." if tests_only else "The branch was pushed."
        await self._ask_stop(run_id, f"{pushed} {link} Nothing was merged. What would you like to do next?")

    async def _keep_local(self, run_id: str, steps: dict[str, Any], worktree: Worktree) -> None:
        """No remote to push to: the branch stays committed in the repository (its worktree is removed so the user can
        check it out), nothing is pushed or audited as a push, and there is no pull request link."""
        await store_call(self.store.save_step, run_id, steps["publish"].id, agent="remote", state="skipped",
                         output={"pushed": False, "reason": f"no {DEFAULT_REMOTE} remote"})
        await worktree.remove()
        await store_call(self.store.set_run_worktree, run_id, None)
        await self._ask_stop(run_id, f"The branch {worktree.branch} is committed in your repository. Nothing was pushed because it has no "
                                     f"`{DEFAULT_REMOTE}` remote, so there is no pull request link. Nothing was merged. What would you like to do next?")

    # --- helpers ----------------------------------------------------------------------------------------------------

    async def _locked_paths(self, run_id: str, steps: dict[str, Any]) -> list[str]:
        """The test files the Test agent wrote, as its step stored them."""
        return next((sorted(s["output"]["files"]) for s in await store_call(self.store.list_steps, run_id) if s["step_id"] == steps["test"].id and s["output"]), [])

    def _worktree_root(self) -> Path:
        return Path(self.workspace) / ".batonworks" / "worktrees"

    def _relative(self, path: Path) -> str:
        try:
            return path.relative_to(self.workspace).as_posix()
        except ValueError:
            return path.as_posix()

    async def _reopen(self, run: dict[str, Any]) -> Worktree:
        """The worktree of a stored run, also after a restart: the repository comes from the project, the branch from its step."""
        target = self.projects[run["project"]].write
        steps = _write_steps(self.pipelines[run["pipeline"]])
        saved = next((s for s in await store_call(self.store.list_steps, run["run_id"]) if s["step_id"] == steps["worktree"].id), None)
        if saved is None or not saved["output"]:
            raise ValueError("The run has no worktree.")
        return Worktree.open(Path(target.repo), self._worktree_root() / run["run_id"], saved["output"]["branch"], saved["output"]["base"])


def _write_steps(pipeline: Any) -> dict[str, Any]:
    """The steps of the write phase by kind (the pipeline parser guarantees each exists once)."""
    pick = lambda **kind: next(s for s in pipeline.steps if all(getattr(s, key) == value for key, value in kind.items()))  # noqa: E731
    return {"worktree": pick(runner="worktree"), "test": pick(agent="test"), "write": pick(agent="writer"), "check": pick(runner="checks"),
            "review": pick(agent="code-reviewer"), "publish": pick(runner="remote")}


def _diff_gate_text(tests_only: bool, remote: bool) -> str:
    """The question at gate 2: what is ready, and what approving does (push, or only commit when there is no remote)."""
    ready = "The tests are ready" if tests_only else "The change is ready"
    after = ("Approving pushes the branch and shows a pull request link" if remote
             else f"There is no `{DEFAULT_REMOTE}` remote, so approving commits the branch in your repository and pushes nothing")
    return f"{ready}. Read the diff in batonworks Status or with `baton`, then approve or reject it. {after}; nothing is merged."


def _commit_message(issue: str, run_id: str, tests_only: bool) -> str:
    what = "add the approved tests" if tests_only else "implement the approved plan"
    return f"{issue}: {what}\n\nbatonworks run {run_id}"


def _round_summary(round_number: int, limit: int, results: list[Any], review: dict[str, Any]) -> list[str]:
    """What the diff gate says about one finished round: the checks, the reviewer's summary and what it could not read."""
    lines = [f"Round {round_number} of {limit}.", _checks_line(results), f"Reviewer: {review.get('summary') or 'no summary'}"]
    if review.get("limitation"):  # pages the reviewer could not read, findings it could not cite
        lines.append(f"Reviewer limitation: {review['limitation']}")
    return lines


def _results_text(results: list[Any]) -> str:
    """The check results as the Writer and the reviewer read them: one line each, and the tail of what failed."""
    lines = []
    for item in results:
        lines.append(f"{item.name}: {'passed' if item.ok else 'FAILED' + (' (timed out)' if item.timed_out else '')}")
        if not item.ok and item.output_tail:
            lines.append(item.output_tail)
    return "\n".join(lines)[-MAX_NOTE_CHARS:]


def _checks_line(results: list[Any]) -> str:
    return "Checks: " + ", ".join(f"{item.name} {'passed' if item.ok else 'FAILED'}" for item in results)
