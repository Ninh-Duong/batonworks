"""Builds the flow part of the running service: the agent team, the engine and the flow tools (spec 011).

`app` is the only place that knows every part. The sessions need the hub server, which exists only after the tool
providers, so the server is attached afterwards (`FlowWiring.sessions.attach`). A broken skills or pipelines folder must not
stop the gateway: the flow tools are then left out and the reason is logged.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from ..agents.roster import RosterError, load_roster
from ..core.config import PIPELINES_ROOT
from ..core.projects import ProjectConfig
from ..core.settings import Settings
from ..flow.engine import FlowEngine
from ..flow.flow_tools import FlowTools
from ..flow.pipelines import PipelineError, load_pipelines
from ..flow.store import JobStore
from ..flow.team import Team
from ..flow.tools import create_provider, create_team_providers
from ..hub.server import HubRuntime
from ..llm.config import AgentConfig
from ..llm.providers import ModelProvider
from .hub_session import HubSessions

_LOG = logging.getLogger(__name__)


@dataclass
class FlowWiring:
    engine: FlowEngine
    tools: FlowTools
    sessions: HubSessions


def build_flow(
    runtime: HubRuntime, store: JobStore, agent_configs: Mapping[str, AgentConfig], projects: Mapping[str, ProjectConfig],
    settings: Settings, *, provider_factory: Callable[[AgentConfig], ModelProvider] = create_provider,
) -> FlowWiring | None:
    """The wiring, or None when the roster or a pipeline file is invalid (QC catches that before a release)."""
    try:
        roster = load_roster()
        pipelines = load_pipelines(PIPELINES_ROOT, settings.flow)
    except (RosterError, PipelineError) as problem:
        _LOG.warning("flow tools are off: %s", str(problem)[:300])
        return None
    sessions = HubSessions(runtime)
    team = Team(roster, create_team_providers(dict(agent_configs), provider_factory), sessions.open, projects)
    engine = FlowEngine(
        store, pipelines, team.agents(), team.plan, projects=projects, audit=runtime.audit,
        max_window_hours=settings.jobs.max_window_hours, max_active=settings.jobs.max_active,
    )
    return FlowWiring(engine, FlowTools(engine, store), sessions)
