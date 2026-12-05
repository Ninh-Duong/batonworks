"""The five reader agents (Ticket, Source, Data, Runtime, PR) on the hub client (spec 011, research R1).

A reader plans for its own tool family, is offered only the read-only tools of that family and the knowledge base, and
sees nothing but its prompt and its task: no other agent's output (FR-015). Every tool call goes through the hub, so the
hub's policy and audit apply (FR-011, FR-050). The run budget is a function the caller supplies, so this part never
imports `flow`.
"""
from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from ..core.hub_client import HubClient, HubError
from ..core.settings import JobSettings
from ..core.tool_meta import CACHE_SYNC_TOOLS, forces_a_sync, may_read_in_a_run
from ..llm.harness import Exchange
from ..llm.loop import LoopError, StopLoop, minimize_model_content, run_model_loop, validate_tool_call
from ..llm.providers import ModelProvider, ModelToolCall
from .roster import AgentSpec

KB_PREFIX = "kb__"
PLAN_TASK_CHARS = 1500  # the hub refuses a plan task of more than 2000 characters; the whole task still goes to the model
_ERROR_NOTE = "Error: {error}. No result was produced; adjust the call or answer with the evidence you have."
_TOOL_ERROR = "The tool returned an error result:\n{text}"
_FORCED = "a full re-download needs the user's approval, so it is not allowed in a run; use the cached data or say what is missing"


@dataclass(frozen=True)
class ReaderTask:
    """What a reader is asked, and the scope the hub plan enforces."""
    text: str
    project: str | None = None
    env: str | None = None
    since: str | None = None
    until: str | None = None


@dataclass(frozen=True)
class ReaderEvidence:
    source_id: str
    tool: str
    summary: str


@dataclass(frozen=True)
class ReaderOutcome:
    """`failed` is a safe sentence when the reader could not work; `budget_hit` is "calls" or "time"."""
    summary: str
    limitation: str | None
    evidence_ids: tuple[str, ...]
    calls: int
    budget_hit: str | None = None
    failed: str | None = None


async def run_reader(
    spec: AgentSpec, provider: ModelProvider, hub: HubClient, task: ReaderTask, *,
    take_call: Callable[[], str | None], record: Callable[[ReaderEvidence], Awaitable[None]],
    max_rounds: int = JobSettings().specialist_max_rounds, context_chars: int = JobSettings().context_chars,
    output_tokens: int = JobSettings().provider_output_tokens, result_chars: int = JobSettings().tool_result_chars,
    redactor: Callable[[str], str] | None = None,
) -> ReaderOutcome:
    """Plan, read with the model's tool calls, and answer. `take_call` returns "calls" or "time" when the run budget is spent."""
    syncs = sorted(name for name in CACHE_SYNC_TOOLS if name.startswith(tuple(f"{family}__" for family in spec.tool_families)))
    try:
        await hub.plan(task.text[:PLAN_TASK_CHARS], families=spec.tool_families, env=task.env, project=task.project, since=task.since,
                       until=task.until, writes=syncs)
        tools = [tool for tool in await hub.list_tools() if may_read_in_a_run(tool)]
    except HubError as error:
        return ReaderOutcome("", None, (), 0, failed=str(error)[:300])
    if not any(tool.name.startswith(f"{spec.family}__") for tool in tools):
        return ReaderOutcome("", "No connected tools are available for this agent.", (), 0)
    state = _State(spec, hub, tools, take_call, record, result_chars, redactor)
    base = [{"role": "system", "content": spec.prompt},
            {"role": "user", "content": minimize_model_content(task.text, limit=result_chars, redactor=redactor)}]
    try:
        loop = await run_model_loop(provider, base, tools, state.handle, max_rounds=max_rounds, context_chars=context_chars,
                                    output_tokens=output_tokens)
    except Exception as error:
        return ReaderOutcome("", None, tuple(state.ids), state.calls, failed=f"The model request failed ({type(error).__name__}).")
    limitation = (f"The {state.hit} budget of the run ran out, so this answer is partial." if state.hit
                  else "The agent reached its response-round limit." if loop.exhausted else None)
    return ReaderOutcome(loop.text, limitation, tuple(state.ids), state.calls, budget_hit=state.hit)


class _State:
    """One reader run: the tool calls it makes, the evidence ids it saved, and whether the budget stopped it."""

    def __init__(self, spec: AgentSpec, hub: HubClient, tools: list[Any], take_call: Callable[[], str | None],
                 record: Callable[[ReaderEvidence], Awaitable[None]], result_chars: int, redactor: Callable[[str], str] | None) -> None:
        self.spec, self.hub, self.tools, self.take_call, self.record = spec, hub, tools, take_call, record
        self.result_chars, self.redactor = result_chars, redactor
        self.ids: list[str] = []
        self.calls = 0
        self.hit: str | None = None

    async def handle(self, call: ModelToolCall) -> tuple[Exchange, None]:
        try:
            validate_tool_call(call, self.tools)
        except LoopError as error:
            return Exchange(call.call_id, "", _ERROR_NOTE.format(error=error)), None
        if forces_a_sync(call.name, call.arguments):
            return Exchange(call.call_id, "", _ERROR_NOTE.format(error=_FORCED)), None
        counted = not call.name.startswith(KB_PREFIX)
        if counted:
            self.hit = self.take_call()
            if self.hit is not None:
                raise StopLoop
            self.calls += 1
        result = await self.hub.call(call.name, call.arguments)
        text = await asyncio.to_thread(minimize_model_content, result, limit=self.result_chars, redactor=self.redactor)  # off the loop
        if result.is_error:
            return Exchange(call.call_id, "", _TOOL_ERROR.format(text=text)), None
        source_id = f"{self.spec.name}-{uuid.uuid4().hex[:8]}" if counted else ""
        if source_id:
            await self.record(ReaderEvidence(source_id, call.name, text))
            self.ids.append(source_id)
        return Exchange(call.call_id, source_id, text), None
