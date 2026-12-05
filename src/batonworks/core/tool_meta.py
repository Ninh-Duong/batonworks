"""Reading a tool's MCP annotations and naming a tool call. Leaf module: no batonworks imports."""
from __future__ import annotations

import json
from typing import Any

# Joins the tool name and its canonical arguments in a call key.
KEY_SEPARATOR = "\n"


def is_read_only_tool(tool: Any) -> bool:
    """True only when the child declared `readOnlyHint=true` for this tool (a Tool or its dict form)."""
    annotations = tool.get("annotations") if isinstance(tool, dict) else getattr(tool, "annotations", None)
    if isinstance(annotations, dict):
        return annotations.get("readOnlyHint") is True or annotations.get("read_only_hint") is True
    return getattr(annotations, "read_only_hint", None) is True


def cache_key(tool: str, arguments: dict[str, Any] | None) -> str | None:
    """Return a stable key for the call, or None when the arguments cannot be serialized."""
    try:
        canonical = json.dumps(
            arguments or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
        )
    except (TypeError, ValueError):
        return None
    return f"{tool}{KEY_SEPARATOR}{canonical}"
