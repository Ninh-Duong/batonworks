"""The agent team as the engine's functions (spec 011): the Planner, the five readers and the Analyst.

`Team` joins what the other parts keep apart: the roster (skill files), each agent's model provider, and a way to open an
in-process hub session for one agent of one run (`app` supplies it). An agent with no configured model is not in
`agents()`: the engine then says it is not configured, and the Planner is told not to choose it (FR-016).
"""
from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from pathlib import Path

from ..agents.analyst import AnalystInput, run_analyst
from ..agents.code_reviewer import ReviewInput, ReviewInvalid, run_code_reviewer
from ..agents.test_agent import TestAgentFailed, TestTask, run_test_agent
from ..agents.writer import build_writer_request
from ..agents.planner import PlannerContext, PlannerExhausted, PlannerRejected, request_hints, run_follow_up, run_planner
from ..agents.readers import ReaderEvidence, ReaderTask, run_reader
from ..agents.roster import READERS, AgentSpec
from ..core.hub_client import HubClient
from ..core.projects import ProjectConfig
from ..core.settings import JobSettings
from ..llm.config import AGENT_NAMES
from ..llm.providers import ModelProvider
from ..runners.coding_cli import availability, run_writer
from .budget import Budget, BudgetExceeded
from .engine import AgentCall, AgentFn, AgentResult, Evidence, FollowUpRequest, PlanFailed, PlanRequest
from .pipelines import DEFAULT_REPORT_STANDARD, Pipeline
from .planner_contract import Workflow, WorkflowInvalid, fill_hints, parse_workflow, supported_window

SessionOpener = Callable[[str, str], AbstractAsyncContextManager[HubClient]]
Redact = Callable[..., str]  # (text, limit=...) -> the text with the configured secrets and credentials masked
_DEFAULT_LIMITS = JobSettings()
REVIEW_INPUT_FACTOR = 4  # a diff is longer than the findings a report is made from: the reviewer reads four times as much
NO_LIMIT = sys.maxsize  # redaction masks, and a masked text may be longer: the caller's own limit does the cutting
DEFAULTS = Path(__file__).with_name("defaults")
# What each reader is asked to do, before the scope lines of the task.
FOCUS = {
    "ticket": "Read the Jira ticket: its requirements, acceptance criteria, history, linked tickets and attachments.",
    "source": "Find in the code where the change belongs and how the code works today for this question.",
    "data": "Read the SQL schema and stored procedures that the question names, and real rows only when they help.",
    "runtime": "Find the errors and the failing requests that the question is about in the logs.",
    "pr": "Read the pull request: its diff, its files and its review comments.",
}


