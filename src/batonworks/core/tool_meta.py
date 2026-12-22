"""Reading a tool's MCP annotations and declared meaning, and naming a tool call. Leaf module: no batonworks imports."""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

# The `_meta` key of an exposed tool that carries what the child's manifest declares for it (docs/child-protocol.md).
TOOL_META_KEY = "batonworks/tool"
# Joins the tool name and its canonical arguments in a call key.
KEY_SEPARATOR = "\n"


def is_read_only_tool(tool: Any) -> bool:
    """True only when the child declared `readOnlyHint=true` for this tool (a Tool or its dict form)."""
    annotations = tool.get("annotations") if isinstance(tool, dict) else getattr(tool, "annotations", None)
    if isinstance(annotations, dict):
        return annotations.get("readOnlyHint") is True or annotations.get("read_only_hint") is True
    return getattr(annotations, "read_only_hint", None) is True


def tool_meaning(tool: Any) -> dict[str, Any]:
    """What the child's manifest declares for an exposed tool (a Tool or its dict form), or {} when nothing is declared."""
    meta = tool.get("_meta") if isinstance(tool, dict) else getattr(tool, "meta", None)
    meaning = meta.get(TOOL_META_KEY) if isinstance(meta, dict) else None
    return meaning if isinstance(meaning, dict) else {}


def is_cache_refresh(meaning: Mapping[str, Any]) -> bool:
    """True for a tool that only refreshes a documented local cache (`writes: local_cache`). A run the user asked for may
    use it without asking. Not one: bulk syncs and exports (`local_files`), and every tool that writes elsewhere."""
    return meaning.get("writes") == "local_cache"


def is_freshness(meaning: Mapping[str, Any]) -> bool:
    """True for a freshness probe (`freshness: true`): a continued plan may add it, an agent never gets it."""
    return meaning.get("freshness") is True


def is_probe(meaning: Mapping[str, Any]) -> bool:
    """A connection check or a discovery listing says only whether a child answers; it gets the short probe timeout
    (`children.probeTimeoutSeconds`) so a child that does not answer is reported in seconds."""
    return meaning.get("kind") == "check" or meaning.get("probe") is True


def entity_arguments(meaning: Mapping[str, Any]) -> dict[str, str]:
    """Entity -> the argument that carries it, from the meaning's `entities` (argument -> entity)."""
    return {entity: argument for argument, entity in (meaning.get("entities") or {}).items()}


def picks_a_branch(meaning: Mapping[str, Any] | None) -> bool:
    """True when a code tool's `env` argument is declared as the `branch` entity: it picks a git branch by an environment
    name instead of binding a data environment (spec 019). Honored only on `code.*` capabilities, so a data or log tool
    whose manifest says so keeps the plan's environment."""
    if not meaning or (meaning.get("entities") or {}).get("env") != "branch":
        return False
    return str(meaning.get("capability", "")).startswith("code.")


def may_read_in_a_run(tool: Any) -> bool:
    """True for a read-only tool and for a cache-refresh tool: what an agent of a read run may be offered."""
    return is_read_only_tool(tool) or is_cache_refresh(tool_meaning(tool))


def forces_a_sync(arguments: dict[str, Any] | None) -> bool:
    """True when a call asks for a full re-download: `force` or `refresh` is anything but false. It waits for the user,
    so a playbook workflow and an agent of a run both refuse it (COMMON-R07)."""
    args = arguments or {}
    return args.get("force", False) is not False or args.get("refresh", False) is not False


def cache_key(tool: str, arguments: dict[str, Any] | None) -> str | None:
    """Return a stable key for the call, or None when the arguments cannot be serialized."""
    try:
        canonical = json.dumps(
            arguments or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
        )
    except (TypeError, ValueError):
        return None
    return f"{tool}{KEY_SEPARATOR}{canonical}"
