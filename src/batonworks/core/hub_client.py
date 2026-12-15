"""How agents and flows reach the hub (spec 011, research R1 and R2).

`agents` and `flow` never import `hub`: they hold a `HubClient`, which `app` builds as an in-process MCP session on the
hub's own server. Every call therefore takes the path an AI client's call takes: `hub__plan`, policy, allowlist, cache,
condensing and audit.

An internal session is marked by `InternalSession` in a context variable. The hub only honors one that its own registry
issued (`hub/internal_sessions.py`), and an HTTP or stdio request never runs in a context that holds one.
"""
from __future__ import annotations

import contextvars
import secrets
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from mcp.types import CallToolResult, Tool


class HubError(RuntimeError):
    """A hub call that could not be made: no plan, a refused plan, or a family with no connected child."""


@dataclass(frozen=True)
class InternalSession:
    """One agent's in-process session of a run. The token makes a copy made by hand differ from the issued one."""
    run_id: str
    agent: str
    token: str = field(default_factory=lambda: secrets.token_hex(8), repr=False)


current_internal: contextvars.ContextVar[InternalSession | None] = contextvars.ContextVar(
    "batonworks_internal_session", default=None,
)


@contextmanager
def internal_scope(session: InternalSession) -> Iterator[None]:
    """Run the calls inside the block as `session`; the MCP stream carries the caller's context to the hub's handler."""
    token = current_internal.set(session)
    try:
        yield
    finally:
        current_internal.reset(token)


@runtime_checkable
class HubClient(Protocol):
    """What an agent or a flow may do with the hub."""

    async def plan(
        self, task: str, *, families: Sequence[str], steps: Sequence[str] = (), env: str | None = None,
        project: str | None = None, writes: Sequence[str] = (), since: str | None = None, until: str | None = None,
        refresh_caches: bool = False,
    ) -> str:
        """Declare the work: the child tool families it needs, and the scope. Returns the hub plan ID. `refresh_caches`
        adds to `writes` every tool of those families that only refreshes a local cache (`writes: local_cache`)."""
        ...

    async def list_tools(self) -> list[Tool]:
        """The tools the plan allows: those of its families, and the knowledge base tools."""
        ...

    async def call(self, tool: str, arguments: Mapping[str, object]) -> CallToolResult:
        """Call one tool under the plan. A refusal or a child error is a result with `is_error`, not an exception."""
        ...
