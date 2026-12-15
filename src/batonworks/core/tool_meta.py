"""Reading a tool's MCP annotations and naming a tool call. Leaf module: no batonworks imports."""
from __future__ import annotations

import json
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


# Tools that only refresh a documented encrypted local cache while a read run goes on. A run the user asked for may use
# them without asking. Not here: bulk syncs, freshness probes, exports, and every tool that posts anywhere.
CACHE_SYNC_TOOLS = frozenset({
    "jira__sync_ticket", "pr__get_pr_context_pack", "pr__search_pr_files", "pr__get_pr_file_changes",
    "pr__get_pr_file_context", "pr__get_pr_comments", "pr__get_pr_comment",
})
# What a continued plan may add to its writes: the cache syncs and the freshness probe, which an agent never gets.
CONTINUE_REFRESH_TOOLS = CACHE_SYNC_TOOLS | {"pr__get_pr_sync_status"}
# A connection check or a discovery listing says only whether a child answers; it gets the short probe timeout
# (`children.probeTimeoutSeconds`) so a child that does not answer is reported in seconds.
PROBE_TOOLS = frozenset({
    "jira__check_connection", "pr__check_bitbucket_connection", "source__check_connection", "sql__check_connection",
    "logs__list_openobserve_organizations",
})


def may_read_in_a_run(tool: Any) -> bool:
    """True for a read-only tool and for a cache-sync tool: what an agent of a read run may be offered."""
    name = tool.get("name") if isinstance(tool, dict) else getattr(tool, "name", None)
    return is_read_only_tool(tool) or name in CACHE_SYNC_TOOLS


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
