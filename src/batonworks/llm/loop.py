"""The bounded model and tool loop that every agent runs on (spec 011 T065; moved here from `agents/specialists.py`).

`run_model_loop` asks the model, hands each tool call it requests to a function the caller supplies, puts the answers
back into the conversation, and repeats for at most `max_rounds`. The loop knows nothing about hubs, children or roles:
the caller decides what a tool call is. Older tool results are cleared, never the evidence IDs, until the conversation fits
`context_chars`. `minimize_model_content` is what keeps secrets and personal data out of a provider request.
"""
from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft202012Validator
from mcp.types import CallToolResult, TextContent

from ..core.audit import SENSITIVE_FIELD_RE, SUMMARY_REDACTION_MARGIN, redact
from ..core.settings import FlowSettings, JobSettings
from .harness import ContextBudget, Exchange
from .providers import ModelProvider, ModelToolCall, ModelTurn

MAX_TOOL_RESULT_CHARS = JobSettings().tool_result_chars
_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")


class LoopError(RuntimeError):
    """Safe failure of one tool call: the message goes back to the model as the tool's answer."""


class StopLoop(Exception):
    """Raised by a call handler to end the loop at once, keeping what the loop has so far (for example a spent budget)."""


@dataclass
class _Round:
    """One model turn and the exchanges of its tool calls, in call order."""
    turn: ModelTurn
    exchanges: list[Exchange]


@dataclass
class LoopOutcome:
    """The model's last text, what the caller recorded for each tool call, and whether the rounds ran out."""
    text: str = ""
    records: list[Any] = field(default_factory=list)
    exhausted: bool = False
    stopped: bool = False  # a handler raised StopLoop


HandleCall = Callable[[ModelToolCall], Awaitable[tuple[Exchange, Any]]]


async def run_model_loop(
    provider: ModelProvider, base: list[dict[str, Any]], tools: list[Any], handle_call: HandleCall, *,
    max_rounds: int = FlowSettings().max_rounds_per_agent, context_chars: int = JobSettings().context_chars,
    output_tokens: int = JobSettings().provider_output_tokens,
) -> LoopOutcome:
    """Run up to `max_rounds` model turns. A turn with no tool call ends the loop with its text.

    `handle_call` returns the exchange to show the model and a record for the caller; it must turn a failed call into an
    error exchange rather than raise. Only a provider error, or StopLoop from the handler, ends the loop early.
    """
    rounds: list[_Round] = []
    outcome = LoopOutcome()
    for _ in range(max_rounds):
        turn = await provider.complete(_transcript(base, rounds, context_chars), tools, max_output_tokens=output_tokens)
        if not turn.tool_calls:
            outcome.text = turn.text.strip()
            return outcome
        exchanges: list[Exchange] = []
        try:
            for call in turn.tool_calls:
                exchange, record = await handle_call(call)
                exchanges.append(exchange)
                outcome.records.append(record)
        except StopLoop:
            outcome.stopped = True
            return outcome
        rounds.append(_Round(turn, exchanges))
    outcome.exhausted = True
    return outcome


def json_object(text: str) -> dict[str, Any] | None:
    """The JSON object in a model's answer (words or a code fence around it are ignored), or None when there is none."""
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start:end + 1]) if 0 <= start < end else None
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def validate_tool_call(call: ModelToolCall, tools: list[Any]) -> Any:
    """The offered tool the call names, with its arguments checked against the tool's schema; else a LoopError."""
    tool = next((item for item in tools if getattr(item, "name", None) == call.name), None)
    if tool is None:
        raise LoopError("This tool is not offered to you; use only the tools you were given")
    schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {"type": "object"}
    try:
        Draft202012Validator(schema).validate(call.arguments)
    except Exception:
        raise LoopError("The tool arguments do not match the tool schema") from None
    return tool


def minimize_model_content(
    value: Any, *, limit: int = MAX_TOOL_RESULT_CHARS, redactor: Callable[[str], str] | None = None,
) -> str:
    """Remove sensitive fields and redact credentials before external provider calls."""
    if isinstance(value, CallToolResult):
        text = "\n".join(block.text for block in value.content or [] if isinstance(block, TextContent))
    elif isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, ensure_ascii=False, default=str)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
    if parsed is not None:
        text = json.dumps(_filter_sensitive_fields(parsed), ensure_ascii=False, separators=(",", ":"))
    # Cut before the redaction regexes run; the margin keeps a secret cut at the limit matchable.
    text = text[:limit + SUMMARY_REDACTION_MARGIN]
    text = redactor(text) if redactor else redact(text, limit=limit)
    text = _EMAIL.sub("[REDACTED_EMAIL]", text)
    return text[:limit]


def _filter_sensitive_fields(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _filter_sensitive_fields(child) for key, child in value.items() if not SENSITIVE_FIELD_RE.search(str(key))}
    if isinstance(value, list):
        return [_filter_sensitive_fields(item) for item in value]
    return value


def _assistant_message(turn: ModelTurn) -> dict[str, Any]:
    return {
        "role": "assistant", "content": turn.text,
        "tool_calls": [{"id": call.call_id, "name": call.name, "arguments": call.arguments} for call in turn.tool_calls],
    }


def _tool_message(call: ModelToolCall, content: str) -> dict[str, Any]:
    return {"role": "tool", "tool_call_id": call.call_id, "name": call.name, "content": content}


def _build_messages(base: list[dict[str, Any]], rounds: list[_Round], texts: list[str]) -> list[dict[str, Any]]:
    """The base messages, then each round's assistant message and tool messages; `texts` follow call order."""
    messages = list(base)
    remaining = iter(texts)
    for rnd in rounds:
        messages.append(_assistant_message(rnd.turn))
        for call in rnd.turn.tool_calls:
            messages.append(_tool_message(call, next(remaining)))
    return messages


def _transcript_chars(messages: list[dict[str, Any]]) -> int:
    """Characters the model reads: message content plus the JSON of each tool call's arguments."""
    total = 0
    for message in messages:
        total += len(str(message.get("content") or ""))
        for call in message.get("tool_calls") or []:
            total += len(json.dumps(call.get("arguments", {}), ensure_ascii=False))
    return total


def _transcript(base: list[dict[str, Any]], rounds: list[_Round], context_chars: int) -> list[dict[str, Any]]:
    """The messages for the next model call; older tool results are cleared until they fit `context_chars`."""
    flat = [exchange for rnd in rounds for exchange in rnd.exchanges]
    fixed = _transcript_chars(_build_messages(base, rounds, [""] * len(flat)))
    compacted = ContextBudget(max(0, context_chars - fixed)).compact(flat)
    return _build_messages(base, rounds, [exchange.text for exchange in compacted])
