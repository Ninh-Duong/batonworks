"""Usage policy for direct client calls: a client declares a plan with `hub__plan`, then the Hub refuses
calls that break it.

The rules in `docs/client-rules.md` used to be advisory text that a client could ignore. This module makes
the checkable ones binding for every client:

- no child tool runs without the `hub_plan_id` that `hub__plan` returned;
- only the children the plan names;
- the plan's environment, passed explicitly to tools that take `env`;
- a tool that may write only when the plan lists it (the user asked for it);
- a connection check only after a failed call, or when the plan says the user asked for checks;
- no identical repeat of a call that already succeeded (until `repeat_after_seconds` has passed, when it is set),
  and one retry of a failed one;
- with a playbook (`playbooks/<id>.md`): only its tools, `limit` at most its `max_limit`, and the
  project's log targets (organization, stream, request-ID field) and source project, nothing else.

The plan travels as a `hub_plan_id` argument, not as MCP session state: on current protocol versions a
request carries no lasting session identity. The Hub adds the argument to every tool schema it publishes and
removes it before a call reaches the child. Pure logic: the Hub runtime does the routing and auditing.
"""
from __future__ import annotations

import secrets
import asyncio
import copy
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from ...core.textnorm import parse_window
from .plan_store import (
    tool_meanings,
    DEFAULT_PLAN_TTL_SECONDS,
    read_snapshot_entries,
    restore_execution,
    restore_window,
    restore_workflow,
    serialize_plan,
)
from .workflow import Workflow, WorkflowError
from .workflow_scope import fill_context, source_projects, related_issues
from .workflow_definition import REVIEW_SELECTION

from mcp.types import Tool

from .playbooks import Playbook
from ...core.client_profiles import SessionExecution
from ...core.projects import LogTarget, ProjectConfig, SqlTarget
from ...core.tool_meta import cache_key, is_cache_refresh, is_freshness, picks_a_branch
# Re-exported: server.py and the tests use policy.PLAN_ID_ARG and policy.with_plan_id.
from ..schema_rewrite import PLAN_ID_ARG as PLAN_ID_ARG, with_plan_id as with_plan_id
from ...core.settings import PolicySettings

PLAN_TOOL = "hub__plan"
MAX_TEXT = 2000
MAX_STEPS = 50
# A failed call may be retried once (two attempts in all); a succeeded call is never repeated.
MAX_FAILED_ATTEMPTS = 2
_SUCCEEDED = -1

_PLAN_REQUIRED = (
    f"Call {PLAN_TOOL} first (task, child server IDs, environment, planned steps), then pass the "
    f"{PLAN_ID_ARG} it returns with every call. It also returns the rules for those children."
)


class PolicyRefused(ValueError):
    """An invalid plan; the message is safe to show to the client."""


class NeedsRegistration(PolicyRefused):
    """A playbook searches a project that is not registered yet; `alias` is the name the plan asked for."""

    def __init__(self, alias: str) -> None:
        super().__init__(
            f"Project {alias} is not registered for source search. Tell the user to add the alias to the "
            "mcp-read-source project config and to the Hub's projects config (contracts/mcp-read-source/setup.md); "
            "do not search it by another means."
        )
        self.alias = alias


class Violation(NamedTuple):
    rule: str
    message: str


class CallFacts(NamedTuple):
    """What the policy needs to know about one tool, from the Hub's routes."""

    name: str
    server_id: str
    read_only: bool
    accepts_env: bool
    # What the child's manifest declares for the tool, with `server` and the exposed name of its `cache.sync_tool`.
    meaning: Mapping[str, Any] = {}


@dataclass(frozen=True)
class PlanCatalog:
    """What a plan is checked against: the routed tools, the playbooks, and the registered projects."""

    tools: Mapping[str, CallFacts]
    playbooks: Mapping[str, Playbook] = field(default_factory=dict)
    projects: Mapping[str, ProjectConfig] = field(default_factory=dict)
    max_window_hours: int = 168
    policy_settings: PolicySettings = field(default_factory=PolicySettings)
    # True only for a registered in-process session (research R2): it may plan for the Hub's own tools, `servers: []`.
    internal: bool = False


@dataclass
class Plan:
    plan_id: str
    servers: frozenset[str]
    env: str | None
    writes: frozenset[str]
    connection_checks: bool
    steps: tuple[str, ...]
    playbook: Playbook | None = None
    project: str | None = None
    target: LogTarget | None = None
    task: str = ""
    window: tuple[datetime, datetime] | None = None
    sql_target: SqlTarget | None = None
    # Call key -> number of failed attempts, or _SUCCEEDED once it succeeded.
    seen: dict[str, int] = field(default_factory=dict)
    # Call keys whose child call is running now; reserved before the call, freed by `record`.
    in_flight: set[str] = field(default_factory=set)
    had_failure: bool = False
    # A succeeded call may run again once `repeat_after` seconds of `clock` time have passed; 0 refuses every repeat.
    repeat_after: float = 0.0
    clock: Callable[[], float] = time.monotonic
    # Call key -> clock time of its latest success.
    succeeded_at: dict[str, float] = field(default_factory=dict)
    workflow: Workflow | None = None
    execution: SessionExecution | None = None
    # Project alias -> its allowed environments: what a branch-selector `env` may name (spec 019).
    env_choices: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # The guidance sections already sent to the client (briefing.py).
    briefed: set[str] = field(default_factory=set)


