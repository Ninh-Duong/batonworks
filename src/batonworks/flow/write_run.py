"""The write phase of a `ticket-to-pr` run (spec 011 FR-012, FR-042, FR-043, FR-047, FR-051, FR-052).

After the read phase the run stops at the **plan gate**; only the user opens it (batonworks Status or `baton`, never an MCP
tool). On approval the engine makes an isolated worktree, has the Test agent write the tests from the criteria and the public
signatures alone, locks them, then repeats Writer, guard, checks and Code reviewer for at most `review_rounds` rounds. The
run then stops at the **diff gate**. On approval the branch is committed and pushed (the one write to an outside system) and
the pull request link is shown; nothing is ever merged. A rejected gate writes nothing more, and a run that is waiting at a
gate costs no budget and holds no active slot.

`WriteMixin` gives `FlowEngine` these steps; it relies on the engine's store, projects, `_run_step`, `_ask_choice`,
`_set_state` and `_spawn`.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from ..core.audit_events import FLOW_BRANCH_PUSHED, FLOW_GATE_DECIDED
from ..runners.checks import run_checks
from ..runners.remote import push_branch
from ..runners.worktree import Worktree, WorktreeError, split_diff
from .common import store_call

WRITE_PHASE_AGENTS = ("test", "writer", "code-reviewer")
MAX_NOTE_CHARS = 3000
_NOT_APPROVED = {
    "plan": "The plan was not approved, so nothing was written.",
    "diff": "The diff was not approved, so nothing was pushed. The worktree stays until you remove it with `baton worktree remove`.",
}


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
        await self._set_state(ctx.run_id, "awaiting_gate", question={"text": text, "gate": gate})

    async def gate_decided(self, run_id: str, gate: str, approved: bool) -> None:
        """The user decided a gate (called by `GateController`): go on, or ask what next."""
        if (await store_call(self.store.get_run, run_id))["state"] != "awaiting_gate":
            return
        if self.audit is not None:
            self.audit.write(FLOW_GATE_DECIDED, run_id=run_id, gate=gate, approved=approved)
        if not approved:
            return await self._ask_choice(run_id, f"{_NOT_APPROVED[gate]} What would you like to do next?", ("stop",))
        await self._set_state(run_id, "running")
        self._spawn(run_id, self._run_write if gate == "plan" else self._publish)

    async def gate_expired(self, run_id: str, gate: str) -> None:
        if (await store_call(self.store.get_run, run_id))["state"] == "awaiting_gate":
            await self._ask_choice(run_id, f"Nobody decided the {gate} gate in time, so the run stopped. What would you like to do next?", ("stop",))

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
        plan = ctx.run["report"] or ""
        steps = _write_steps(ctx.pipeline)
        key = ctx.workflow.value("issue_key") or run_id
        try:
            worktree = await Worktree.create(Path(target.repo), self._worktree_root(), run_id, key, target.base_branch)
        except WorktreeError as problem:
            return await self._ask_choice(run_id, f"The isolated copy for the change could not be made: {problem}", ("stop",), failed=True)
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
            return await self._ask_choice(run_id, f"The tests could not be placed in the worktree: {problem}", ("stop",), failed=True)
        locked = sorted(written.output["files"])
        commands = {"test": target.test_command, **({"lint": target.lint_command} if target.lint_command else {})}
        outcome = await self._write_rounds(ctx, steps, worktree, plan, locked, commands)
        if outcome["stop"]:
            return await self._ask_choice(run_id, outcome["stop"], ("stop",), failed=True)
        diff = await worktree.diff()
        if not diff.strip():
            return await self._ask_choice(run_id, "The Writer made no change, so there is no diff to approve. What would you like to do next?", ("stop",), failed=True)
        await store_call(self.store.save_step, run_id, steps["publish"].id, agent="remote", state="queued",
                         output={"diff_sha": hashlib.sha256(diff.encode("utf-8")).hexdigest()})  # what the user is about to approve
        await self._open_gate(ctx, "diff", "\n".join([*outcome["summary"], "", diff]),
                              "The change is ready. Read the diff in batonworks Status or with `baton`, then approve or reject it. "
                              "Approving pushes the branch and shows a pull request link; nothing is merged.")

    async def _write_rounds(self, ctx: Any, steps: dict[str, Any], worktree: Worktree, plan: str, locked: list[str], commands: dict[str, str]) -> dict[str, Any]:
        """Writer, guard, checks and Code reviewer, at most `review_rounds` times; returns what the diff gate shows, or why to stop."""
        limit = max(1, ctx.pipeline.budget.review_rounds)
        feedback: list[str] = []
        failures = ""
        summary: list[str] = []
        for round_number in range(1, limit + 1):
            if ctx.budget.exceeded:
                summary.append(f"The {ctx.budget.exceeded} budget ran out before round {round_number}.")
                break
            ctx.budget.pause()  # waiting for the one Writer session is not this run's time
            async with self._writer_lock:
                ctx.budget.start()
                wrote = await self._run_step(ctx, steps["write"], round_number, extra={
                    "worktree": str(worktree.path), "plan": plan, "tests": locked, "review": feedback, "check_failures": failures, "round": round_number,
                })
            if wrote is None or wrote.failed:
                return {"stop": "The Writer could not finish its work. The worktree stays for you to look at. What would you like to do next?", "summary": []}
            guard = await worktree.guard()
            if guard.escaped:
                return {"stop": "The Writer changed something outside its isolated copy, so the run stopped. Nothing was pushed.", "summary": []}
            if guard.main_changed:
                return {"stop": "Your own working tree changed while the Writer ran (the Writer, or you), so the run stopped to be safe. "
                                "Nothing was pushed. The worktree stays; start again when your tree is quiet.", "summary": []}
            if guard.reverted:  # a changed locked test fails the round
                failures = "You changed locked test files, which were restored: " + ", ".join(guard.reverted) + ". The tests are the specification: do not edit them."
                feedback = []
                summary.append(f"Round {round_number}: the Writer changed locked tests ({len(guard.reverted)}); they were restored and the round failed.")
                await store_call(self.store.save_step, ctx.run_id, steps["check"].id, agent="checks", state="skipped", round=round_number,
                                 output={"reverted": list(guard.reverted)})
                continue
            results, results_text, reviewed = await self._check_and_review(ctx, steps, worktree, plan, commands, round_number)
            if reviewed is None or reviewed.failed:
                return {"stop": "The Code reviewer could not review the change, so the run stopped. The worktree stays. What would you like to do next?", "summary": []}
            checks_ok = all(item.ok for item in results)
            blocking = [item for item in reviewed.output.get("findings", []) if item["severity"] == "blocking"]
            summary = [f"Round {round_number} of {limit}.", _checks_line(results), f"Reviewer: {reviewed.output.get('summary') or 'no summary'}"]
            if reviewed.output.get("limitation"):  # pages the reviewer could not read, findings it could not cite
                summary.append(f"Reviewer limitation: {reviewed.output['limitation']}")
            if checks_ok and not blocking:
                summary.append("The checks pass and the reviewer has no blocking finding.")
                break
            feedback = [f"{item['file']}:{item.get('line') or item.get('hunk')}: {item['text']}" for item in blocking]
            failures = "" if checks_ok else results_text
            if round_number == limit:
                summary.append(f"The loop stopped after {limit} rounds with {len(blocking)} blocking finding(s) and "
                               f"{'passing' if checks_ok else 'failing'} checks: you decide.")
                summary.extend(f"- BLOCKING {line}" for line in feedback)
        return {"stop": "", "summary": summary}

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
        """Commit and push the branch, show the pull request link, and remove the worktree. Never merges."""
        run = await store_call(self.store.get_run, run_id)
        steps = _write_steps(self.pipelines[run["pipeline"]])
        worktree = await self._reopen(run)
        issue = (run["workflow"] or {}).get("inputs", {}).get("issue_key") or run_id
        try:
            worktree.lock(await self._locked_paths(run_id, steps))  # a reopened worktree locks nothing until told: the tests must reach the commit
            await worktree.snapshot()
            approved = next((s["output"].get("diff_sha") for s in await store_call(self.store.list_steps, run_id)
                             if s["step_id"] == steps["publish"].id and s["output"]), None)
            changed = not (await worktree.guard()).ok  # staging follows links: look before anything is staged
            if changed or hashlib.sha256((await worktree.diff()).encode("utf-8")).hexdigest() != approved:
                return await self._ask_choice(run_id, "The worktree is not the diff you approved (it changed while the gate waited), so nothing was pushed. "
                                                      "The worktree stays. What would you like to do next?", ("stop",), failed=True)
            await worktree.commit(f"{issue}: implement the approved plan\n\nbatonworks run {run_id}")
        except WorktreeError as problem:
            return await self._ask_choice(run_id, f"The change could not be committed: {problem}", ("stop",), failed=True)
        result = await push_branch(worktree.path, worktree.branch)
        if self.audit is not None:
            self.audit.write(FLOW_BRANCH_PUSHED, run_id=run_id, ok=result.ok, conflict=result.conflict)
        await store_call(self.store.save_step, run_id, steps["publish"].id, agent="remote", state="ok" if result.ok else "failed",
                         output={"ok": result.ok, "conflict": result.conflict, "message": result.message})
        if not result.ok:
            return await self._ask_choice(run_id, f"The branch was not pushed: {result.message} The worktree stays. What would you like to do next?", ("stop",), failed=True)
        if result.pr_url:
            await store_call(self.store.set_run_pr_link, run_id, result.pr_url)
        await worktree.remove()
        await store_call(self.store.set_run_worktree, run_id, None)
        link = f"Open the pull request: {result.pr_url}" if result.pr_url else "Create the pull request in your Git host: no link could be built."
        await self._ask_choice(run_id, f"The branch was pushed. {link} Nothing was merged. What would you like to do next?", ("stop",))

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
