"""The agent team as the engine's functions (spec 011): the Planner, the five readers and the Analyst.

`Team` joins what the other parts keep apart: the roster (skill files), each agent's model provider, and a way to open an
in-process hub session for one agent of one run (`app` supplies it). An agent with no configured model is not in
`agents()`: the engine then says it is not configured, and the Planner is told not to choose it (FR-016).
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from pathlib import Path

from ..agents.analyst import AnalystInput, run_analyst
from ..agents.planner import PlannerContext, PlannerExhausted, PlannerRejected, request_hints, run_planner
from ..agents.readers import ReaderEvidence, ReaderTask, run_reader
from ..agents.roster import READERS, AgentSpec
from ..core.hub_client import HubClient
from ..core.projects import ProjectConfig
from ..llm.config import AGENT_NAMES
from ..llm.providers import ModelProvider
from .budget import Budget, BudgetExceeded
from .engine import AgentCall, AgentFn, AgentResult, Evidence, PlanFailed, PlanRequest
from .pipelines import Pipeline
from .planner_contract import Workflow, WorkflowInvalid, fill_hints, parse_workflow

SessionOpener = Callable[[str, str], AbstractAsyncContextManager[HubClient]]
DEFAULT_STANDARD = Path(__file__).with_name("defaults") / "ticket-analysis.md"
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
        projects: Mapping[str, ProjectConfig],
    ) -> None:
        self.roster, self.providers, self.open_session, self.projects = roster, providers, open_session, projects

    @property
    def unavailable(self) -> tuple[str, ...]:
        """The agents that have no model configured."""
        return tuple(name for name in AGENT_NAMES if name not in self.providers and name != "writer")

    def agents(self) -> dict[str, AgentFn]:
        """The reader and report agents that can run now."""
        made: dict[str, AgentFn] = {name: self._reader(name) for name in READERS if name in self.providers}
        if "analyst" in self.providers:
            made["analyst"] = self._analyst
        return made

    # --- the Planner ---------------------------------------------------------------------------------------------

    async def plan(self, request: PlanRequest) -> Workflow:
        provider = self.providers.get("planner")
        if provider is None:
            raise PlanFailed("The Planner is not configured. Add a provider and a model for planner in config/private/agents.json.")
        context = PlannerContext(
            pipelines=[_describe(pipeline) for pipeline in request.pipelines.values() if request.pipeline in (None, pipeline.id)],
            projects={alias: list(project.allowed_envs) for alias, project in self.projects.items()},
            unavailable_agents=self.unavailable,
        )
        async with self.open_session(request.run_id, "planner") as hub:
            try:
                workflow = await run_planner(self.roster["planner"], provider, hub, request.request, context,
                                             lambda text: self._checked(text, request))
            except PlannerExhausted as failure:
                raise PlanFailed(_explanation(str(failure), request.pipelines)) from None
        workflow = fill_hints(workflow, request_hints(request.request))
        given = {key: value for key, value in (("project", request.project), ("env", request.env)) if value}
        return workflow.with_values(**{key: value for key, value in given.items() if workflow.value(key) is None})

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
                    self.roster[name], self.providers[name], hub, _task(name, call), take_call=_taker(call.budget), record=record,
                    max_rounds=call.budget.max_rounds_per_agent,
                )
            output = {"summary": outcome.summary, "limitation": outcome.limitation, "evidence_ids": list(outcome.evidence_ids)}
            return AgentResult(output, outcome.calls, outcome.failed, outcome.budget_hit)

        return run

    async def _analyst(self, call: AgentCall) -> AgentResult:
        default = DEFAULT_STANDARD.read_text(encoding="utf-8")
        async with self.open_session(call.run_id, "analyst") as hub:
            report = await run_analyst(
                self.roster["analyst"], self.providers["analyst"], hub,
                AnalystInput(call.request, list(call.inputs.get("evidence", [])), default),
                max_rounds=call.budget.max_rounds_per_agent,
            )
        return AgentResult(report.text)


def _taker(budget: Budget) -> Callable[[], str | None]:
    def take() -> str | None:
        try:
            budget.take_call()
        except BudgetExceeded as exceeded:
            return exceeded.kind
        return None

    return take


def _task(name: str, call: AgentCall) -> ReaderTask:
    """The reader's whole input: the question as typed, the scope the planner found, and what this reader is for."""
    workflow = call.workflow
    lines = [f"Question (as the user typed it): {call.request}", f"Your job: {FOCUS[name]}"]
    for label, value in (("Project alias", workflow.project), ("Environment", workflow.env), ("Jira issue", workflow.value("issue_key")),
                         ("Pull request", workflow.value("pr_url")), ("Request ID", workflow.value("rcid")),
                         ("Service", workflow.value("service"))):
        if value:
            lines.append(f"{label}: {value}")
    start, end = workflow.value("window_start"), workflow.value("window_end")
    if start and end:
        lines.append(f"Time window (UTC): {start} to {end}. Use exactly this window for every log and SQL time filter.")
    return ReaderTask("\n".join(lines), project=workflow.project, env=workflow.env, since=start, until=end)


def _describe(pipeline: Pipeline) -> dict[str, object]:
    return {"id": pipeline.id, "description": pipeline.description, "requires": list(pipeline.requires),
            "optional_agents": [{"agent": o.agent, "when": o.when, "requires": list(o.requires)} for o in pipeline.optional_agents]}


def _explanation(problem: str, pipelines: Mapping[str, Pipeline]) -> str:
    listed = "; ".join(f"{p.id} ({p.description})" if p.description else p.id for p in pipelines.values())
    return (f"I could not turn that request into a valid workflow ({problem}). I can run: {listed}. "
            "Try again and say which one you want, with the ticket or pull request it is about.")
