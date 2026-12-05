"""The job tools on the engine: `hub__submit_issue` and its companions run the `investigate` pipeline (spec 011, FR-044).

A job is a run, and its `job_id` is the run ID. The tool names, arguments and result keys are the ones clients already
use; only what is behind them changed. The Planner chooses the readers (no fixed roles), and the Analyst writes the
summary. A job an earlier version stored under its own ID can still be read, and its pending write approvals can still be
decided (`ApprovalMixin`), but it is never run again.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from mcp.types import CallToolResult, TextContent, Tool

from ..core.projects import ProjectConfig, validate_project_env
from ..core.security.dpapi import WINDOWS_ONLY_MESSAGE
from ..core.settings import JobSettings
from ..core.textnorm import parse_window
from ..llm.config import AGENT_NAMES, AgentConfig
from ..llm.providers import PACKAGE_MISSING_MESSAGE, PROVIDER_PACKAGES, provider_package_installed
from .approvals import ApprovalMixin, WriteExecutor
from .common import store_call
from .engine import FlowEngine, TooManyRuns
from .store import TERMINAL_STATES, JobStore

EVENT_PAGE_LIMIT = 100
_DEFAULT_LIMITS = JobSettings()
PIPELINE = "investigate"
RUN_PREFIX = "run_"
ENV_SCHEMA = {"type": "string", "enum": ["dev", "stg", "prod"]}
JOB_ID_SCHEMA = {"job_id": {"type": "string"}}
# (name, description, properties, required, read-only hint) for each job tool the Hub exposes.
JOB_TOOLS: tuple[tuple[str, str, dict[str, Any], tuple[str, ...], bool], ...] = (
    ("hub__list_projects", "List registered project aliases and their allowed environments without local roots.",
     {}, (), True),
    ("hub__submit_issue", "Start an asynchronous issue investigation: the Planner picks the logs, source, Jira, PR and SQL "
     "agents it needs. At most {max_active} investigations run at once; more are refused until one finishes.",
     {"project": {"type": "string"}, "question": {"type": "string"}, "env": ENV_SCHEMA,
      "issue_key": {"type": "string"}, "rcid": {"type": "string"},
      "since": {"type": "string", "format": "date-time"},
      "until": {"type": "string", "format": "date-time"}},
     ("project", "question"), False),
    ("hub__get_job", "Get investigation state, summary, evidence references, and metadata timeline.",
     JOB_ID_SCHEMA, ("job_id",), True),
    ("hub__get_job_detail", "Read one bounded page of a stored, encrypted tool result by job and source ID.",
     {**JOB_ID_SCHEMA, "source_id": {"type": "string"}, "offset": {"type": "integer", "minimum": 0},
      "limit": {"type": "integer", "minimum": 1, "maximum": 10000}},
     ("job_id", "source_id"), True),
    ("hub__provide_job_input", "Supply a validated environment to an investigation waiting for input.",
     {**JOB_ID_SCHEMA, "env": ENV_SCHEMA}, ("job_id", "env"), False),
    ("hub__cancel_job", "Cancel a queued, waiting, or running investigation.",
     JOB_ID_SCHEMA, ("job_id",), False),
)
_UNAVAILABLE = "The investigate pipeline is not available. Check the skills and pipelines folders with scripts/check_agents.py."
_LEGACY_SUMMARY = "This investigation was started by an earlier version and was not run. Submit it again."
_LEGACY_INPUT = "This job was started by an earlier version and cannot continue. Submit the investigation again."
_STEP_EVENTS = {"ok": "agent.completed", "failed": "agent.failed", "running": "agent.started", "queued": "agent.started"}


def object_schema(properties: dict[str, Any], required: tuple[str, ...]) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = list(required)
    schema["additionalProperties"] = False
    return schema


def job_status(run: Mapping[str, Any]) -> str:
    """The job state a client sees for a run: queued, running, awaiting_input, completed, partial, failed or cancelled."""
    state = run["state"]
    if state == "planning":
        return "queued"
    if state in ("running", "awaiting_input", "cancelled"):
        return state
    if state == "awaiting_gate":
        return "awaiting_approval"
    # awaiting_choice and done: the run ended, whatever the user answers to "what next"
    if run.get("report") is not None:
        return "partial" if run["partial"] else "completed"
    return "partial" if run["partial"] and not run["failed"] else "failed"


class CompatJobs(ApprovalMixin):
    """The `hub__*` job tools. `engine` may be None (the flow part could not start); the tools then refuse to submit."""

    def __init__(
        self, *, engine: FlowEngine | None, store: JobStore, execute_write: WriteExecutor, projects: Mapping[str, ProjectConfig],
        agents: Mapping[str, AgentConfig], limits: JobSettings = _DEFAULT_LIMITS,
    ) -> None:
        self.engine, self.store, self.execute_write = engine, store, execute_write
        self.projects, self.agents, self.limits = projects, agents, limits
        self._job_window = timedelta(seconds=limits.max_job_seconds)
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._timers: set[asyncio.Task[None]] = set()

    # --- the MCP surface -----------------------------------------------------------------------------------------

    def tool_definitions(self) -> list[Tool]:
        return [
            Tool(
                name=name, description=description.format(max_active=self.limits.max_active),
                inputSchema=object_schema(properties, required), annotations={"readOnlyHint": read_only},
            )
            for name, description, properties, required, read_only in JOB_TOOLS
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any] | None) -> CallToolResult:
        try:
            value = await self._dispatch(name, arguments or {})
        except (KeyError, ValueError) as exc:
            return CallToolResult(content=[TextContent(type="text", text=str(exc))], is_error=True)
        except Exception as exc:
            return CallToolResult(
                content=[TextContent(type="text", text=f"Hub job request failed ({type(exc).__name__})")], is_error=True,
            )
        if value is None:
            return CallToolResult(content=[TextContent(type="text", text="Unknown Hub job tool")], is_error=True)
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(value, ensure_ascii=False, default=str))])

    async def _dispatch(self, name: str, args: dict[str, Any]) -> Any:
        if name == "hub__list_projects":
            return self.list_projects()
        if name == "hub__submit_issue":
            return await self.submit_issue(**args)
        if name == "hub__get_job":
            return await self.get_job(args["job_id"])
        if name == "hub__get_job_detail":
            return await self.get_job_detail(args["job_id"], args["source_id"], args.get("offset", 0), args.get("limit", self.limits.detail_page_limit))
        if name == "hub__provide_job_input":
            return await self.provide_input(args["job_id"], args["env"])
        if name == "hub__cancel_job":
            return await self.cancel_job(args["job_id"])
        return None

    # --- the jobs ------------------------------------------------------------------------------------------------

    async def submit_issue(
        self, *, project: str, question: str, env: str | None = None, issue_key: str | None = None, rcid: str | None = None,
        since: str | None = None, until: str | None = None,
    ) -> dict[str, str]:
        self._require_encryption()
        engine = self._engine()
        project_config = self.projects.get(project)
        if project_config is None:
            raise ValueError("Project alias is not registered")
        if not isinstance(question, str) or not question.strip() or len(question) > self.limits.question_max_chars:
            raise ValueError(f"question must be non-empty and at most {self.limits.question_max_chars} characters")
        candidate_env = env if env is not None else project_config.default_env
        selected_env = validate_project_env(project_config, candidate_env) if candidate_env is not None else None
        for label, value in (("issue_key", issue_key), ("rcid", rcid)):
            if value is not None and (not isinstance(value, str) or len(value) > 256):
                raise ValueError(f"{label} must be at most 256 characters")
        window = parse_window(since, until, self.limits.max_window_hours)
        given = {"issue_key": issue_key, "rcid": rcid, "window_start": window[0].isoformat() if window else None,
                 "window_end": window[1].isoformat() if window else None}
        try:
            started = await engine.start(question, project=project, env=selected_env, pipeline=PIPELINE,
                                         inputs={key: value for key, value in given.items() if value})
        except TooManyRuns as full:
            raise ValueError(f"The investigation queue is full: {full}") from None
        return {"job_id": started["run_id"], "status": job_status(await store_call(self.store.get_run, started["run_id"]))}

    async def get_job(self, job_id: str) -> dict[str, Any]:
        if not job_id.startswith(RUN_PREFIX):
            return await store_call(self._legacy_job, job_id)
        run = await store_call(self.store.get_run, job_id)
        steps = await store_call(self.store.list_steps, job_id)
        evidence = await store_call(self.store.list_evidence, job_id)
        status = job_status(run)
        job: dict[str, Any] = {
            "job_id": job_id, "created_at": run["created_at"], "updated_at": run["updated_at"], "state": status,
            "summary": self._summary(run, status), "summary_unavailable": False,
            "events": _events(run, status, steps, evidence), "agents": self.agent_status(),
            "evidence_refs": [{"source_id": item["source_id"], "tool": item["tool"], "agent": item["agent"]} for item in evidence],
        }
        if run["state"] == "awaiting_input" and run["question"]:
            job["input_needed"] = run["question"].get("fields", [])
        return job

    async def get_job_detail(self, job_id: str, source_id: str, offset: int, limit: int) -> dict[str, Any]:
        if not job_id.startswith(RUN_PREFIX):
            return await store_call(self.store.get_detail_page, job_id, source_id, offset=offset, limit=limit)
        return await store_call(self.store.get_evidence_page, job_id, source_id, offset=offset, limit=limit)

    async def provide_input(self, job_id: str, env: str) -> dict[str, str]:
        if not job_id.startswith(RUN_PREFIX):
            raise ValueError(_LEGACY_INPUT)
        run = await store_call(self.store.get_run, job_id)
        if run["state"] != "awaiting_input":
            raise ValueError("Job is not waiting for input")
        project = self.projects.get(run["project"] or "")
        if project is None:
            raise ValueError("Project alias is no longer registered")
        validate_project_env(project, env)
        waiting = run["question"]["fields"] if run["question"] else []
        if "env" not in waiting:  # this tool supplies the environment only: an env answer must not change the one the run has
            raise ValueError(f"The job waits for {', '.join(waiting) or 'something else'}, which hub__provide_job_input cannot supply. "
                             "Submit the investigation again with it.")
        await self._engine().answer(job_id, input={"env": env})
        return {"job_id": job_id, "status": job_status(await store_call(self.store.get_run, job_id))}

    async def cancel_job(self, job_id: str) -> dict[str, Any]:
        if not job_id.startswith(RUN_PREFIX):
            return await store_call(self._cancel_legacy, job_id)
        status = job_status(await store_call(self.store.get_run, job_id))
        if status in TERMINAL_STATES:
            return {"job_id": job_id, "cancelled": False, "status": status}
        await self._engine().cancel(job_id)
        return {"job_id": job_id, "cancelled": True, "status": "cancelled"}

    def list_projects(self) -> list[dict[str, Any]]:
        return [_project_entry(project) for project in sorted(self.projects.values(), key=lambda item: item.alias.casefold())]

    def agent_status(self) -> dict[str, dict[str, str | bool | None]]:
        return {name: self._agent_status(config) for name in AGENT_NAMES if (config := self.agents.get(name)) is not None}

    # --- the service ---------------------------------------------------------------------------------------------

    def settle_legacy_jobs(self) -> int:
        """Jobs an earlier version queued, or left waiting for input, cannot run here: they end as failed and say so."""
        settled = 0
        for state in ("queued", "awaiting_input"):
            for job_id in self.store.list_job_ids_by_state(state):
                self.store.save_summary(job_id, _LEGACY_SUMMARY)
                self.store.transition_job(job_id, "failed", event="job.abandoned")
                settled += 1
        return settled

    async def close(self) -> None:
        tasks = [*self._tasks.values(), *self._timers]
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # --- helpers -------------------------------------------------------------------------------------------------

    def _engine(self) -> FlowEngine:
        if self.engine is None or PIPELINE not in self.engine.pipelines:
            raise ValueError(_UNAVAILABLE)
        return self.engine

    def _require_encryption(self) -> None:
        """Refuse new jobs up front where the store cannot encrypt them (DPAPI exists only on Windows)."""
        if not self.store.encryption_available:
            raise ValueError(WINDOWS_ONLY_MESSAGE)

    def _agent_status(self, config: AgentConfig) -> dict[str, str | bool | None]:
        """One agent's readiness; `unavailable` names why it cannot run (`reason` says it in English)."""
        status: dict[str, str | bool | None] = {
            "provider": config.provider, "model": config.model, "configured": bool(config.configured),
            "unavailable": None, "reason": None,
        }
        if not self.store.encryption_available:
            status.update(configured=False, unavailable="windows-only", reason=WINDOWS_ONLY_MESSAGE)
        elif config.configured and config.provider in PROVIDER_PACKAGES and not provider_package_installed(config.provider):
            status.update(configured=False, unavailable="package-missing", reason=PACKAGE_MISSING_MESSAGE)
        return status

    @staticmethod
    def _summary(run: Mapping[str, Any], status: str) -> str | None:
        """The report; for a run that ended with none, the explanation it gave (an unavailable agent, an invalid plan)."""
        if run.get("report") is not None:
            return run["report"]
        if status in TERMINAL_STATES and run["question"]:
            return run["question"]["text"]
        return None

    def _legacy_job(self, job_id: str) -> dict[str, Any]:
        """A job an earlier version stored under its own ID: read as it was."""
        job = self.store.get_job(job_id)
        job["events"] = self.store.list_events(job_id, limit=EVENT_PAGE_LIMIT)
        job["evidence_refs"] = self.store.list_evidence_refs(job_id)
        pending = self.store.get_pending_call(job_id)
        if pending:
            job["pending_approval"] = {"tool_name": pending["tool_name"], "expires_at": pending["expires_at"]}
        job["agents"] = self.agent_status()
        return job

    def _cancel_legacy(self, job_id: str) -> dict[str, Any]:
        state = self.store.get_job(job_id)["state"]
        if state in TERMINAL_STATES:
            return {"job_id": job_id, "cancelled": False, "status": state}
        self.store.transition_job(job_id, "cancelled", event="job.cancelled")
        return {"job_id": job_id, "cancelled": True, "status": "cancelled"}


