"""Builds the flow part of the running service: the agent team, the engine and the flow tools (spec 011).

`app` is the only place that knows every part. The sessions need the hub server, which exists only after the tool
providers, so the server is attached afterwards (`FlowWiring.sessions.attach`). A broken skills or pipelines folder must not
stop the gateway: the flow tools are then left out and the reason is logged.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from functools import partial

from ..agents.roster import RosterError, load_roster
from ..core.config import PIPELINES_ROOT
from ..core.projects import ProjectConfig
from ..core.settings import Settings
from ..flow.approvals import WriteExecutor
from ..flow.engine import FlowEngine
from ..flow.flow_tools import FlowTools
from ..flow.gates import GateController
from ..flow.pipelines import PipelineError, load_pipelines
from ..flow.store import JobStore
from ..flow.team import Team
from ..hub.server import HubRuntime
from ..llm.config import AgentConfig
from ..llm.providers import ModelProvider, create_provider, create_team_providers
from .hub_session import HubSessions

_LOG = logging.getLogger(__name__)


@dataclass
class FlowWiring:
    engine: FlowEngine
    tools: FlowTools
    sessions: HubSessions
    gates: GateController  # decided only through batonworks Status or `baton`: it is reachable with the admin token alone


def write_executor(runtime: HubRuntime) -> WriteExecutor:
    """What `flow` runs an approved pending write with: the hub's own call path, as the client `investigation`."""
    return partial(runtime.call_child_tool, client_name="investigation")


def build_flow(
    runtime: HubRuntime, store: JobStore, agent_configs: Mapping[str, AgentConfig], projects: Mapping[str, ProjectConfig],
    settings: Settings, *, provider_factory: Callable[[AgentConfig], ModelProvider] | None = None,
) -> FlowWiring | None:
    """The wiring, or None when the roster or a pipeline file is invalid (QC catches that before a release)."""
    audit = runtime.audit
    audit.add_secrets(config.api_key for config in agent_configs.values() if config and config.api_key)  # masked in the log and in requests
    jobs = settings.jobs
    factory = provider_factory or partial(create_provider, prompt_cache=jobs.prompt_cache, timeout_seconds=jobs.provider_timeout_seconds)
    try:
        roster = load_roster()
        pipelines = load_pipelines(PIPELINES_ROOT, settings.flow)
    except (RosterError, PipelineError) as problem:
        _LOG.warning("flow tools are off: %s", str(problem)[:300])
        return None
    sessions = HubSessions(runtime)
    writer = agent_configs.get("writer")
    team = Team(roster, create_team_providers(dict(agent_configs), factory), sessions.open, projects, limits=jobs,
                redact=audit.redact_content, writer_runner=writer.runner if writer else None, writer_model=writer.model if writer else None)
    engine = FlowEngine(
        store, pipelines, team.agents(), team.plan, projects=projects, audit=audit, closing_seconds=jobs.coordinator_seconds,
        max_window_hours=jobs.max_window_hours, max_active=jobs.max_active, follow_up=team.follow_up,
    )
    gates = GateController(store, engine, wait=timedelta(minutes=settings.flow.gate_wait_minutes))
    return FlowWiring(engine, FlowTools(engine, store), sessions, gates)
