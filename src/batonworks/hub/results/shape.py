"""Shape rules for tool results: which results the Hub may condense, and how condensed results are marked."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from mcp.types import CallToolResult, EmbeddedResource, TextContent

from ...core.audit import SUMMARY_REDACTION_MARGIN, redact
from ...core.child_protocol import is_envelope

CONDENSED_META_KEY = "batonworks/condensed"


def is_condensable(output_schema: Mapping[str, Any] | None, result: CallToolResult) -> bool:
    """Only read-only text results without a declared output schema may be condensed (FR-001). A result envelope in
    `structuredContent` does not stop it: condensing changes only the text blocks."""
    if output_schema:
        return False
    if result.structured_content is not None and not is_envelope(result.structured_content):
        return False
    if any(not isinstance(block, TextContent) for block in result.content):
        return False
    return not result.is_error


def without_bare_envelope(output_schema: Mapping[str, Any] | None, result: CallToolResult) -> CallToolResult:
    """`result` without an envelope that has no `data`, when its text holds the answer. Some clients (Claude Code) show
    the model only `structuredContent` when there is one, so the model would read `status: ok` and never the answer."""
    envelope = result.structured_content
    has_text = any(isinstance(block, TextContent) and block.text.strip() for block in result.content)
    if output_schema or not has_text or not is_envelope(envelope) or "data" in envelope:
        return result
    return result.model_copy(update={"structured_content": None})


def with_condensed_meta(result: CallToolResult, result_id: str, kept: int, total: int) -> CallToolResult:
    """Mark a condensed result with its full-result ID and counts; the content is not changed (FR-002)."""
    marker = {"result_id": result_id, "kept": kept, "total": total}
    meta = {**(result.meta or {}), CONDENSED_META_KEY: marker}
    return result.model_copy(update={"meta": meta})


def parse_page_args(arguments: Mapping[str, Any], *, default_offset: int, default_limit: int) -> tuple[int, int] | str:
    """Read offset and limit from tool arguments; return the pair, or an error naming the bad field."""
    offset = _page_number(arguments, "offset", default_offset, minimum=0)
    if isinstance(offset, str):
        return offset
    limit = _page_number(arguments, "limit", default_limit, minimum=1)
    if isinstance(limit, str):
        return limit
    return offset, limit


def _page_number(arguments: Mapping[str, Any], field: str, default: int, *, minimum: int) -> int | str:
    if field not in arguments:
        return default
    value = _whole_number(arguments[field])
    if value is None:
        return f"{field} must be a whole number"
    if value < minimum:
        return f"{field} must be {minimum} or more"
    return value


def _whole_number(value: Any) -> int | None:
    """An int that is not a bool, or a string of ASCII digits; anything else is None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    return None



# Error text markers and the summary limit for a failed result (moved from instructions.py).
_ERROR_PREFIXES = ("❌", "Error:")

SUMMARY_LIMIT = 1000


def _first_text(result: CallToolResult) -> str:
    for block in getattr(result, "content", ()) or ():
        if isinstance(block, TextContent) and block.text.strip():
            return block.text.strip()
    return ""

def result_succeeded(result: CallToolResult) -> bool:
    """The Hub's single failure check: not `is_error`, and the first text does not start with an error prefix."""
    return not bool(getattr(result, "is_error", False)) and not _first_text(result).startswith(_ERROR_PREFIXES)

def result_error_summary(result: CallToolResult) -> str | None:
    """None for a successful result; otherwise the redacted start of its first text block (may be empty)."""
    if result_succeeded(result):
        return None
    text = _first_text(result)
    # Truncate before the redaction regexes run; the margin keeps a secret cut at the limit matchable.
    return redact(text[:SUMMARY_LIMIT + SUMMARY_REDACTION_MARGIN], limit=SUMMARY_LIMIT)


def _redact_value(value: Any, redact_text: Callable[[str], str]) -> Any:
    """`value` with every string redacted at any depth; the same object when nothing changed."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        cleaned = {key: _redact_value(item, redact_text) for key, item in value.items()}
        return value if all(cleaned[key] is value[key] for key in value) else cleaned
    if isinstance(value, list):
        cleaned_items = [_redact_value(item, redact_text) for item in value]
        return value if all(new is old for new, old in zip(cleaned_items, value, strict=True)) else cleaned_items
    return value


def _redact_block(block: Any, redact_text: Callable[[str], str]) -> Any:
    """A text block, or an embedded resource's text, redacted; any other block as is."""
    if isinstance(block, TextContent):
        cleaned = redact_text(block.text)
        return block if cleaned == block.text else block.model_copy(update={"text": cleaned})
    inner = getattr(block, "resource", None) if isinstance(block, EmbeddedResource) else None
    text = getattr(inner, "text", None)
    if isinstance(text, str) and (cleaned := redact_text(text)) != text:
        return block.model_copy(update={"resource": inner.model_copy(update={"text": cleaned})})
    return block


def redact_tool_result(result: CallToolResult, redact_text: Callable[[str], str]) -> CallToolResult:
    """Redact text blocks, embedded resource text and structured content without copying when nothing changed."""
    blocks = [_redact_block(block, redact_text) for block in result.content or ()]
    structured = _redact_value(result.structured_content, redact_text)
    if structured is result.structured_content and all(new is old for new, old in zip(blocks, result.content or (), strict=True)):
        return result
    return result.model_copy(update={"content": blocks, "structured_content": structured})
