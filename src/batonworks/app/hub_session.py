"""In-process hub sessions for agents (spec 011, research R1 and R2).

`HubSessions.open(run_id, agent)` connects one in-memory MCP client to the hub's own server and registers the session
with the hub. The agent then plans and calls like an AI client does, so the hub's policy, allowlist, cache, condensing
and audit apply to it (FR-011, FR-050). Nothing here opens a socket or reads a token.
"""
from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any

from mcp import Client
from mcp.server import Server
from mcp.types import CallToolResult, Tool

from ..core.hub_client import HubError, InternalSession, internal_scope
from ..hub.kb import KB_TOOLS
from ..hub.planning.policy import PLAN_ID_ARG, PLAN_TOOL
from ..hub.server import HubRuntime

_PLAN_ID = re.compile(rf'{PLAN_ID_ARG}="([^"]+)"')


class HubSession:
    """One agent's connection. Satisfies `core.hub_client.HubClient`."""

    def __init__(self, client: Client, runtime: HubRuntime, identity: InternalSession) -> None:
        self._client = client
        self._runtime = runtime
        self._identity = identity
        self._plan_id: str | None = None
        self._families: tuple[str, ...] = ()

    async def plan(
        self, task: str, *, families: Sequence[str], steps: Sequence[str] = (), env: str | None = None,
        project: str | None = None, writes: Sequence[str] = (), since: str | None = None, until: str | None = None,
        refresh_caches: bool = False,
    ) -> str:
        servers = self._servers_for(families)
        if refresh_caches:
            writes = [*writes, *self._runtime.cache_refresh_tools(servers)]
        arguments: dict[str, Any] = {
            "task": task, "servers": servers, "steps": list(steps) or [f"{self._identity.agent}: read what the task needs"],
        }
        for key, value in (("env", env), ("project", project), ("since", since), ("until", until)):
            if value is not None:
                arguments[key] = value
        offered = [name for name in writes if name in self._runtime.routes]  # a child that lacks a sync tool is not refused
        if offered:
            arguments["writes"] = offered
        result = await self._call_hub(PLAN_TOOL, arguments)
        text = _text(result)
        match = _PLAN_ID.search(text)
        if result.is_error or match is None:
            raise HubError(f"The hub did not accept the plan: {text[:300]}")
        self._plan_id, self._families = match[1], tuple(families)
        return self._plan_id

    async def list_tools(self) -> list[Tool]:
        prefixes = (*(f"{family}__" for family in self._families), *(f"{name.split('__')[0]}__" for name in KB_TOOLS))
        with internal_scope(self._identity):
            listed = await self._client.list_tools()
        return [tool for tool in listed.tools if tool.name.startswith(prefixes)]

    async def call(self, tool: str, arguments: Mapping[str, object]) -> CallToolResult:
        if self._plan_id is None:
            raise HubError("Call plan() first: the hub allows no call without a plan.")
        return await self._call_hub(tool, {**arguments, PLAN_ID_ARG: self._plan_id})

    async def _call_hub(self, tool: str, arguments: dict[str, Any]) -> CallToolResult:
        with internal_scope(self._identity):
            return await self._client.call_tool(tool, arguments)

    def _servers_for(self, families: Sequence[str]) -> list[str]:
        servers: list[str] = []
        for family in families:
            found = {route.server_id for name, route in self._runtime.routes.items() if name.startswith(f"{family}__")}
            if not found:
                raise HubError(f"No connected child serves the '{family}' tools.")
            servers.extend(sorted(found - set(servers)))
        return servers


class HubSessions:
    """Opens `HubSession`s on the hub's server. `app` builds one and hands it to `flow`."""

    def __init__(self, runtime: HubRuntime, server: Server[Any] | None = None) -> None:
        self._server = server
        self._runtime = runtime

    def attach(self, server: Server[Any]) -> None:
        """The hub server is built after the flow tools that need these sessions: attach it once it exists."""
        self._server = server

    @asynccontextmanager
    async def open(self, run_id: str, agent: str) -> AsyncIterator[HubSession]:
        if self._server is None:
            raise HubError("The hub server is not attached yet.")
        identity = self._runtime.open_internal_session(run_id, agent)
        try:
            async with Client(self._server) as client:
                yield HubSession(client, self._runtime, identity)
        except BaseExceptionGroup as group:
            raise _only_error(group) from None  # the client's task group wraps the agent's own error
        finally:
            self._runtime.close_internal_session(identity)


def _text(result: CallToolResult) -> str:
    return "\n".join(block.text for block in result.content or [] if getattr(block, "type", "") == "text")


def _only_error(error: BaseException) -> BaseException:
    """The one error inside nested exception groups, or the group itself when it holds more than one."""
    while isinstance(error, BaseExceptionGroup) and len(error.exceptions) == 1:
        error = error.exceptions[0]
    return error