def _events(run: Mapping[str, Any], status: str, steps: list[dict[str, Any]], evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The metadata timeline of a run in the shape of a job's events: no content, only who did what."""
    def event(name: str, created: str, **fields: Any) -> dict[str, Any]:
        return {"created_at": created, "event": name, "agent": None, "tool": None, "source_id": None, "duration_ms": None,
                "from_state": None, "to_state": None, **fields}

    events = [event("job.created", run["created_at"], to_state="queued")]
    for step in steps:
        name = "job.planned" if step["agent"] == "planner" else _STEP_EVENTS.get(step["state"], "agent.unavailable")
        events.append(event(name, run["updated_at"], agent=step["agent"], duration_ms=step["duration_ms"] or None,
                            tool=(run["workflow"] or {}).get("pipeline") if step["agent"] == "planner" else None))
    events += [event("tool.call.succeeded", run["updated_at"], agent=item["agent"], tool=item["tool"], source_id=item["source_id"]) for item in evidence]
    if status in TERMINAL_STATES:
        events.append(event(f"job.{status}", run["updated_at"], to_state=status))
    return events[:EVENT_PAGE_LIMIT]


def _project_entry(project: ProjectConfig) -> dict[str, Any]:
    entry: dict[str, Any] = {"alias": project.alias, "default_env": project.default_env, "allowed_envs": list(project.allowed_envs)}
    if project.sql:
        entry["sql"] = {
            env: {"default_database": target.default_database, "databases": list(target.databases)} for env, target in project.sql.items()
        }
    return entry
