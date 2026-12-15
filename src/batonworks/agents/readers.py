"""The five reader agents (Ticket, Source, Data, Runtime, PR) on the hub client (spec 011, research R1).

A reader plans for its own tool family, is offered only the read-only tools of that family and the knowledge base, and
sees nothing but its prompt and its task: no other agent's output (FR-015). Every tool call goes through the hub, so the
hub's policy and audit apply (FR-011, FR-050). The run budget is a function the caller supplies, so this part never
imports `flow`.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from ..core.hub_client import HubClient, HubError
from ..core.settings import FlowSettings, JobSettings
from ..core.tool_meta import forces_a_sync, may_read_in_a_run, tool_meaning
from ..llm.harness import Exchange
from ..llm.loop import LoopError, StopLoop, minimize_model_content, run_model_loop, validate_tool_call
from ..llm.providers import ModelProvider, ModelToolCall
from .roster import AgentSpec

KB_PREFIX = "kb__"
PLAN_TASK_CHARS = 1500  # the hub refuses a plan task of more than 2000 characters; the whole task still goes to the model
_ERROR_NOTE = "Error: {error}. No result was produced; adjust the call or answer with the evidence you have."
_TOOL_ERROR = "The tool returned an error result:\n{text}"
_FORCED = "a full re-download needs the user's approval, so it is not allowed in a run; use the cached data or say what is missing"
_CACHE_WRITTEN = "A local cache was written: {tool} ran during this run."
_SERVER = re.compile(r"^\[[^\]]* via ([^\]\s]+)\]")  # how the hub starts a child tool's description
_REQUEST_ID = re.compile(r"request_id=([\w:.-]*\w)")  # the hub's "Child MCP call failed. See Hub log request_id=<n>."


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
    max_rounds: int = FlowSettings().max_rounds_per_agent, context_chars: int = JobSettings().context_chars,
    output_tokens: int = JobSettings().provider_output_tokens, result_chars: int = JobSettings().tool_result_chars,
    redactor: Callable[[str], str] | None = None,
) -> ReaderOutcome:
    """Plan, read with the model's tool calls, and answer. `take_call` returns "calls" or "time" when the run budget is spent."""
    try:
        await hub.plan(task.text[:PLAN_TASK_CHARS], families=spec.tool_families, env=task.env, project=task.project, since=task.since,
                       until=task.until, refresh_caches=True)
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
    return ReaderOutcome(loop.text, _limitation(state, loop.exhausted), tuple(state.ids), state.calls, budget_hit=state.hit)


def _limitation(state: _State, exhausted: bool) -> str | None:
    """What the Analyst is told: the notes the run recorded (a failed call, a written cache), then why the answer may be partial."""
    cut = (f"The {state.hit} budget of the run ran out, so this answer is partial." if state.hit
           else "The agent reached its response-round limit." if exhausted else None)
    return " ".join([*state.notes, *([cut] if cut else [])]) or None


def _failure_note(tool: str, description: str | None, text: str) -> str:
    """The sentence for a tool that returned an error: the tool, its server (from the hub's `[feature via server]` description
    of the tool) and the hub's request ID (from `See Hub log request_id=<n>`), each when it is known."""
    server, request = _SERVER.match(description or ""), _REQUEST_ID.search(text)
    where = f" (server {server[1]})" if server else ""
    ident = f" (hub request_id={request[1]})" if request else ""
    return f"The tool {tool}{where} returned an error{ident}, so what it would have shown is missing."


class _State:
    """One reader run: the tool calls it makes, the evidence ids it saved, the notes for the Analyst, and whether the budget stopped it."""

    def __init__(self, spec: AgentSpec, hub: HubClient, tools: list[Any], take_call: Callable[[], str | None],
                 record: Callable[[ReaderEvidence], Awaitable[None]], result_chars: int, redactor: Callable[[str], str] | None) -> None:
        self.spec, self.hub, self.tools, self.take_call, self.record = spec, hub, tools, take_call, record
        self.result_chars, self.redactor = result_chars, redactor
        self.ids: list[str] = []
        self.notes: list[str] = []
        self.calls = 0
        self.hit: str | None = None

    def note(self, sentence: str) -> None:
        if sentence not in self.notes:
            self.notes.append(sentence)

    def is_cache_sync(self, name: str) -> bool:
        """A tool whose child declares it a cache sync: running it writes the local cache."""
        return any(tool.name == name and tool_meaning(tool).get("kind") == "cache_sync" for tool in self.tools)

    def description_of(self, name: str) -> str | None:
        return next((getattr(tool, "description", None) for tool in self.tools if tool.name == name), None)

    async def handle(self, call: ModelToolCall) -> tuple[Exchange, None]:
        try:
            validate_tool_call(call, self.tools)
        except LoopError as error:
            return Exchange(call.call_id, "", _ERROR_NOTE.format(error=error)), None
        if forces_a_sync(call.arguments):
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
            self.note(_failure_note(call.name, self.description_of(call.name), text))
            return Exchange(call.call_id, "", _TOOL_ERROR.format(text=text)), None
        if self.is_cache_sync(call.name):
            self.note(_CACHE_WRITTEN.format(tool=call.name))
        source_id = f"{self.spec.name}-{uuid.uuid4().hex[:8]}" if counted else ""
        if source_id:
            await self.record(ReaderEvidence(source_id, call.name, text))
            self.ids.append(source_id)
        return Exchange(call.call_id, source_id, text), None