class Team:
    def __init__(
        self, roster: Mapping[str, AgentSpec], providers: Mapping[str, ModelProvider], open_session: SessionOpener,
        projects: Mapping[str, ProjectConfig], *, limits: JobSettings = _DEFAULT_LIMITS, redact: Redact | None = None,
        writer_runner: str | None = None, writer_model: str | None = None,
    ) -> None:
        self.roster, self.providers, self.open_session, self.projects = roster, providers, open_session, projects
        self.limits, self.redact = limits, redact
        self.writer_runner, self.writer_model = writer_runner, writer_model  # the Writer is a coding CLI, not a model provider

    def _redactor(self) -> Callable[[str], str] | None:
        """What an agent masks its model input with (it never cuts); None when nothing is configured."""
        return None if self.redact is None else (lambda text: self.redact(text, limit=NO_LIMIT))

    @property
    def unavailable(self) -> tuple[str, ...]:
        """The agents that have no model configured."""
        return tuple(name for name in AGENT_NAMES if name not in self.providers and name != "writer")

    def agents(self) -> dict[str, AgentFn]:
        """The reader and report agents that can run now."""
        made: dict[str, AgentFn] = {name: self._reader(name) for name in READERS if name in self.providers}
        if "analyst" in self.providers:
            made["analyst"] = self._analyst
        if "code-reviewer" in self.providers:
            made["code-reviewer"] = self._code_reviewer
        if "test" in self.providers:
            made["test"] = self._test_agent
        if self.writer_runner and availability(self.writer_runner) is None:
            made["writer"] = self._writer
        return made

    # --- the Planner ---------------------------------------------------------------------------------------------

    async def plan(self, request: PlanRequest) -> Workflow:
        provider = self.providers.get("planner")
        if provider is None:
            raise PlanFailed("The Planner is not configured. Add a provider and a model for planner in config/private/agents.json.")
        context = PlannerContext(
            pipelines=[_describe(pipeline) for pipeline in request.pipelines.values() if request.pipeline in (None, pipeline.id)],
            projects={alias: list(project.allowed_envs) for alias, project in self.projects.items()},
            unavailable_agents=self.unavailable, hints={**request.inputs, **self._given(request)},
        )
        async with self.open_session(request.run_id, "planner") as hub:
            try:
                workflow = await run_planner(
                    self.roster["planner"], provider, hub, request.request, context, lambda text: self._checked(text, request),
                    output_tokens=self.limits.provider_output_tokens, result_chars=self.limits.tool_result_chars,
                    redactor=self._redactor(),
                )
            except PlannerExhausted as failure:
                raise PlanFailed(_explanation(str(failure), request.pipelines)) from None
        workflow = supported_window(workflow, request.request, self.limits.max_window_hours)  # never infer a window (FR-033)
        workflow = fill_hints(workflow, request_hints(request.request))
        return workflow.with_values(**request.inputs, **self._given(request))  # what the caller gave outranks what the Planner read

    @staticmethod
    def _given(request: PlanRequest) -> dict[str, str]:
        """The project and the environment the caller named: the Planner is told them, and may not change them."""
        return {key: value for key, value in (("project", request.project), ("env", request.env)) if value}

    async def follow_up(self, request: FollowUpRequest) -> list[tuple[str, str]]:
        """The questions the Planner would send to the readers now (FR-035); none when it has no model."""
        provider = self.providers.get("planner")
        if provider is None:
            return []
        payload = {"request": request.request, "pipeline": request.workflow.pipeline, "findings": request.findings,
                   "readers": list(request.readers), "round": request.round, "rounds_left": request.rounds_left}
        return await run_follow_up(self.roster["planner"], provider, payload, output_tokens=self.limits.provider_output_tokens,
                                   result_chars=self.limits.tool_result_chars, redactor=self._redactor())

    def _checked(self, text: str, request: PlanRequest) -> Workflow:
        try:
            workflow = parse_workflow(text, request.pipelines, self.projects, self.unavailable)
        except WorkflowInvalid as invalid:
            raise PlannerRejected(str(invalid)) from None
        if request.pipeline is not None and workflow.pipeline != request.pipeline:
            raise PlannerRejected(f"the pipeline must be '{request.pipeline}', because the user chose it")
        return workflow

    # --- the readers and the Analyst --------------------------------------------------------------------------------

    def _reader(self, name: str) -> AgentFn:
        async def run(call: AgentCall) -> AgentResult:
            async def record(item: ReaderEvidence) -> None:
                await call.add_evidence(Evidence(item.source_id, name, item.tool, item.summary))

            async with self.open_session(call.run_id, name) as hub:
                outcome = await run_reader(
                    self.roster[name], self.providers[name], hub, _task(name, call, self.projects), take_call=_taker(call.budget), record=record,
                    max_rounds=call.budget.max_rounds_per_agent, context_chars=self.limits.context_chars,
                    output_tokens=self.limits.provider_output_tokens, result_chars=self.limits.tool_result_chars,
                    redactor=self._redactor(),
                )
            output = {"summary": outcome.summary, "limitation": outcome.limitation, "evidence_ids": list(outcome.evidence_ids)}
            return AgentResult(output, outcome.calls, outcome.failed, outcome.budget_hit)

        return run

    async def _analyst(self, call: AgentCall) -> AgentResult:
        standard = str(call.inputs.get("standard") or DEFAULT_REPORT_STANDARD)  # a name the pipeline parser has checked
        default = (DEFAULTS / f"{standard}.md").read_text(encoding="utf-8")
        async with self.open_session(call.run_id, "analyst") as hub:
            report = await run_analyst(
                self.roster["analyst"], self.providers["analyst"], hub,
                AnalystInput(call.request, list(call.inputs.get("evidence", [])), default, standard),
                max_rounds=call.budget.max_rounds_per_agent, output_tokens=self.limits.coordinator_output_tokens,
                result_chars=self.limits.tool_result_chars, input_chars=self.limits.coordinator_input_chars,
                redactor=self._redactor(),
            )
        redact = self.redact  # the report is masked too: a model may repeat what it must not
        return AgentResult(report.text if redact is None else redact(report.text, limit=NO_LIMIT))

    async def _code_reviewer(self, call: AgentCall) -> AgentResult:
        """No hub session: the reviewer has no tools and sees only the diff evidence (the engine hands it over)."""
        try:
            review = await run_code_reviewer(
                self.roster["code-reviewer"], self.providers["code-reviewer"],
                ReviewInput(list(call.inputs.get("diff", [])), call.inputs.get("plan"), call.inputs.get("test-results")),
                output_tokens=self.limits.coordinator_output_tokens, input_chars=self.limits.coordinator_input_chars * REVIEW_INPUT_FACTOR,
                redactor=self._redactor(),
            )
        except ReviewInvalid:
            return AgentResult(failed="The code reviewer's answer was not the JSON it must give.")
        findings = [{"severity": f.severity, "file": f.file, "line": f.line, "hunk": f.hunk, "source_id": f.source_id, "text": f.text}
                    for f in review.findings]
        return AgentResult({"summary": review.text(), "limitation": review.limitation, "findings": findings})

    async def _test_agent(self, call: AgentCall) -> AgentResult:
        """The tests, from the criteria and the signatures alone (FR-013): nothing else is passed to the agent."""
        criteria = str(call.inputs.get("criteria") or "").strip()
        if not criteria:
            return AgentResult(failed="No acceptance criteria were found in the ticket, so no tests can be written first.")
        task = TestTask(criteria, list(call.inputs.get("signatures", [])))
        async with self.open_session(call.run_id, "test") as hub:
            try:
                written = await run_test_agent(
                    self.roster["test"], self.providers["test"], hub, task, max_rounds=call.budget.max_rounds_per_agent,
                    output_tokens=self.limits.provider_output_tokens, result_chars=self.limits.tool_result_chars, redactor=self._redactor(),
                )
            except TestAgentFailed as failed:
                return AgentResult(failed=str(failed)[:300])
        return AgentResult({"files": written.files, "summary": written.summary})

    async def _writer(self, call: AgentCall) -> AgentResult:
        """One Writer round: the coding CLI changes the files in the worktree. Its words are kept in the step, shown to nobody else."""
        request = build_writer_request(
            str(call.inputs.get("plan") or ""), "", list(call.inputs.get("tests", [])), round_number=int(call.inputs.get("round", 1)),
            review=list(call.inputs.get("review", [])), check_failures=str(call.inputs.get("check_failures") or ""),
        )
        ran = await run_writer(self.writer_runner or "", request, Path(call.inputs["worktree"]), model=self.writer_model,
                               timeout=max(1.0, call.budget.remaining_seconds))
        if ran.unavailable:
            return AgentResult(failed=f"The coding CLI is not available: {ran.unavailable}"[:300])
        if not ran.ok:
            return AgentResult(failed="The coding CLI timed out." if ran.timed_out else f"The coding CLI stopped with exit code {ran.exit_code}.")
        return AgentResult({"summary": ran.output_tail[-500:]})


