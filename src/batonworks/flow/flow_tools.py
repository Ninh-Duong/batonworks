"""The flow__* MCP tools: start a run, follow it, read its parts, answer its question, cancel it (spec 011).

`FlowTools` is a ToolProvider that `app` attaches to the hub server. There is no tool that approves a gate: a gate is
decided only in batonworks Status or with the `baton` CLI (FR-047), and `flow__answer` takes only the choices a run
offered. A bad argument or an unknown run is a tool error with a short reason, never a stack trace.
"""
from __future__ import annotations

import json
from typing import Any

from mcp.types import CallToolResult, TextContent, Tool

from ..core.settings import JobSettings
from .common import store_call
from .engine import FlowEngine
from .store import JobStore

PARTS = ("report", "evidence", "diff", "workflow")
MAX_SOURCE_IDS = 8
_REQUEST_CHARS = JobSettings().question_max_chars
_PAGE = JobSettings().detail_page_limit


class FlowTools:
    def __init__(self, engine: FlowEngine, store: JobStore) -> None:
        self.engine = engine
        self.store = store

    def tool_definitions(self) -> list[Tool]:
        """The five tools; without `flow__start` when no pipeline can run, so that no client offers one. The others stay:
        a run from before a configuration change can still be read and answered."""
        readiness = self.engine.readiness() if self.engine is not None else {}
        tools = self._definitions(_readiness_note(readiness))
        return tools if self.engine is None or not all(readiness.values()) else [t for t in tools if t.name != "flow__start"]

    def _definitions(self, note: str) -> list[Tool]:
        run_id = {"run_id": {"type": "string"}}
        return [
            _tool("flow__start", "Start a run from the user's request, typed as it is. The Planner chooses a pipeline and the workflow comes back for "
                  "you to show (pipeline, scope, agents in order, budget, gates, and the optional agents that are not available). "
                  "A read-only run then goes on by itself: poll flow__status." + note,
                  {"request": {"type": "string", "minLength": 1, "maxLength": _REQUEST_CHARS}, "project": {"type": "string"},
                   "env": {"type": "string"}}, ("request",), read_only=False),
            _tool("flow__status", "The state of a run: its steps, whether it is partial or failed, the question it asks, and a gate "
                  "that waits for the user.", run_id, ("run_id",), read_only=True),
            _tool("flow__detail", "One part of a run, a page at a time: the report, the evidence (a list, or the pages of some source IDs), "
                  "the workflow, or the diff.",
                  {**run_id, "part": {"type": "string", "enum": list(PARTS)}, "source_ids": {"type": "array", "items": {"type": "string"},
                   "maxItems": MAX_SOURCE_IDS}, "offset": {"type": "integer", "minimum": 0},
                   "limit": {"type": "integer", "minimum": 1, "maximum": 10000, "description": f"Default {_PAGE}."}},
                  ("run_id", "part"), read_only=True),
            _tool("flow__answer", "Answer the question a run asks: one of the offered choices, or the missing input (project, env, window_start, "
                  "window_end, issue_key, ...). A choice that starts another pipeline returns its new run_id.",
                  {**run_id, "choice": {"type": "string"}, "input": {"type": "object"}}, ("run_id",), read_only=False),
            _tool("flow__cancel", "Cancel a run that has not finished.", run_id, ("run_id",), read_only=False),
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        try:
            handler = {"flow__start": self._start, "flow__status": self._status, "flow__detail": self._detail,
                       "flow__answer": self._answer, "flow__cancel": self._cancel}.get(name)
            if handler is None:
                raise ValueError(f"{name} is not a flow tool.")
            return _result(await handler(arguments))
        except KeyError:
            return _result({"error": "Unknown run."}, error=True)
        except ValueError as problem:
            return _result({"error": str(problem)}, error=True)

    # --- the five tools -------------------------------------------------------------------------------------------

    async def _start(self, arguments: dict[str, Any]) -> dict[str, Any]:
        request = _text(arguments, "request", maximum=_REQUEST_CHARS)
        project, env = (_optional_text(arguments, key) for key in ("project", "env"))
        return await self.engine.start(request, project=project, env=env)

    async def _status(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self.engine.status(_text(arguments, "run_id"))

    async def _cancel(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self.engine.cancel(_text(arguments, "run_id"))

    async def _answer(self, arguments: dict[str, Any]) -> dict[str, Any]:
        choice, given = arguments.get("choice"), arguments.get("input")
        if choice is not None and not isinstance(choice, str):
            raise ValueError("'choice' must be text.")
        if given is not None and not isinstance(given, dict):
            raise ValueError("'input' must be an object.")
        return await self.engine.answer(_text(arguments, "run_id"), choice=choice, input=given)

    async def _detail(self, arguments: dict[str, Any]) -> dict[str, Any]:
        run_id, part = _text(arguments, "run_id"), arguments.get("part")
        offset, limit = _page(arguments)
        run = await store_call(self.store.get_run, run_id)
        if part == "report":
            return _paged("report", run["report"], offset, limit, "The run has no report yet.")
        if part == "workflow":
            if run["workflow"] is None:
                raise ValueError("The run has no workflow yet.")
            return {"part": "workflow", "workflow": run["workflow"]}
        if part == "evidence":
            return await self._evidence(run_id, arguments.get("source_ids"), offset, limit)
        if part == "diff":
            try:
                gate = await store_call(self.store.get_gate, run_id, "diff")
            except KeyError:
                raise ValueError("The run has no diff yet: only a ticket-to-pr run makes one, after its Writer finished.") from None
            return _paged("diff", gate["subject"], offset, limit, "The run has no diff yet.")
        raise ValueError(f"'part' must be one of: {', '.join(PARTS)}.")

    async def _evidence(self, run_id: str, source_ids: Any, offset: int, limit: int) -> dict[str, Any]:
        if source_ids is None:
            return {"part": "evidence", "items": await store_call(self.store.list_evidence, run_id)}
        if not isinstance(source_ids, list) or not 0 < len(source_ids) <= MAX_SOURCE_IDS or not all(isinstance(s, str) for s in source_ids):
            raise ValueError(f"'source_ids' must list 1 to {MAX_SOURCE_IDS} source IDs.")
        try:
            pages = [await store_call(self.store.get_evidence_page, run_id, sid, offset=offset, limit=limit) for sid in source_ids]
            return {"part": "evidence", "items": pages}
        except KeyError as missing:
            raise ValueError(f"Unknown source ID {missing}.") from None


def _readiness_note(readiness: dict[str, list[str]]) -> str:
    """Which pipelines can run now, for the description of `flow__start`: a client offers only those."""
    if not readiness:
        return ""
    ready = [name for name, missing in readiness.items() if not missing]
    blocked = [f"{name} (no model for {', '.join(missing)})" for name, missing in readiness.items() if missing]
    return f" Ready pipelines: {', '.join(ready)}." + (f" Not ready, do not offer or start: {'; '.join(blocked)}." if blocked else "")


def _tool(name: str, description: str, properties: dict[str, Any], required: tuple[str, ...], *, read_only: bool) -> Tool:
    schema: dict[str, Any] = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return Tool(name=name, description=description, input_schema=schema, annotations={"readOnlyHint": read_only})


def _text(arguments: dict[str, Any], key: str, *, maximum: int = 200) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{key}' must be text.")
    if len(value) > maximum:
        raise ValueError(f"'{key}' may have at most {maximum} characters.")
    return value


def _optional_text(arguments: dict[str, Any], key: str) -> str | None:
    return _text(arguments, key) if arguments.get(key) is not None else None


def _page(arguments: dict[str, Any]) -> tuple[int, int]:
    offset, limit = arguments.get("offset", 0), arguments.get("limit", _PAGE)
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("'offset' must be a whole number from 0.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10000:
        raise ValueError("'limit' must be a whole number from 1 to 10000.")
    return offset, limit


def _paged(part: str, text: str | None, offset: int, limit: int, missing: str) -> dict[str, Any]:
    if text is None:
        raise ValueError(missing)
    end = min(len(text), offset + limit)
    return {"part": part, "offset": offset, "limit": limit, "content": text[offset:end],
            "next_offset": end if end < len(text) else None}


def _result(payload: dict[str, Any], *, error: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))], is_error=error)