def _env_choices(catalog: PlanCatalog) -> dict[str, tuple[str, ...]]:
    return {alias: tuple(project.allowed_envs) for alias, project in catalog.projects.items()}


_STRING_LIST = {"type": "array", "items": {"type": "string"}}
_PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "task": {"type": "string", "description": "The user's request, in one or two sentences."},
        "rcid": {"type": "string", "description": "Request or correlation ID to trace, when the user gives one (log-errors)."},
        **{name: {"type": "string"} for name in ("issue_key", "pr_url", "service", "query", "glob", "path", "be_project", "db_project", "fe_project", "related_issue_keys", "changed_paths", "baseline_env")},
        "continue_from": {"type": "string", "description": "Same-scope predecessor after the user permits exact additional cache-refresh writes."},
        "servers": {**_STRING_LIST, "minItems": 1, "description": "Child server IDs this task needs (see hub__status)."},
        "env": {"type": "string", "description": "The environment the user named (dev, stg, prod); keep it for the task."},
        "steps": {**_STRING_LIST, "minItems": 1, "maxItems": MAX_STEPS,
                  "description": "The planned calls in order; group independent reads into one hub__batch step."},
        "writes": {**_STRING_LIST, "description": "Tools that may write, only those the user explicitly asked for."},
        "connection_checks": {"type": "boolean",
                              "description": "True only when the user asked to check connections."},
        "playbook": {"type": "string", "description": "The playbook that matches the user's input (listed above)."},
        "project": {"type": "string", "description": "The project alias (see hub__list_projects); log playbooks need it."},
        "since": {"type": "string", "format": "date-time", "description": "UTC window for log/SQL time filters."},
        "until": {"type": "string", "format": "date-time", "description": "UTC window for log/SQL time filters."},
        "confirm_token": {"type": "string",
                          "description": "The token from the offer of playbooks, sent with the playbook the user chose."},
        "confirm_mode": {"type": "string", "enum": ["auto", "plan"],
                         "description": "With the token of a mode offer: the user's choice for this session, auto (plan without "
                                        "asking again) or plan (confirm each plan). Without a token: ask the user again."},
        "client": {"type": "string",
                   "description": "Optional AI client identifier (e.g. antigravity, claude-code, codex, cursor) when MCP clientInfo is generic."},
        "execution_mode": {"type": "string",
                           "description": "Confirmed session execution mode: multi_agent or single_agent."},
        "orchestrate_model": {"type": "string",
                              "description": "Confirmed model for planning, user interaction, and final synthesis."},
        "execute_model": {"type": "string",
                          "description": "Confirmed fast subagent model for bounded tool-execution stages."},
    },
    "required": ["task"],
    "additionalProperties": False,
}
_PLAN_DESCRIPTION = (
    f"Required before any child tool. Pick the playbook that matches the user's input and pass it with the "
    f"project and env; or declare the child server IDs and planned steps yourself. Returns a {PLAN_ID_ARG} to "
    "pass with every later call, the steps to follow, the log targets, and each child's rules. The Hub then "
    "refuses calls outside the plan: other children or tools, another environment, organization, or stream, "
    "a larger limit, undeclared writes, connection checks before a failure, and identical repeats."
)


def plan_tool(playbooks: Mapping[str, Playbook] | None = None) -> Tool:
    """`hub__plan`, its description listing each playbook and when to use it."""
    schema = _PLAN_SCHEMA
    description = _PLAN_DESCRIPTION
    if playbooks:
        listed = "\n".join(f"- {playbook.id}: {playbook.when}" for playbook in playbooks.values())
        description = f"{description}\nPlaybooks:\n{listed}"
        properties = {**schema["properties"], "playbook": {**schema["properties"]["playbook"], "enum": list(playbooks)}}
        schema = {**schema, "properties": properties}
    return Tool(
        name=PLAN_TOOL, description=description, input_schema=schema,
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )


def tool_accepts_env(tool: Tool) -> bool:
    properties = (tool.input_schema or {}).get("properties")
    return isinstance(properties, Mapping) and "env" in properties


def split_plan_id(arguments: Mapping[str, Any]) -> tuple[Any, dict[str, Any]]:
    """(the call's `hub_plan_id`, the arguments the child receives without it)."""
    rest = {key: value for key, value in arguments.items() if key != PLAN_ID_ARG}
    return arguments.get(PLAN_ID_ARG), rest