def _taker(budget: Budget) -> Callable[[], str | None]:
    def take() -> str | None:
        try:
            budget.take_call()
        except BudgetExceeded as exceeded:
            return exceeded.kind
        return None

    return take


def _task(name: str, call: AgentCall, projects: Mapping[str, ProjectConfig]) -> ReaderTask:
    """The reader's whole input: the question as typed, the scope the planner found, and what this reader is for."""
    workflow = call.workflow
    lines = [f"Question (as the user typed it): {call.request}", f"Your job: {FOCUS[name]}"]
    if call.inputs.get("follow_up"):
        lines.append(f"The Planner asks you one more question, after your first answer: {call.inputs['follow_up']}")
    for label, value in (("Project alias", workflow.project), ("Environment", workflow.env), ("Jira issue", workflow.value("issue_key")),
                         ("Pull request", workflow.value("pr_url")), ("Request ID", workflow.value("rcid")),
                         ("Service", workflow.value("service"))):
        if value:
            lines.append(f"{label}: {value}")
    lines += _targets(name, projects.get(workflow.project or ""), workflow.env)
    start, end = workflow.value("window_start"), workflow.value("window_end")
    if start and end:
        lines.append(f"Time window (UTC): {start} to {end}. Use exactly this window for every log and SQL time filter.")
    elif name == "runtime":
        lines.append("No time window was given: do not guess one. Use only the filters the question implies and say that the window is missing.")
    return ReaderTask("\n".join(lines), project=workflow.project, env=workflow.env, since=start, until=end)


def _targets(name: str, project: ProjectConfig | None, env: str | None) -> list[str]:
    """The registered log or SQL target of the project in this environment: what the hub's plan enforces for the call."""
    if project is None or env is None:
        return []
    if name == "runtime" and env in project.logs:
        target = project.logs[env]
        return [f"Log target: organization {target.organization}, stream {target.stream}, request-ID field {target.rcid_field}."]
    if name == "data" and env in project.sql:
        target = project.sql[env]
        return [f"SQL databases: default {target.default_database or 'none'}, allowed {', '.join(target.databases) or 'none'}."]
    return []


def _describe(pipeline: Pipeline) -> dict[str, object]:
    return {"id": pipeline.id, "description": pipeline.description, "requires": list(pipeline.requires),
            "optional_agents": [{"agent": o.agent, "when": o.when, "requires": list(o.requires)} for o in pipeline.optional_agents]}


def _explanation(problem: str, pipelines: Mapping[str, Pipeline]) -> str:
    listed = "; ".join(f"{p.id} ({p.description})" if p.description else p.id for p in pipelines.values())
    return (f"I could not turn that request into a valid workflow ({problem}). I can run: {listed}. "
            "Try again and say which one you want, with the ticket or pull request it is about.")
