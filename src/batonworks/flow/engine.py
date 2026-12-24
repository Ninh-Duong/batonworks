"""The flow engine: one pipeline run as a state machine (spec 011, data-model.md).

`start` asks the Planner for a workflow and returns it; a read-only workflow then runs in the background without an
approval. The steps of a wave run together, each agent gets only the inputs its step declares (so the readers never see
each other), and a failing agent is tried once more. A run that hits its budget or fails still ends the same way as every
other run: in `awaiting_choice`, with the question "what next". The engine knows no model, child or hub: the agents and the
Planner are functions that `app` builds.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any

from ..agents.roster import READERS
from ..core.config import HUB_ROOT
from ..core.audit_events import FLOW_RUN_STATE
from ..core.projects import ProjectConfig, validate_project_env
from ..core.settings import FlowSettings, JobSettings
from .budget import Budget
from .common import store_call
from .signatures import extract_signatures
from .pipelines import Pipeline, Step
from .planner_contract import REQUEST_INPUTS, WINDOW_INPUTS, Workflow, check_window
from .store import JobStore
from .write_run import TESTS_ONLY, WRITE_PHASE_AGENTS, WriteMixin, is_tests_only

PLANNER_AGENT = "planner"
REPORT_AGENT = "analyst"
DIFF_AGENT = "pr"  # the reader whose evidence is the diff a reviewer reads
MAX_FOLLOW_UP_CHARS = 500
CHOICE_LABELS = {"implement": "Implement it", "investigate-more": "Investigate more", "write-tests": "Write test cases only",
                 "stop": "Stop"}
# The pipeline a choice starts; `stop` starts none. A choice whose pipeline is not installed keeps the question.
CHOICE_TARGETS = {"implement": "ticket-to-pr", "write-tests": "ticket-to-pr", "investigate-more": "investigate"}
# The run inputs a choice adds: "write test cases only" is the same pipeline in its tests-only mode (flow/write_run.py).
CHOICE_INPUTS = {"write-tests": {"mode": TESTS_ONLY}}
CHOICES_AFTER_A_PARTIAL_RUN = ("investigate-more", "stop")
QUESTIONS = {
    "project": "Which project (a registered alias) is this for?", "env": "Which environment is this for?",
    "issue_key": "Which Jira issue key should I read?", "pr_url": "Which pull request URL should I read?",
    "rcid": "Which request ID should I look for?", "service": "Which service should I look at?",
    "window_start": "When does the time window start? Give an absolute time with its time zone.",
    "window_end": "When does the time window end? Give an absolute time with its time zone.",
}
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Evidence:
    """One tool result an agent collected; `source_id` is what the report cites."""
    source_id: str
    agent: str
    tool: str
    summary: str
    result_id: str | None = None


@dataclass(frozen=True)
class AgentCall:
    """What an agent gets for one step. `inputs` holds only the kinds the step declares."""
    run_id: str
    step: Step
    request: str
    workflow: Workflow
    inputs: Mapping[str, Any]
    budget: Budget
    add_evidence: Callable[[Evidence], Awaitable[None]]


@dataclass
class AgentResult:
    """`failed` is a safe sentence (no content) when the agent could not do its job; `budget_hit` is "calls" or "time"."""
    output: Any = None
    calls: int = 0
    failed: str | None = None
    budget_hit: str | None = None


@dataclass(frozen=True)
class PlanRequest:
    run_id: str
    request: str
    project: str | None
    env: str | None
    pipelines: Mapping[str, Pipeline]
    pipeline: str | None = None  # set when a choice already picked the pipeline
    inputs: Mapping[str, str] = field(default_factory=dict)  # values the caller gives (a Jira key, a time window)


@dataclass(frozen=True)
class FollowUpRequest:
    """What the Planner sees to decide on follow-ups: the findings so far, and the readers it may ask."""
    request: str
    workflow: Workflow
    findings: list[dict[str, Any]]
    readers: tuple[str, ...]
    round: int  # the round the answers would be: 2 for the first follow-up
    rounds_left: int


class PlanFailed(Exception):
    """The Planner could not make a valid workflow; the text explains it to the user."""


class TooManyRuns(ValueError):
    """`jobs.maxActive` runs are working already; the text says how many."""


AgentFn = Callable[[AgentCall], Awaitable[AgentResult]]
PlannerFn = Callable[[PlanRequest], Awaitable[Workflow]]
FollowUpFn = Callable[[FollowUpRequest], Awaitable[list[tuple[str, str]]]]  # (reader, question) pairs


@dataclass
class _Progress:
    partial: bool = False
    failed: bool = False
    budget_kind: str | None = None
    in_flight: dict[str, int] = field(default_factory=dict)  # step id -> the round it is in
    finished: set[str] = field(default_factory=set)

    @property
    def stopped(self) -> bool:
        return self.partial or self.failed


@dataclass(frozen=True)
class _Run:
    """What one background execution works on."""
    run: dict[str, Any]
    workflow: Workflow
    pipeline: Pipeline
    budget: Budget
    progress: _Progress

    @property
    def run_id(self) -> str:
        return self.run["run_id"]


class FlowEngine(WriteMixin):
    def __init__(
        self, store: JobStore, pipelines: Mapping[str, Pipeline], agents: Mapping[str, AgentFn], planner: PlannerFn, *,
        projects: Mapping[str, ProjectConfig] | None = None, audit: Any = None, clock: Callable[[], float] = time.monotonic,
        closing_seconds: float = JobSettings().coordinator_seconds, max_window_hours: int = JobSettings().max_window_hours,
        max_active: int = JobSettings().max_active, follow_up: FollowUpFn | None = None, workspace: Path | None = None,
        planner_timeout: float = FlowSettings().planner_timeout_seconds, planner_ready: bool = True,
    ) -> None:
        self.store, self.pipelines, self.agents, self.planner = store, pipelines, agents, planner
        self.projects, self.audit, self.clock = projects, audit, clock
        self.closing_seconds, self.max_window_hours, self.max_active = closing_seconds, max_window_hours, max_active
        self.follow_up, self.planner_timeout, self.planner_ready = follow_up, planner_timeout, planner_ready
        self.workspace = workspace or HUB_ROOT  # the worktrees of write runs live under `<workspace>/.batonworks/worktrees`
        self._writer_lock = asyncio.Lock()  # one Writer session at a time, across runs
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._planning: set[object] = set()  # a start that has not spawned its run yet

    @property
    def active_runs(self) -> int:
        return len(self._planning) + sum(1 for task in self._tasks.values() if not task.done())

    # --- what can run --------------------------------------------------------------------------------------------

    def _absent(self, pipeline: Pipeline, *, tests_only: bool = False) -> list[str]:
        """The agents the pipeline needs that cannot run; a tests-only run never starts the Writer or the reviewer."""
        unused = {"writer", "code-reviewer"} if tests_only else set()
        return sorted({s.agent for s in pipeline.steps if s.agent and s.agent != PLANNER_AGENT} - set(self.agents) - unused)

    def readiness(self) -> dict[str, list[str]]:
        """Each pipeline a request can start (the read-only ones) -> the agents it still lacks; an empty list means ready."""
        planner = [] if self.planner_ready else [PLANNER_AGENT]
        return {name: planner + self._absent(pipeline) for name, pipeline in self.pipelines.items() if not pipeline.writes}

    def _can_choose(self, choice: str) -> bool:
        """False for a final choice that would start a pipeline whose agents are not configured: it is not offered."""
        target = self.pipelines.get(CHOICE_TARGETS.get(choice, ""))
        tests_only = CHOICE_INPUTS.get(choice, {}).get("mode") == TESTS_ONLY
        return target is None or not self._absent(target, tests_only=tests_only)

    # --- the calls a client makes ----------------------------------------------------------------------------

    async def start(
        self, request: str, *, project: str | None = None, env: str | None = None, pipeline: str | None = None,
        inputs: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Plan the request and return the run as `status` shows it (with the workflow); a read-only run then goes on alone."""
        if self.active_runs >= self.max_active:
            raise TooManyRuns(f"{self.active_runs} runs are working already (the limit is {self.max_active}). "
                              "Wait for one to finish, or cancel one.")
        slot = object()
        self._planning.add(slot)  # no await between the check above and this line
        run_id: str | None = None
        try:
            run_id = await store_call(self.store.create_run, "", request, project=project, env=env)
            self._announce(run_id, None, "planning")
            await self._plan_and_continue(run_id, request, PlanRequest(run_id, request, project, env, self.pipelines, pipeline, dict(inputs or {})))
            return await self.status(run_id)
        except asyncio.CancelledError:
            if run_id is not None:
                await asyncio.shield(self._abandon_planning(run_id))  # the caller gave up: the run must not stay in planning
            raise
        finally:
            self._planning.discard(slot)

    async def _plan_and_continue(self, run_id: str, request: str, plan_request: PlanRequest) -> None:
        plan, problem, failed = None, "", False
        try:
            plan = await asyncio.wait_for(self.planner(plan_request), self.planner_timeout)
        except PlanFailed as failure:
            problem = str(failure)
        except TimeoutError:
            problem, failed = (f"The Planner did not answer within {self.planner_timeout:g} s (planner_timeout). "
                               "Try again, or check its model in config/private/agents.json."), True
        except Exception as error:
            problem, failed = f"The Planner could not answer ({type(error).__name__}). Check its model in config/private/agents.json, then try again.", True
        try:
            if plan is None:
                await self._ask_choice(run_id, problem, ("stop",), failed=failed)
            else:
                await self._after_plan(run_id, request, plan)
        except ValueError:
            if (await store_call(self.store.get_run, run_id))["state"] != "cancelled":  # cancelled while planning: nothing more to do
                raise

    async def _abandon_planning(self, run_id: str) -> None:
        try:
            if (await store_call(self.store.get_run, run_id))["state"] == "planning":
                await self._set_state(run_id, "cancelled")
        except Exception:  # nothing more can be done for this run (the store may be closing); the cancel must still reach the caller
            pass

    async def answer(self, run_id: str, *, choice: str | None = None, input: dict[str, Any] | None = None) -> dict[str, Any]:
        if (choice is None) == (input is None):
            raise ValueError("Answer with either a choice or an input, not both and not neither.")
        run = await store_call(self.store.get_run, run_id)
        return await (self._answer_input(run, input) if input is not None else self._answer_choice(run, choice))

    async def cancel(self, run_id: str) -> dict[str, Any]:
        run = await store_call(self.store.get_run, run_id)
        if run["state"] in ("done", "cancelled"):
            raise ValueError("The run already finished.")
        task = self._tasks.get(run_id)
        if task is not None:
            task.cancel()
        await self._set_state(run_id, "cancelled")
        return await self.status(run_id)

    async def status(self, run_id: str) -> dict[str, Any]:
        run = await store_call(self.store.get_run, run_id)
        steps = await store_call(self.store.list_steps, run_id)
        status: dict[str, Any] = {
            "run_id": run_id, "state": run["state"], "pipeline": run["pipeline"], "partial": run["partial"],
            "failed": run["failed"], "step_states": {step["step_id"]: step["state"] for step in steps},
        }
        if run["question"] is not None:
            status["question"] = run["question"]
        if run["workflow"] is not None:
            status["workflow"] = self._shown_workflow(run["workflow"], run["pipeline"])
        gate = await self._pending_gate(run_id) if run["state"] == "awaiting_gate" else None  # a cancelled run keeps its old gate row
        if gate is not None:
            status["gate"] = gate
        if run["pr_link"]:
            status["pr_link"] = run["pr_link"]
        return status

    def _shown_workflow(self, stored: dict[str, Any], pipeline_id: str) -> dict[str, Any]:
        """The workflow as the user reads it before the other agents run (FR-032): what the Planner decided, then the agents
        in order, the budget and the gates of the pipeline, and the optional agents that cannot run."""
        pipeline = self.pipelines.get(pipeline_id)
        if pipeline is None:
            return stored
        chosen = pipeline.with_optional(item["agent"] for item in stored.get("optional_agents") or ())
        limits = chosen.budget
        return {
            **stored,
            "agents": [step.agent for wave in chosen.waves() for step in wave if step.agent and step.agent != PLANNER_AGENT],
            "budget": {"seconds": limits.max_seconds, "calls": limits.max_calls, "rounds": limits.max_rounds_per_agent},
            "gates": list(chosen.gates),
            "unavailable": [{"agent": agent, "reason": "no model is configured for it"} for agent in self._unavailable_optional(pipeline)],
        }

    def _unavailable_optional(self, pipeline: Pipeline) -> list[str]:
        """The optional agents of the pipeline that cannot run: the Planner is told not to choose them (FR-016)."""
        return [o.agent for o in pipeline.optional_agents if o.agent not in self.agents]

    async def wait(self, run_id: str) -> None:
        task = self._tasks.get(run_id)
        if task is not None:
            await asyncio.wait({task})

    async def recover(self) -> int:
        """End the runs a restart left working: they ask what next, flagged failed. Runs that wait for a person stay."""
        runs = [run for state in ("planning", "running") for run in await store_call(self.store.list_runs, state=state)]
        for run in runs:
            await self._ask_choice(run["run_id"], "The service restarted while this run was working, so it ended early. "
                                                  "What would you like to do next?", CHOICES_AFTER_A_PARTIAL_RUN, failed=True)
        return len(runs)

    async def close(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # --- planning ------------------------------------------------------------------------------------------------

    async def _after_plan(self, run_id: str, request: str, plan: Workflow) -> None:
        if plan.pipeline is None:
            return await self._ask_choice(run_id, plan.explanation or "No pipeline fits that request.", ("stop",))
        pipeline = self.pipelines.get(plan.pipeline)
        if pipeline is None:
            return await self._ask_choice(run_id, f"The {plan.pipeline} pipeline is not available in this version.", ("stop",))
        plan = self._inside_the_registry(plan)
        await store_call(self.store.set_run_pipeline, run_id, pipeline.id)
        await self._save_workflow(run_id, plan)
        await store_call(self.store.save_step, run_id, "plan", agent=PLANNER_AGENT, state="ok", input_text=request, output=plan.to_json())
        absent = self._absent(pipeline, tests_only=is_tests_only(plan))
        if absent:
            return await self._ask_choice(run_id, f"The {', '.join(absent)} agent is not configured, so this pipeline cannot run. "
                                                  "Add a provider and a model for it in config/private/agents.json.", ("stop",))
        await self._continue(run_id, pipeline, plan)

    def _inside_the_registry(self, plan: Workflow) -> Workflow:
        """A project or environment the registry does not know is dropped, so it is asked for and never guessed."""
        if self.projects is None:
            return plan
        project = plan.project if plan.project in self.projects else None
        allowed = self.projects[project].allowed_envs if project else {e for p in self.projects.values() for e in p.allowed_envs}
        return Workflow(plan.pipeline, project, plan.env if plan.env in allowed else None, plan.inputs, plan.optional_agents,
                        plan.questions, plan.explanation)

    async def _continue(self, run_id: str, pipeline: Pipeline, workflow: Workflow) -> None:
        """Ask for what is missing, or start the run."""
        fields = self._missing_inputs(pipeline, workflow)
        if fields:
            return await self._set_state(run_id, "awaiting_input", question={"text": self._question_text(workflow, fields), "fields": fields})
        if pipeline.writes and (problem := self._write_problem(workflow)):
            return await self._ask_choice(run_id, problem, ("stop",))  # never asked in chat: a command typed there would run on the machine
        await self._set_state(run_id, "running")
        self._spawn(run_id)

    def _missing_inputs(self, pipeline: Pipeline, workflow: Workflow) -> list[str]:
        """What the run cannot start without: the pipeline's inputs, and an environment when the project has no default one
        (the hub refuses every reader's plan without an environment)."""
        needed = list(pipeline.required_inputs(o.agent for o in workflow.optional_agents))
        project = (self.projects or {}).get(workflow.project or "")
        if project is not None and project.default_env is None and "env" not in needed:
            needed.append("env")
        return [name for name in needed if workflow.value(name) is None]

    def _question_text(self, workflow: Workflow, fields: list[str]) -> str:
        """The Planner's own words for a field, else the standard question; an environment names those the project allows."""
        asked = {q.field: q.text for q in workflow.questions}
        text = " ".join(dict.fromkeys(asked.get(name) or QUESTIONS[name] for name in fields))
        project = (self.projects or {}).get(workflow.project or "")
        return f"{text} {project.alias} allows: {', '.join(project.allowed_envs)}." if "env" in fields and project is not None else text

    # --- answers ---------------------------------------------------------------------------------------------------

    async def _answer_input(self, run: dict[str, Any], answers: dict[str, Any]) -> dict[str, Any]:
        if run["state"] != "awaiting_input":
            raise ValueError("The run is not waiting for input.")
        workflow = Workflow.from_json(run["workflow"])
        workflow = workflow.with_values(**self._checked(workflow, answers))
        await self._save_workflow(run["run_id"], workflow)
        await self._continue(run["run_id"], self.pipelines[run["pipeline"]], workflow)
        return await self.status(run["run_id"])

    async def _answer_choice(self, run: dict[str, Any], choice: str | None) -> dict[str, Any]:
        if run["state"] != "awaiting_choice":
            raise ValueError("The run is not waiting for a choice.")
        if choice not in run["choices"]:
            raise ValueError(f"'{choice}' is not one of the offered choices: {', '.join(run['choices'])}")
        if choice == "stop":
            await self._set_state(run["run_id"], "done")
            return await self.status(run["run_id"])
        target = CHOICE_TARGETS.get(choice)
        if target not in self.pipelines:
            return {**await self.status(run["run_id"]), "note": f"The {target} pipeline is not available in this version."}
        given = {**(Workflow.from_json(run["workflow"]).inputs if run["workflow"] else {}), **CHOICE_INPUTS.get(choice, {})}
        started = await self.start(run["request"], project=run["project"], env=run["env"], pipeline=target, inputs=given)
        await self._set_state(run["run_id"], "done")
        return started

    def _checked(self, workflow: Workflow, answers: dict[str, Any]) -> dict[str, str]:
        """The answers as clean text, or a ValueError that says what to fix; the run keeps waiting."""
        known = ("project", "env", *REQUEST_INPUTS)
        if not answers:
            raise ValueError("The answer has nothing in it.")
        for key, value in answers.items():
            if key not in known:
                raise ValueError(f"Unknown input '{key}'. Use: {', '.join(known)}")
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"'{key}' must be text")
        values = {key: value.strip() for key, value in answers.items()}
        self._check_scope(workflow, values)
        self._check_window(workflow, values)
        return values

    def _check_scope(self, workflow: Workflow, values: dict[str, str]) -> None:
        if self.projects is None:
            return
        project = values.get("project", workflow.project)
        if project is not None and project not in self.projects:
            raise ValueError(f"'{project}' is not a registered project. Use one of: {', '.join(self.projects)}")
        if "env" in values and project is not None:
            validate_project_env(self.projects[project], values["env"])
        elif "env" in values and values["env"] not in {e for p in self.projects.values() for e in p.allowed_envs}:
            raise ValueError("Environment must be one of those a project allows")

    def _check_window(self, workflow: Workflow, values: dict[str, str]) -> None:
        start, end = (values.get(key, workflow.inputs.get(key)) for key in WINDOW_INPUTS)
        check_window(start, end, self.max_window_hours)

    # --- the run ----------------------------------------------------------------------------------------------------

    def _spawn(self, run_id: str, work: Callable[[str], Awaitable[None]] | None = None) -> None:
        task = asyncio.create_task(self._execute(run_id, work or self._run))
        self._tasks[run_id] = task
        task.add_done_callback(lambda done: self._tasks.pop(run_id, None) if self._tasks.get(run_id) is done else None)

    async def _execute(self, run_id: str, work: Callable[[str], Awaitable[None]]) -> None:
        try:
            await work(run_id)
        except Exception as error:  # a cancelled run raises CancelledError, which is not an Exception
            _LOG.warning("run %s stopped on %s", run_id, type(error).__name__)
            await self._ask_choice(run_id, "The run stopped on an unexpected error. What would you like to do next?",
                                   CHOICES_AFTER_A_PARTIAL_RUN, failed=True)

    async def _context(self, run_id: str) -> _Run:
        """The run as it is stored, with a budget that starts now (a wait for a person costs nothing)."""
        run = await store_call(self.store.get_run, run_id)
        workflow = Workflow.from_json(run["workflow"])
        pipeline = self.pipelines[run["pipeline"]].with_optional(o.agent for o in workflow.optional_agents)
        budget = Budget(pipeline.budget, clock=self.clock)
        budget.start()
        return _Run(run, workflow, pipeline, budget, _Progress())

    async def _run(self, run_id: str) -> None:
        ctx = await self._context(run_id)
        pipeline = ctx.pipeline
        for wave in pipeline.waves():
            steps = tuple(step for step in wave if step.agent != PLANNER_AGENT and not _in_write_phase(pipeline, step))
            if steps and not ctx.progress.stopped:
                await self._run_wave(ctx, steps)
                await self._follow_up(ctx, tuple(s for s in steps if s.agent in READERS))
        if ctx.progress.partial and not ctx.progress.failed:
            await self._close_partial(ctx)
        if pipeline.writes and not ctx.progress.stopped:
            plan = (await store_call(self.store.get_run, run_id))["report"]
            if plan:
                return await self._open_plan_gate(ctx, plan)
        await self._conclude(ctx)

    async def _run_wave(self, ctx: _Run, steps: tuple[Step, ...], round_number: int = 1, questions: Mapping[str, str] | None = None) -> None:
        if ctx.budget.exceeded:
            ctx.progress.partial, ctx.progress.budget_kind = True, ctx.budget.exceeded
            return
        try:
            await self._together(ctx, steps, ctx.budget.remaining_seconds, round_number, questions)
        except TimeoutError:
            ctx.progress.partial, ctx.progress.budget_kind = True, "time"
            await self._skip_in_flight(ctx)

    async def _together(self, ctx: _Run, steps: tuple[Step, ...], seconds: float, round_number: int = 1, questions: Mapping[str, str] | None = None) -> None:
        """Run the steps at the same time for at most `seconds`; one that raises, or the timeout, cancels the others."""
        async with asyncio.timeout(seconds), asyncio.TaskGroup() as group:
            for step in steps:
                group.create_task(self._run_step(ctx, step, round_number, (questions or {}).get(step.id)))

    async def _skip_in_flight(self, ctx: _Run) -> None:
        for step_id, in_round in sorted(ctx.progress.in_flight.items()):
            await store_call(self.store.save_step, ctx.run_id, step_id, agent=self._agent_of(ctx, step_id), state="skipped",
                             round=in_round, output={"stopped": "the run's time budget ran out"})
        ctx.progress.in_flight.clear()

    async def _follow_up(self, ctx: _Run, readers: tuple[Step, ...]) -> None:
        """The Planner may send more questions to the readers that just ran, for the rounds the pipeline allows (FR-035)."""
        if not readers or not ctx.pipeline.follow_ups or self.follow_up is None:
            return
        for round_number in range(2, ctx.pipeline.follow_ups + 2):
            if ctx.progress.stopped or ctx.budget.exceeded:
                return
            asked = await self._ask_follow_ups(ctx, readers, round_number)
            if not asked:
                return
            await self._run_wave(ctx, tuple(step for step in readers if step.id in asked), round_number, asked)

    async def _ask_follow_ups(self, ctx: _Run, readers: tuple[Step, ...], round_number: int) -> dict[str, str]:
        """Step id -> the question, one for each reader at most; a Planner that fails or names a stranger asks nothing."""
        findings = await self._findings(ctx, tuple(step.id for step in readers))
        request = FollowUpRequest(ctx.run["request"], ctx.workflow, findings, tuple(s.agent or "" for s in readers),
                                  round_number, ctx.pipeline.follow_ups - round_number + 2)
        try:
            asks = await asyncio.wait_for(self.follow_up(request), self.planner_timeout)
        except Exception as error:
            _LOG.warning("run %s: the follow-up question failed on %s", ctx.run_id, type(error).__name__)
            return {}
        by_agent = {step.agent: step.id for step in readers}
        chosen: dict[str, str] = {}
        for agent, question in asks:
            step_id = by_agent.get(agent)
            if step_id is not None and step_id not in chosen and question.strip():
                chosen[step_id] = question.strip()[:MAX_FOLLOW_UP_CHARS]  # the reader's plan text has a hub limit
        return chosen

    async def _close_partial(self, ctx: _Run) -> None:
        """After a budget hit, the report agents still write from what exists (a partial report)."""
        steps = tuple(s for s in ctx.pipeline.steps if s.agent == REPORT_AGENT and s.id not in ctx.progress.finished)
        if not steps or not await self._findings(ctx, tuple(s for step in steps for s in step.needs)):
            return
        try:
            await self._together(ctx, steps, self.closing_seconds)
        except TimeoutError:
            await self._skip_in_flight(ctx)

    async def _run_step(
        self, ctx: _Run, step: Step, round_number: int = 1, question: str | None = None, extra: Mapping[str, Any] | None = None,
    ) -> AgentResult | None:
        """Run one agent step (retried once) and store it; None when no agent is configured for it. `extra` adds inputs."""
        agent = self.agents.get(step.agent or "")
        if agent is None:
            await store_call(self.store.save_step, ctx.run_id, step.id, agent=step.agent or "", state="skipped", round=round_number)
            return None
        inputs = await self._inputs(ctx, step)
        inputs.update(extra or {})
        if question is not None:
            inputs["follow_up"] = question
        input_text = json.dumps({"step": step.id, "agent": step.agent, "workflow": ctx.workflow.to_json(), "inputs": inputs},
                                sort_keys=True, ensure_ascii=False, default=str)
        await store_call(self.store.save_step, ctx.run_id, step.id, agent=step.agent, state="running", input_text=input_text,
                         round=round_number)
        ctx.progress.in_flight[step.id] = round_number
        started = self.clock()
        result = await self._attempts(agent, self._call(ctx, step, inputs))
        ctx.progress.in_flight.pop(step.id, None)
        ctx.progress.finished.add(step.id)
        await store_call(
            self.store.save_step, ctx.run_id, step.id, agent=step.agent, state="failed" if result.failed else "ok",
            input_text=input_text, output={"error": result.failed} if result.failed else result.output, calls=result.calls,
            duration_ms=int((self.clock() - started) * 1000), round=round_number,
        )
        await self._after_step(ctx, step, result, round_number)
        return result

    def _call(self, ctx: _Run, step: Step, inputs: dict[str, Any]) -> AgentCall:
        async def add_evidence(item: Evidence) -> None:
            await store_call(self.store.save_evidence, ctx.run_id, item.source_id, agent=item.agent, tool=item.tool,
                             summary=item.summary, result_id=item.result_id)

        return AgentCall(ctx.run_id, step, ctx.run["request"], ctx.workflow, inputs, ctx.budget, add_evidence)

    async def _attempts(self, agent: AgentFn, call: AgentCall) -> AgentResult:
        """Run the agent, and once more when it fails. An exception becomes a failure that keeps only its type name."""
        result = AgentResult(failed="The agent did not run.")
        for _ in range(2):
            try:
                result = await agent(call)
            except Exception as error:
                result = AgentResult(failed=type(error).__name__)
            if not result.failed:
                break
        return result

    async def _after_step(self, ctx: _Run, step: Step, result: AgentResult, round_number: int = 1) -> None:
        if result.failed:
            ctx.progress.failed = ctx.progress.failed or round_number == 1  # a follow-up only adds to round one
        elif result.budget_hit:
            ctx.progress.partial, ctx.progress.budget_kind = True, ctx.progress.budget_kind or result.budget_hit
        if step.agent == REPORT_AGENT and not result.failed and isinstance(result.output, str):
            await store_call(self.store.save_run_report, ctx.run_id, result.output)

    async def _inputs(self, ctx: _Run, step: Step) -> dict[str, Any]:
        """Only what the step declares: the readers declare `task` and so get nothing from each other (FR-015)."""
        inputs: dict[str, Any] = {}
        if "request" in step.input:
            inputs["request"] = ctx.run["request"]
        if "evidence" in step.input:
            inputs["evidence"] = [*await self._findings(ctx, step.needs), *self._not_covered(ctx.pipeline)]
        if "diff" in step.input:
            inputs["diff"] = await self._diff(ctx, step.needs)
        if "criteria" in step.input:
            inputs["criteria"] = await self._criteria(ctx)
        if "signatures" in step.input:
            pages = await store_call(self.store.list_evidence_texts, ctx.run_id, "source")
            inputs["signatures"] = extract_signatures([page["text"] for page in pages])
        if step.agent == REPORT_AGENT:
            inputs["standard"] = ctx.pipeline.report_standard
        return inputs

    def _not_covered(self, pipeline: Pipeline) -> list[dict[str, Any]]:
        """A limitation for each optional reader that could not run, so the report says what it does not cover (FR-016)."""
        return [{"agent": agent, "summary": "", "limitation": f"{agent} was not available; its area is not covered", "evidence": []}
                for agent in self._unavailable_optional(pipeline)]

    async def _criteria(self, ctx: _Run) -> str:
        """The acceptance criteria as the Ticket reader found them: the Test agent gets this and the signatures, nothing else."""
        ids = tuple(step.id for step in ctx.pipeline.steps if step.agent == "ticket")
        return "\n\n".join(finding["summary"] for finding in await self._findings(ctx, ids) if finding["summary"])

    async def _diff(self, ctx: _Run, step_ids: tuple[str, ...]) -> list[dict[str, str]]:
        """The text of the pull request reader's evidence (diffs, files, comments), when a needed step is that reader."""
        if not any(self._agent_of(ctx, step_id) == DIFF_AGENT for step_id in step_ids):
            return []
        return await store_call(self.store.list_evidence_texts, ctx.run_id, DIFF_AGENT)

    async def _findings(self, ctx: _Run, step_ids: tuple[str, ...]) -> list[dict[str, Any]]:
        """For each needed reader: its summary, its limitation, and the evidence it saved (also when it was stopped)."""
        rounds: dict[str, list[dict[str, Any]]] = {}
        for saved in sorted(await store_call(self.store.list_steps, ctx.run_id), key=lambda s: s["round"]):
            rounds.setdefault(saved["step_id"], []).append(saved.get("output") or {})
        evidence = await store_call(self.store.list_evidence, ctx.run_id)
        found = []
        for step_id in dict.fromkeys(step_ids):
            agent = self._agent_of(ctx, step_id)
            outputs = rounds.get(step_id, [])
            summary = "\n\n".join(o["summary"] for o in outputs if o.get("summary"))
            limitation = next((o["limitation"] for o in reversed(outputs) if o.get("limitation")), None)
            if limitation is None and any(o.get("error") for o in outputs[1:]):
                limitation = "A follow-up question to this agent failed, so its answer may be incomplete."
            items = [{"source_id": e["source_id"], "tool": e["tool"]} for e in evidence if e["agent"] == agent]
            if items or summary:
                found.append({"agent": agent, "summary": summary, "limitation": limitation, "evidence": items})
        return found

    def _agent_of(self, ctx: _Run, step_id: str) -> str:
        return next((s.agent or "" for s in ctx.pipeline.steps if s.id == step_id), "")

    # --- the end ----------------------------------------------------------------------------------------------------

    async def _conclude(self, ctx: _Run) -> None:
        progress = ctx.progress
        if progress.failed:
            text = "A step failed after one retry, so the run ended early. What would you like to do next?"
        elif progress.partial:
            text = (f"The run stopped when its {progress.budget_kind} budget ran out, so the result is partial. "
                    "What would you like to do next?")
        else:
            text = "The analysis is ready. What would you like to do next?"
        choices = ctx.pipeline.final_choices
        if progress.stopped:
            choices = tuple(c for c in CHOICES_AFTER_A_PARTIAL_RUN if c in choices) or ("stop",)
        choices = tuple(choice for choice in choices if self._can_choose(choice))
        await self._ask_choice(ctx.run_id, text, choices, partial=progress.partial and not progress.failed, failed=progress.failed)

    async def _ask_choice(self, run_id: str, text: str, choices: tuple[str, ...], *, partial: bool = False, failed: bool = False) -> None:
        question = {"text": text, "choices": [{"id": c, "label": CHOICE_LABELS.get(c, c)} for c in choices]}
        await self._set_state(run_id, "awaiting_choice", choices=list(choices), partial=partial, failed=failed, question=question)

    async def _set_state(self, run_id: str, state: str, **changes: Any) -> None:
        previous = await store_call(self.store.set_run_state, run_id, state, **changes)
        extra = {key: changes[key] for key in ("partial", "failed") if key in changes}
        self._announce(run_id, previous, state, **extra)

    async def _save_workflow(self, run_id: str, workflow: Workflow) -> None:
        await store_call(self.store.save_run_workflow, run_id, workflow.to_json())

    async def _pending_gate(self, run_id: str) -> dict[str, str] | None:
        for gate in await store_call(self.store.list_pending_gates):
            if gate["run_id"] == run_id:
                return {"gate": gate["gate"], "digest": gate["subject_digest"],
                        "how_to_approve": f"Approve it in batonworks Status, or run: baton approve {run_id} {gate['gate']}"}
        return None

    def _announce(self, run_id: str, previous: str | None, state: str, **extra: Any) -> None:
        if self.audit is not None:
            self.audit.write(FLOW_RUN_STATE, run_id=run_id, from_state=previous, to_state=state, **extra)


def _in_write_phase(pipeline: Pipeline, step: Step) -> bool:
    """A step the write phase runs after the user approved the plan (`flow/write_run.py`), not the read waves."""
    return pipeline.writes and (step.runner is not None or step.agent in WRITE_PHASE_AGENTS)