class PlanBook:
    """Recent plans by ID; the oldest is dropped past `max_plans`. Each plan gets the clock and the repeat window."""

    def __init__(
        self, max_plans: int, *, clock: Callable[[], float] = time.monotonic,
        repeat_after_seconds: float = PolicySettings().repeat_after_seconds,
        persist_path: Path | None = None,
        ttl_seconds: float = DEFAULT_PLAN_TTL_SECONDS,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.max_plans = max_plans
        self.clock = clock
        self.repeat_after_seconds = repeat_after_seconds
        self.persist_path = persist_path
        self.ttl_seconds = ttl_seconds
        self.wall_clock = wall_clock
        self._plans: OrderedDict[str, Plan] = OrderedDict()
        self._created_at: dict[str, float] = {}

    def get(self, plan_id: Any) -> Plan | None:
        plan = self._plans.get(plan_id) if isinstance(plan_id, str) else None
        if plan is not None:
            self._plans.move_to_end(plan_id)
        return plan

    def discard(self, plan_id: str) -> None:
        self._plans.pop(plan_id, None)
        self._created_at.pop(plan_id, None)

    def active_servers(self) -> frozenset[str]:
        """Child server IDs referenced by non-terminal plans currently held in the book."""
        active: set[str] = set()
        for plan in self._plans.values():
            if plan.workflow is None or plan.workflow.stage not in {"finished", "superseded", "blocked"}:
                active.update(plan.servers)
        return frozenset(active)

    def create(
        self, arguments: Mapping[str, Any], catalog: PlanCatalog, *, execution: SessionExecution | None = None,
    ) -> Plan:
        plan = parse_plan(arguments, catalog, f"plan-{secrets.token_hex(16)}")
        plan.execution = execution
        if arguments.get("continue_from") is not None:
            self._continue(plan, arguments["continue_from"], catalog)
        plan.clock = self.clock
        plan.repeat_after = self.repeat_after_seconds
        self._plans[plan.plan_id] = plan
        self._created_at[plan.plan_id] = self.wall_clock()
        while len(self._plans) > self.max_plans:
            evicted_id, _ = self._plans.popitem(last=False)
            self._created_at.pop(evicted_id, None)
        return plan

    def snapshot_entries(self) -> list[dict[str, Any]]:
        """Non-expired metadata snapshots of currently held plans in LRU order."""
        cutoff = self.wall_clock() - self.ttl_seconds
        entries: list[dict[str, Any]] = []
        for plan_id, plan in self._plans.items():
            created = self._created_at.get(plan_id, self.wall_clock())
            if created >= cutoff:
                entries.append(serialize_plan(plan, created))
        return entries

    def load(self, catalog: PlanCatalog, audit: Any = None) -> int:
        """Restore non-expired plan metadata from `persist_path`; corrupt files log and start empty."""
        if self.persist_path is None:
            return 0
        entries = read_snapshot_entries(self.persist_path, self.ttl_seconds, audit=audit, now=self.wall_clock())
        restored = 0
        for entry in entries:
            plan = self._restore_plan(entry, catalog)
            if plan is None:
                continue
            self._plans[plan.plan_id] = plan
            self._created_at[plan.plan_id] = float(entry["created_at"])
            restored += 1
        while len(self._plans) > self.max_plans:
            evicted_id, _ = self._plans.popitem(last=False)
            self._created_at.pop(evicted_id, None)
        return restored

    def _restore_plan(self, entry: dict[str, Any], catalog: PlanCatalog) -> Plan | None:
        plan_id = entry.get("plan_id")
        if not isinstance(plan_id, str) or not plan_id:
            return None
        playbook_id = entry.get("playbook_id")
        playbook = catalog.playbooks.get(playbook_id) if isinstance(playbook_id, str) else None
        if playbook_id is not None and playbook is None:
            return None
        project = entry.get("project") if isinstance(entry.get("project"), str) else None
        env = entry.get("env") if isinstance(entry.get("env"), str) else None
        project_cfg = catalog.projects.get(project) if project is not None else None
        target = project_cfg.logs.get(env) if project_cfg is not None and env is not None else None
        sql_target = project_cfg.sql.get(env) if project_cfg is not None and env is not None else None
        servers = frozenset(s for s in (entry.get("servers") or ()) if isinstance(s, str))
        writes = frozenset(w for w in (entry.get("writes") or ()) if isinstance(w, str))
        steps = tuple(s for s in (entry.get("steps") or ()) if isinstance(s, str))
        if not servers:
            return None
        try:
            window = restore_window(entry.get("window"))
            workflow = restore_workflow(entry.get("workflow"), playbook, catalog, target)
        except (TypeError, ValueError):
            return None
        return Plan(
            plan_id, servers, env, writes, bool(entry.get("connection_checks", False)), steps,
            playbook, project, target, task=str(entry.get("task") or ""), window=window,
            sql_target=sql_target, had_failure=bool(entry.get("had_failure", False)),
            repeat_after=self.repeat_after_seconds, clock=self.clock,
            workflow=workflow, execution=restore_execution(entry.get("execution")), env_choices=_env_choices(catalog),
            briefed={name for name in (entry.get("briefed") or ()) if isinstance(name, str)},
        )

    def _continue(self, plan: Plan, previous_id: Any, catalog: PlanCatalog) -> None:
        previous = self.get(previous_id)
        if previous is None or previous.workflow is None or plan.workflow is None:
            raise PolicyRefused("Continuation needs a known workflow plan; restart or eviction cannot be resumed.")
        old = previous.workflow
        if old.lock.locked() or old.stage in {"finished", "superseded", "blocked"}:
            raise PolicyRefused("Cannot continue an active, blocked, finished or superseded workflow.")
        if previous.task != plan.task or previous.playbook.id != plan.playbook.id:
            raise PolicyRefused("Continuation must keep the same task and playbook.")
        if old.context != plan.workflow.context or previous.servers != plan.servers or previous.connection_checks != plan.connection_checks:
            raise PolicyRefused("Continuation must keep exactly the predecessor's scope/context.")
        if previous.execution is not None:
            if plan.execution is not None and plan.execution != previous.execution:
                raise PolicyRefused("Continuation must keep the confirmed session execution setup.")
            plan.execution = previous.execution
        if not previous.writes <= plan.writes:
            raise PolicyRefused("Continuation may only add cache-refresh write permissions.")
        added = plan.writes - previous.writes
        if not added or not all(_refreshes(catalog, name) for name in added):
            raise PolicyRefused("Continuation must add only explicitly permitted cache-refresh tools.")
        plan.workflow = copy.copy(old)
        plan.workflow.lock = asyncio.Lock()
        plan.workflow.context = dict(old.context)
        plan.workflow.receipts = dict(old.receipts)
        plan.workflow.decisions = copy.deepcopy(old.decisions)
        plan.seen, plan.succeeded_at, plan.had_failure = dict(previous.seen), dict(previous.succeeded_at), previous.had_failure
        plan.briefed = set(previous.briefed)
        old.stage = "superseded"


def parse_plan(arguments: Mapping[str, Any], catalog: PlanCatalog, plan_id: str) -> Plan:
    """Validate `hub__plan` arguments against the Hub's tools, playbooks, and projects; PolicyRefused says the fix."""
    task = _text(arguments.get("task"), "task")
    playbook = _playbook(arguments, catalog)
    servers = _servers(arguments, catalog, playbook)
    steps = _steps(arguments, playbook)
    project, env, target, sql_target = _scope(arguments, catalog, playbook)
    writes = _strings(arguments.get("writes", []), "writes")
    for name in writes:
        facts = catalog.tools.get(name)
        if facts is None or facts.read_only or facts.server_id not in servers:
            raise PolicyRefused(f"'writes' may list only tools that may write, from the planned servers: {name}.")
        if playbook is not None and name not in playbook.tools:
            raise PolicyRefused(f"'writes' may list only tools of playbook {playbook.id}: {name}.")
    checks = arguments.get("connection_checks", False)
    if not isinstance(checks, bool):
        raise PolicyRefused("'connection_checks' must be true or false.")
    try:
        window = parse_window(arguments.get("since"), arguments.get("until"), catalog.max_window_hours)
    except ValueError as exc:
        raise PolicyRefused(str(exc)) from exc
    plan = Plan(plan_id, frozenset(servers), env, frozenset(writes), checks, steps, playbook, project, target, task=task, window=window,
                sql_target=sql_target, env_choices=_env_choices(catalog))
    _attach_workflow(plan, arguments, catalog)
    return plan


def _attach_workflow(plan: Plan, arguments: Mapping[str, Any], catalog: PlanCatalog) -> None:
    if plan.playbook is None or not plan.playbook.workflow or catalog.policy_settings.mode != "enforce":
        return
    settings = catalog.policy_settings
    try:
        inputs = {key: value for key, value in arguments.items()
                  if key in {"rcid", "issue_key", "pr_url", "service", "query", "glob", "path", "since", "until"} | REVIEW_SELECTION}
        if plan.project is not None:
            inputs["project"] = plan.project
        if plan.env is not None:
            inputs["env"] = plan.env
        context = fill_context({}, inputs, settings.workflow_input_max_chars, catalog.max_window_hours)
    except WorkflowError as exc:
        raise PolicyRefused(str(exc)) from None
    plan.workflow = Workflow(
        plan.playbook.workflow, context, settings.workflow_max_receipts, settings.workflow_max_limit,
        settings.workflow_input_max_chars, catalog.max_window_hours, meanings=tool_meanings(catalog),
    )
    provide_workflow_input(plan, {}, catalog)


def provide_workflow_input(plan: Plan, inputs: dict[str, Any], catalog: PlanCatalog) -> None:
    """Validate a candidate completely before committing any fill-once context or plan scope."""
    from dataclasses import replace

    workflow = plan.workflow
    try:
        context = workflow.input_context(inputs)
        validate_source_roles(workflow, context, catalog)
        project = catalog.projects.get(context.get("project"))
        if context.get("project") and project is None:
            raise WorkflowError("Project is not registered; do not bypass it with filesystem tools.")
        if project is not None:
            env = context.get("env") or project.default_env
            if env is not None and env not in project.allowed_envs:
                raise WorkflowError("Environment is not allowed for this project.")
            if env is not None:
                context["env"] = env
            target = project.logs.get(env)
            if target is not None:
                context.update(organization=target.organization, stream=target.stream, field=target.rcid_field)
        _check_source_envs(context, catalog)
        candidate = replace(workflow, context=context)
        candidate.provide_input({})
    except WorkflowError as exc:
        raise PolicyRefused(str(exc)) from None
    workflow.context, workflow.stage = candidate.context, candidate.stage
    plan.project, plan.env, plan.window = context.get("project"), context.get("env"), workflow.window
    plan.target = project.logs.get(plan.env) if project else None
    plan.sql_target = project.sql.get(plan.env) if project else None


def _check_source_envs(context: dict[str, Any], catalog: PlanCatalog) -> None:
    """Every selected source alias allows the target (the plan's env) and the baseline environment, so a review never
    gets stuck on a branch its project does not declare (spec 019)."""
    for key in ("env", "baseline_env"):
        env = context.get(key)
        for alias in sorted(source_projects(context)) if env is not None else ():
            if env not in catalog.projects[alias].allowed_envs:
                raise WorkflowError(f"Source alias {alias} does not allow the environment '{env}'; plan again with an "
                                    "environment every selected alias allows, or select another alias.")


def validate_source_roles(workflow: Workflow, context: dict[str, Any], catalog: PlanCatalog) -> None:
    if source_projects(context) and not workflow.definition.multi_source:
        raise WorkflowError("Role-based sources require an explicitly multi-source workflow.")
    if source_projects(context) - set(catalog.projects):
        raise WorkflowError("A selected source alias is not registered; confirm registered aliases without reading raw folders.")
    if context.get("related_issue_keys") and not workflow.definition.multi_ticket:
        raise WorkflowError("Related ticket selection requires an explicitly multi-ticket workflow.")
    if context.get("changed_paths") and not any("changed_paths" in node.get("requires", ()) for node in workflow.definition.nodes.values()):
        raise WorkflowError("Changed-path selection requires a change-review workflow.")
    primary = str(context.get("issue_key", "")).rstrip("/").split("/")[-1].split("?")[0].split("#")[0].upper()
    if primary in related_issues(context):
        raise WorkflowError("The primary ticket must not be repeated in related_issue_keys.")


def _playbook(arguments: Mapping[str, Any], catalog: PlanCatalog) -> Playbook | None:
    name = arguments.get("playbook")
    if name is None:
        return None
    if name not in catalog.playbooks:
        raise PolicyRefused(f"'playbook' must be one of: {', '.join(catalog.playbooks) or 'none'}.")
    return catalog.playbooks[name]


def _servers(arguments: Mapping[str, Any], catalog: PlanCatalog, playbook: Playbook | None) -> list[str]:
    """The planned children: those given, else the playbook's; each known, and within the playbook."""
    known = sorted({facts.server_id for facts in catalog.tools.values()})
    given = arguments.get("servers")
    if catalog.internal and given == [] and playbook is None:
        return []
    servers = _strings(given, "servers") if given is not None or playbook is None else list(playbook.servers)
    allowed = known if playbook is None else [server for server in playbook.servers if server in known]
    unknown = [server for server in servers if server not in allowed]
    if not servers or unknown:
        raise PolicyRefused(f"'servers' must name connected child server IDs from: {', '.join(allowed) or 'none'}.")
    return servers


def _steps(arguments: Mapping[str, Any], playbook: Playbook | None) -> tuple[str, ...]:
    if playbook is not None and arguments.get("steps") is None:
        return (f"Follow playbook {playbook.id}.",)
    steps = _strings(arguments.get("steps"), "steps")
    if not steps or len(steps) > MAX_STEPS:
        raise PolicyRefused(f"'steps' must list 1 to {MAX_STEPS} planned calls.")
    return tuple(steps)


def _scope(
    arguments: Mapping[str, Any], catalog: PlanCatalog, playbook: Playbook | None,
) -> tuple[str | None, str | None, LogTarget | None, SqlTarget | None]:
    """(project alias, environment, log target, optional sql hints), checked against project & playbook."""
    env = arguments.get("env")
    env = _text(env, "env") if env is not None else None
    alias = arguments.get("project")
    needs_logs = playbook is not None and "logs" in playbook.needs
    needs_source = playbook is not None and "source" in playbook.needs
    if alias is None:
        if playbook is not None and playbook.workflow:
            return None, env, None, None
        if needs_logs or needs_source:
            raise PolicyRefused(f"Playbook {playbook.id} needs 'project': one of {', '.join(catalog.projects) or 'none'}.")
        return None, env, None, None
    project = catalog.projects.get(_text(alias, "project"))
    if project is None and needs_source:
        raise NeedsRegistration(_text(alias, "project"))
    if project is None:
        raise PolicyRefused(f"'project' must be one of: {', '.join(catalog.projects) or 'none (none registered)'}.")
    env = env or project.default_env
    if playbook is not None and playbook.workflow:
        if env is not None and env not in project.allowed_envs:
            raise PolicyRefused("Environment is not allowed for this project.")
        return project.alias, env, project.logs.get(env), project.sql.get(env)
    if env is None or env not in project.allowed_envs:
        raise PolicyRefused(f"'env' must be one of {', '.join(project.allowed_envs)} for project {project.alias}.")
    target = project.logs.get(env)
    if needs_logs and target is None:
        raise PolicyRefused(
            f"Project {project.alias} has no log targets for {env}. Ask the user to add logs.{env} (organization, "
            "stream, rcid_field) for it in config/private/projects.json; do not discover them yourself."
        )
    return project.alias, env, target, project.sql.get(env)


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise PolicyRefused(f"'{name}' must be a non-empty string of at most {MAX_TEXT} characters.")
    return value.strip()


def _strings(value: Any, name: str) -> list[str]:
    if not isinstance(value, list):
        raise PolicyRefused(f"'{name}' must be a list of strings.")
    return [_text(item, name) for item in value]


def missing_plan(plan_id: Any) -> Violation:
    if plan_id is None:
        return Violation("no_plan", _PLAN_REQUIRED)
    return Violation("unknown_plan", f"Unknown or expired {PLAN_ID_ARG}. {_PLAN_REQUIRED}")


def check(
    plan: Plan | None, facts: CallFacts, arguments: Mapping[str, Any], health_tools: frozenset[str],
    plan_id: Any = None, *, builtin_tools: frozenset[str] = frozenset(),
) -> Violation | None:
    """The first rule this call breaks, or None. `arguments` excludes `hub_plan_id`."""
    if plan is None:
        return missing_plan(plan_id)
    if facts.name not in builtin_tools:
        if facts.server_id not in plan.servers:
            return Violation("server", f"{facts.name} belongs to {facts.server_id}, which the plan does not name. "
                                       f"Call {PLAN_TOOL} again if the task needs it.")
        for rule_check in (_check_playbook, _check_env, _check_target):
            violation = rule_check(plan, facts, arguments)
            if violation is not None:
                return violation
        if not facts.read_only and facts.name not in plan.writes:
            return Violation("write", f"{facts.name} may write and the plan does not list it in 'writes'. "
                                      "Write only what the user asked for.")
        if facts.name in health_tools and not (plan.had_failure or plan.connection_checks):
            return Violation("health_check", f"{facts.name} is a connection check: use it only to explain a failed "
                                             "call, or when the user asked to check connections.")
    key = cache_key(facts.name, dict(arguments))
    if key is not None and key in plan.in_flight:
        return Violation("repeat", f"{facts.name} is already running with these arguments in this plan. "
                                   "Wait for its result.")
    outcome = plan.seen.get(key) if key is not None else None
    if outcome == _SUCCEEDED and not _repeat_allowed(plan, key):
        return Violation("repeat", f"{facts.name} already ran with these arguments in this plan. Reuse that result.")
    if outcome is not None and outcome >= MAX_FAILED_ATTEMPTS:
        return Violation("retry", f"{facts.name} already failed {outcome} times with these arguments. "
                                  "Report the failure instead of retrying.")
    return None


def _repeat_allowed(plan: Plan, key: str | None) -> bool:
    """True when a succeeded call may run again: the plan's repeat window is set and has passed since its success."""
    if key is None or plan.repeat_after <= 0 or key not in plan.succeeded_at:
        return False
    return plan.clock() - plan.succeeded_at[key] >= plan.repeat_after


def _check_env(plan: Plan, facts: CallFacts, arguments: Mapping[str, Any]) -> Violation | None:
    """A tool that takes `env` gets the plan's environment on every call of a plan that has one. An `env` the child declares
    as the `branch` entity follows its own rule (`_check_branch_env`)."""
    if picks_a_branch(facts.meaning):
        return _check_branch_env(plan, facts, arguments)
    if plan.env is None:
        return None
    if "env" not in arguments:
        return Violation("env", f"Pass env='{plan.env}' to {facts.name}, the environment of the plan.") if facts.accepts_env else None
    if arguments["env"] != plan.env:
        return _switched_env(plan)
    return None


def _check_branch_env(plan: Plan, facts: CallFacts, arguments: Mapping[str, Any]) -> Violation | None:
    """A source read names its git branch by an environment that the call's project allows (spec 019); a project the Hub
    does not register may use only the plan's environment."""
    if "branch" in arguments:
        return Violation("env", "Name the branch by its environment with env; a raw branch argument is not allowed.")
    env = arguments.get("env")
    if env is None:
        needed = plan.env is not None and facts.accepts_env
        return Violation("env", f"Pass env='{plan.env}' to {facts.name}, the environment of the plan.") if needed else None
    project = arguments.get("project")
    allowed = plan.env_choices.get(project) if isinstance(project, str) else None
    if allowed is None:
        return _switched_env(plan) if plan.env is not None and env != plan.env else None
    if env not in allowed:
        return Violation("env", f"Project '{project}' allows the environments: {', '.join(allowed) or 'none'}. "
                                "Ask the user before reading another.")
    return None


def _switched_env(plan: Plan) -> Violation:
    return Violation("env", f"The plan's environment is '{plan.env}'. Do not switch environments on your "
                            f"own; call {PLAN_TOOL} again if the user asked for another.")


def _check_playbook(plan: Plan, facts: CallFacts, arguments: Mapping[str, Any]) -> Violation | None:
    playbook = plan.playbook
    if playbook is None:
        return None
    if facts.name not in playbook.tools:
        return Violation("playbook_tool", f"{facts.name} is not a tool of playbook {playbook.id}: use "
                                          f"{', '.join(playbook.tools)}.")
    limit = arguments.get("limit")
    number = _limit_number(limit)
    if playbook.max_limit is not None and number is not None and number > playbook.max_limit:
        return Violation("limit", f"limit {limit} is above {playbook.max_limit}, the most playbook {playbook.id} "
                                  "allows. Start narrow (50) and widen the time window instead.")
    return None


def _limit_number(limit: Any) -> float | None:
    """A `limit` argument as a number: a number, or a string that holds one; anything else is None."""
    if isinstance(limit, bool):
        return None
    if isinstance(limit, (int, float)):
        return limit
    try:
        return float(limit.strip()) if isinstance(limit, str) else None
    except ValueError:
        return None


_TARGET_ARGS = (("organization", "organization"), ("stream", "stream"), ("field", "rcid_field"))


def _refreshes(catalog: PlanCatalog, name: str) -> bool:
    """A cache refresh or the freshness probe: what a continued plan may add to its writes."""
    meaning = catalog.tools[name].meaning if name in catalog.tools else {}
    return is_cache_refresh(meaning) or is_freshness(meaning)


def _check_target(plan: Plan, facts: CallFacts, arguments: Mapping[str, Any]) -> Violation | None:
    """The plan's log targets and source project, when it has them, are the only ones a call may name."""
    expected = {}
    if plan.target is not None:
        expected = {arg: getattr(plan.target, attr) for arg, attr in _TARGET_ARGS}
    multi_source = plan.workflow is not None and plan.workflow.definition.multi_source
    if multi_source and "project" in (facts.meaning.get("entities") or {}).values():
        if arguments.get("project") not in source_projects(plan.workflow.context):
            return Violation("target", "Use only the selected source aliases of this review.")
    elif plan.project is not None:
        expected["project"] = plan.project
    for arg, value in expected.items():
        if arg in arguments and arguments[arg] != value:
            return Violation("target", f"Pass {arg}='{value}' to {facts.name}, as the plan's targets say.")
    return None


def check_batch(
    plan: Plan | None, calls: Iterable[tuple[CallFacts, Mapping[str, Any]]], health_tools: frozenset[str],
    plan_id: Any = None, *, builtin_tools: frozenset[str] = frozenset(),
) -> tuple[int, Violation] | None:
    """The first (1-based index, violation) in a batch, counting a repeat inside the batch too."""
    keys: set[str] = set()
    for index, (facts, arguments) in enumerate(calls, 1):
        violation = check(plan, facts, arguments, health_tools, plan_id, builtin_tools=builtin_tools)
        key = cache_key(facts.name, dict(arguments))
        if violation is None and key is not None and key in keys:
            violation = Violation("repeat", f"{facts.name} appears twice with the same arguments.")
        if violation is not None:
            return index, violation
        if key is not None:
            keys.add(key)
    return None


def reserve(plan: Plan | None, name: str, arguments: Mapping[str, Any]) -> None:
    """Mark a checked call as running, so an identical call that arrives meanwhile is refused (no await between
    `check` and `reserve`). `record` frees it."""
    key = cache_key(name, dict(arguments)) if plan is not None else None
    if key is not None:
        plan.in_flight.add(key)


def record_unfinished(plan: Plan | None, calls: Iterable[tuple[str, Mapping[str, Any]]]) -> None:
    """A call reserved but never recorded (cancelled before it started, timed out) counts as a failed attempt."""
    for name, arguments in calls:
        if plan is not None and cache_key(name, dict(arguments)) in plan.in_flight:
            record(plan, name, arguments, False)


def record(plan: Plan | None, name: str, arguments: Mapping[str, Any], ok: bool) -> None:
    """Remember a call's outcome: a success blocks its repeat until the window passes; a failure allows checks."""
    if plan is None:
        return
    key = cache_key(name, dict(arguments))
    if key is not None:
        plan.in_flight.discard(key)
        _record_outcome(plan, key, ok)
    if not ok:
        plan.had_failure = True


def _record_outcome(plan: Plan, key: str, ok: bool) -> None:
    """A success starts its repeat window. A failed repeat that the window permitted clears that success and counts
    as a failure, so the retry limit applies to the key again (F4). A failure while a repeat is refused changes
    nothing."""
    if ok:
        plan.seen[key] = _SUCCEEDED
        plan.succeeded_at[key] = plan.clock()
    elif plan.seen.get(key) == _SUCCEEDED:
        if _repeat_allowed(plan, key):
            plan.succeeded_at.pop(key, None)
            plan.seen[key] = 1
    else:
        plan.seen[key] = plan.seen.get(key, 0) + 1


def _scope_lines(plan: Plan) -> list[str]:
    """The playbook's limits and steps, and the targets/SQL hints to pass, for the `hub__plan` answer."""
    lines = []
    if plan.project is not None:
        lines.append(f"Project: {plan.project} (pass project='{plan.project}' to source tools).")
    if plan.target is not None:
        lines.append(
            f"Log targets for {plan.env}: organization='{plan.target.organization}', stream='{plan.target.stream}', "
            f"field='{plan.target.rcid_field}'. Use exactly these; do not list organizations or streams."
        )
    if plan.sql_target is not None:
        parts = []
        if plan.sql_target.default_database:
            parts.append(f"default_database='{plan.sql_target.default_database}'")
        if plan.sql_target.databases:
            parts.append("databases=[" + ", ".join(plan.sql_target.databases) + "]")
        if parts:
            lines.append(f"SQL hints for {plan.env}: {'; '.join(parts)}.")
    playbook = plan.playbook
    if playbook is not None:
        limit = f"; limit at most {playbook.max_limit}" if playbook.max_limit is not None else ""
        lines.append(f"Playbook {playbook.id}: only these tools: {', '.join(playbook.tools)}{limit}.")
        if plan.workflow is not None and any(plan.workflow.meaning(tool).get("scope", {}).get("limit") for tool in playbook.tools):
            lines.append(f"Log searches: pass an explicit limit, at most {plan.workflow.max_limit}.")
    return lines


def plan_summary(plan: Plan, tools_by_server: Mapping[str, list[str]], contracts: Mapping[str, str]) -> str:
    """The text `hub__plan` returns: the allowed tools and the enforced rules, then the playbook and each child's
    contract. A plan with a workflow gets those last two in parts, when a stage needs them (briefing.py)."""
    lines = [
        f"Plan accepted. Pass {PLAN_ID_ARG}=\"{plan.plan_id}\" with every call of this task, "
        "including hub__batch.",
        f"Environment: {plan.env or 'not set (child defaults)'}.",
        f"Writes allowed: {', '.join(sorted(plan.writes)) or 'none'}.",
        *(
            [
                f"Session execution ({plan.execution.client}): mode={plan.execution.mode}, "
                f"orchestrate={plan.execution.orchestrate_model}, execute={plan.execution.execute_model}."
            ]
            if plan.execution is not None else []
        ),
        "Enforced: only these children; the plan's environment; no undeclared writes; connection checks only "
        "after a failed call; no identical repeats. Batch independent reads with hub__batch.",
    ]
    lines.extend(_scope_lines(plan))
    if plan.window is not None:
        since_iso = plan.window[0].isoformat()
        until_iso = plan.window[1].isoformat()
        lines.append(f"Time window: {since_iso} to {until_iso} (UTC). Use exactly this window for every log and SQL time filter.")
    if plan.workflow is not None:
        lines.append("The Hub sends a child's rules and an included playbook with the answer that enters a stage using them.")
        return "\n".join(lines)
    if plan.playbook is not None:
        lines.append(f"\n# Playbook {plan.playbook.id}\n\n{plan.playbook.full_text()}")
    for server_id in sorted(plan.servers):
        lines.append(f"\n## {server_id}")
        if plan.playbook is None:
            lines.append(f"Tools: {', '.join(tools_by_server.get(server_id, []))}")
        if contracts.get(server_id):
            lines.append(contracts[server_id])
    return "\n".join(lines)
