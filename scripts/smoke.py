"""Check that the Hub connects to every enabled child MCP.

  uv run python scripts/smoke.py

One line per child, in order, then one for the Hub itself: PASS, WARN or FAIL plus the reason (from this run's Hub
audit events). A child that fails does not stop the others. For children listed in CHECKS it makes the configured
read-only tool calls that reach the child's upstream service; any other child is checked by the tools its manifest
declares `kind: check` (and that need no arguments), which pass when their result envelope says `ok`. WARN means the user has not filled in that child's
account or project folders yet, or that a source project declares no branch for an environment its Hub project allows
(done in the child's own repository); it does not fail the run. Tool responses and
error texts are never printed. Each check call has a timeout (CHECK_TIMEOUT_SECONDS), so one slow child fails alone and
never holds up the rest; each child line ends with how long its checks took. Last, it warns about each installed client
rule, skill or command copy (CLIENT_COPIES) that no longer matches this repo, since a stale copy gives the agent rules that conflict with the Hub's.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime, UTC
from pathlib import Path
from typing import Any

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult, TextContent

from batonworks.core.audit import default_audit_path
from batonworks.core.config import HUB_ROOT, load_config
from batonworks.core.tool_meta import TOOL_META_KEY
from batonworks.hub.results.runtime import RESULT_META_KEY

LOG = default_audit_path()
_STATUS = {True: "ok", False: "failed", None: "unset"}
# One check call may take this long before it counts as failed; the Hub's own call timeout is 60 s by default.
CHECK_TIMEOUT_SECONDS = 45.0
# Seconds each child's checks took in this run, filled by _probe and shown on its line.
DURATIONS: dict[str, float] = {}
# A check's warning detail by server ID (names only, never a path, url or branch), shown at the end of the child's line.
NOTES: dict[str, str] = {}
HUB_ID = "batonworks"
# Copies of the client rule, skill and command that docs/clients/*.md install, by home-relative path, and the repo file each
# must match. A copied rule is current when it carries the repo's `Version:` line; a skill or command must be identical.
RULES_MARK = "# Rules for agents using batonworks"
CLIENT_COPIES = {
    ".claude/skills/batonworks/SKILL.md": "docs/clients/templates/batonworks/SKILL.md",
    ".agents/skills/batonworks/SKILL.md": "docs/clients/templates/batonworks/SKILL.md",
    ".gemini/config/skills/batonworks/SKILL.md": "docs/clients/templates/batonworks/SKILL.md",
    ".gemini/antigravity-cli/skills/batonworks/SKILL.md": "docs/clients/templates/batonworks/SKILL.md",
    ".gemini/commands/batonworks.toml": "docs/clients/templates/batonworks.toml",
    ".codex/AGENTS.md": "docs/client-rules.md",
    ".gemini/config/rules/batonworks.md": "docs/client-rules.md",
    ".gemini/BATONWORKS.md": "docs/client-rules.md",
}


def _texts(result: CallToolResult) -> list[str]:
    return [block.text.strip() for block in result.content if isinstance(block, TextContent)]


def _json_objects(result: CallToolResult) -> list[dict]:
    """JSON-object text blocks of a successful result; [] for an error result."""
    if result.is_error:
        return []
    objects = []
    for text in _texts(result):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            objects.append(payload)
    return objects


def _has_organizations(result: CallToolResult) -> bool:
    return any(isinstance(payload.get("organizations"), list) for payload in _json_objects(result))


def _is_connected(result: CallToolResult) -> bool:
    return any(payload.get("connected") is True for payload in _json_objects(result))


def _unconfigured_envs(result: CallToolResult) -> set[str]:
    """OpenObserve environments that `logs__list_log_providers` reports without an account."""
    return {
        item["env"]
        for payload in _json_objects(result)
        for item in payload.get("openobserve_environments") or []
        if isinstance(item, dict) and item.get("configured") is False and isinstance(item.get("env"), str)
    }


def _has_project_aliases(result: CallToolResult) -> bool:
    return any(
        isinstance(payload.get("configured_projects"), list)
        and all(isinstance(alias, str) for alias in payload["configured_projects"])
        for payload in _json_objects(result)
    )


def _hub_projects() -> dict[str, tuple[str, ...]]:
    """Alias -> allowed environments of the Hub's registered projects; {} when they cannot be read."""
    try:
        from batonworks.core.projects import load_projects

        return {alias: tuple(project.allowed_envs) for alias, project in load_projects().items()}
    except Exception:
        return {}


def _source_ready(result: CallToolResult) -> bool | None:
    """True when every Hub project the source child knows has a branch for each allowed environment; None (a warning,
    with a note naming the projects and environments) when one lacks some; False for a malformed reply (spec 019)."""
    if not _has_project_aliases(result):
        return False
    payload = next(p for p in _json_objects(result) if isinstance(p.get("configured_projects"), list))
    declared = payload.get("environments") or {}
    gaps = []
    for alias, envs in sorted(_hub_projects().items()):
        if alias in payload["configured_projects"]:
            branches = (declared.get(alias) or {}).get("branches") or {}
            missing = [env for env in envs if env not in branches]
            if missing:
                gaps.append(f"{alias} has no branch for {','.join(missing)}")
    if gaps:
        NOTES["mcp-read-source"] = "; ".join(gaps)
        return None
    return True


# The plan ID in the Hub's `hub__plan` answer.
_PLAN_ID_RE = re.compile(r'hub_plan_id="([^"]+)"')
# The token in the Hub's offer of playbooks (planning.confirm.offer_text).
_TOKEN_RE = re.compile(r"confirm_token: (\S+?)\.?$", re.M)
# What a child answers when the user has not filled in its account yet: a warning, not a failure.
_NOT_SET_MARKERS = ("not configured", "no bitbucket credentials")


def _not_set(result: CallToolResult) -> bool:
    """True when the child says its account is unset or no source project is registered yet."""
    if any(marker in text.lower() for text in _texts(result) for marker in _NOT_SET_MARKERS):
        return True
    return any(payload.get("configured_projects") == [] for payload in _json_objects(result))


# server ID -> (label, read-only Hub tool, arguments, success check). Add one or more checks per child.
CHECKS = {
    "mcp-jira-sync": (("default", "jira__check_connection", {}, lambda r: any(t.startswith("✅") for t in _texts(r))),),
    "mcp-server-logs": tuple(
        (env, "logs__list_openobserve_organizations", {"env": env}, _has_organizations)
        for env in ("dev", "stg", "prod")
    ),
    "mcp-pr-companion": (("bitbucket", "pr__check_bitbucket_connection", {}, _is_connected),),
    "mcp-read-source": (("projects", "source__check_connection", {}, _source_ready),),
    "mcp-sqlserver": tuple(
        (env, "sql__check_connection", {"env": env}, _is_connected)
        for env in ("dev", "stg", "prod")
    ),
}


def _envelope_ok(result: CallToolResult) -> bool:
    return (result.meta or {}).get(RESULT_META_KEY, {}).get("status") == "ok"


def _input_schema(tool: Any) -> dict:
    """The tool's JSON schema: `input_schema` in SDK 2.x, `inputSchema` in the older camelCase models."""
    return getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}


def add_declared_checks(tools: list) -> None:
    """A child not in CHECKS is checked by its declared `kind: check` tools that need no arguments (spec 016)."""
    declared: dict[str, tuple] = {}
    for tool in tools:
        meaning = (tool.meta or {}).get(TOOL_META_KEY, {})
        if meaning.get("kind") == "check" and meaning.get("server") and not _input_schema(tool).get("required"):
            declared[meaning["server"]] = (*declared.get(meaning["server"], ()), (tool.name, tool.name, {}, _envelope_ok))
    for server_id, checks in declared.items():
        CHECKS.setdefault(server_id, checks)


async def _plan_checks(client: Client, server_ids: list[str]) -> dict[str, str]:
    """Declare the connection checks to the Hub's usage policy; returns the `hub_plan_id` argument to pass.

    Without a plan ID the checks still run, and the Hub's refusal shows up as their failure.
    """
    if not server_ids:
        return {}
    arguments = {
        "task": "Smoke test: check that each child MCP answers.",
        "servers": server_ids,
        "steps": ["One read-only connection check per child."],
        "connection_checks": True,
    }
    try:
        # The Hub may first ask the session's mode, then offer playbooks (policy.confirmPlaybook). The smoke test
        # answers auto and declares its servers without a playbook, confirming "no playbook" when it is offered.
        offer = await client.call_tool("hub__plan", arguments)
        for _ in range(2):
            token = next((m[1] for text in _texts(offer) if (m := _TOKEN_RE.search(text))), None)
            if token is None:
                break
            mode = {"confirm_mode": "auto"} if any("confirm_mode" in text for text in _texts(offer)) else {}
            offer = await client.call_tool("hub__plan", {**arguments, **mode, "confirm_token": token})
    except Exception:
        return {}
    found = next((m for text in _texts(offer) if (m := _PLAN_ID_RE.search(text))), None)
    return {"hub_plan_id": found[1]} if found else {}


async def _check_server(
    client: Client, tools: set[str], server_id: str, plan: dict[str, str],
) -> dict[str, bool | None]:
    """Run one child's checks (True ok, False failed, None unset); an exception fails only this child."""
    outcomes: dict[str, bool | None] = {}
    try:
        unset = set()
        if server_id == "mcp-server-logs" and "logs__list_log_providers" in tools:
            unset = _unconfigured_envs(await _bounded(client.call_tool("logs__list_log_providers", {**plan})))
        for label, tool, args, check in CHECKS.get(server_id, ()):
            if tool not in tools:
                continue
            if label in unset:
                outcomes[label] = None
                continue
            result = await _bounded(client.call_tool(tool, {**args, **plan}))
            outcomes[label] = None if _not_set(result) else (not result.is_error and check(result))
    except Exception:
        for label, *_ in CHECKS.get(server_id, ()):
            outcomes.setdefault(label, False)
    return outcomes


async def _bounded(call):
    """One check call under CHECK_TIMEOUT_SECONDS; a timeout raises and fails only that child."""
    return await asyncio.wait_for(call, CHECK_TIMEOUT_SECONDS)


async def _hub_status_ok(client: Client, tools: set[str]) -> bool:
    if "hub__status" not in tools:
        return False
    try:
        result = await _bounded(client.call_tool("hub__status", {}))
    except Exception:
        return False
    return any(isinstance(payload.get("connected"), int) and "children" in payload for payload in _json_objects(result))


async def _probe(server_ids: list[str]) -> tuple[set[str], dict[str, dict[str, bool | None]]]:
    """Return the connected servers and each configured check outcome, grouped by server and label.

    The Hub's own `hub__status` outcome is grouped under HUB_ID.
    """
    params = StdioServerParameters(command=sys.executable, args=["-m", "batonworks"], cwd=str(HUB_ROOT), env=dict(os.environ))
    with open(os.devnull, "w", encoding="utf-8") as hub_stderr:
        async with Client(stdio_client(params, errlog=hub_stderr)) as client:
            listed = (await client.list_tools()).tools
            add_declared_checks(listed)
            tools = {tool.name for tool in listed}
            connected = {prompt.name for prompt in (await client.list_prompts()).prompts}
            calls: dict[str, dict[str, bool | None]] = {}
            plan = await _plan_checks(client, [server_id for server_id in server_ids if server_id in connected])
            for server_id in server_ids:
                started = time.monotonic()
                outcomes = await _check_server(client, tools, server_id, plan) if server_id in connected else {}
                if outcomes:
                    DURATIONS[server_id] = time.monotonic() - started
                    calls[server_id] = outcomes
            calls[HUB_ID] = {"status": await _hub_status_ok(client, tools)}
            return connected, calls


def _events_since(started: str) -> list[dict]:
    # misses events if the log rotates mid-run; rerun if a line says "no Hub events".
    if not LOG.is_file():
        return []
    events = []
    for line in LOG.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if record.get("timestamp", "") >= started:
            events.append(record)
    return events


def _state(outcomes: list[bool | None]) -> str:
    """FAIL when any check failed; WARN when none passed because every account is unset; else PASS."""
    if False in outcomes:
        return "FAIL"
    return "PASS" if True in outcomes else "WARN"


def _unsettled_skips(server_id: str, mine: list[dict], events: list[dict]) -> list[str]:
    """Tools the Hub left out. A skip for `protocol pending` is startup noise once the child was accepted afterwards."""
    accepted = any(e["event"] == "child.protocol.accepted" and e.get("server_id") == server_id for e in events)
    return [str(e.get("tool")) for e in mine
            if e["event"] == "route.skipped" and not (accepted and e.get("reason") == "protocol pending")]


def _leaf_error(exc: BaseException) -> BaseException:
    """The innermost error of an exception group, which is the one that names the cause."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


def _report(
    server_id: str,
    connected: set[str],
    calls: dict[str, dict[str, bool | None]],
    events: list[dict],
) -> tuple[str, str]:
    """Return (PASS | WARN | FAIL, reason) for one child."""
    mine = [e for e in events if e.get("server") == server_id]
    for e in mine:
        if e["event"] in ("server.connect.failed", "server.list_tools.failed"):
            return "FAIL", f"not connected: {e['event']} ({e.get('error_type', '?')})"
    skipped = _unsettled_skips(server_id, mine, events)
    count = next((e.get("tools_count") for e in mine if e["event"] == "server.connected"), None)
    if server_id not in connected:
        return "FAIL", f"no exposed tools: {', '.join(skipped)}" if skipped else "not connected (no Hub events; see logs)"
    detail = f"{count} tools"
    if skipped:
        return "FAIL", f"{detail}, tool not found: {', '.join(skipped)}"
    checks = CHECKS.get(server_id)
    if checks is None:
        return "PASS", f"{detail}, connected (no read-only check in CHECKS)"
    results = calls.get(server_id, {})
    missing = next((tool for label, tool, _, _ in checks if label not in results), None)
    if missing:
        return "FAIL", f"{detail}, check tool not exposed: {missing}"
    tool = checks[0][1]
    outcomes = [results[label] for label, _, _, _ in checks]
    note = f"; {NOTES[server_id]}" if server_id in NOTES else ""
    if len(checks) == 1:
        return _state(outcomes), f"{detail}, {tool} {_STATUS[outcomes[0]]}{note}"
    # None = no account for that environment: shown as unset, not a failure, but at least one must pass.
    status = " ".join(f"{label}={_STATUS[results[label]]}" for label, _, _, _ in checks)
    return _state(outcomes), f"{detail}, {tool} {status}{note}"


def _hub_report(connected: set[str], calls: dict[str, dict[str, bool | None]], enabled: list[str]) -> tuple[str, str]:
    """The Hub's own verdict: it started, answers `hub__status`, and reports its children."""
    if not calls.get(HUB_ID, {}).get("status"):
        return "FAIL", "hub__status is missing or malformed (see logs/batonworks.jsonl)"
    return "PASS", f"hub__status ok, {len(connected & set(enabled))}/{len(enabled)} children connected"


def _stale_client_copies(home: Path, repo: Path = HUB_ROOT) -> list[str]:
    """Home-relative paths of installed client copies that no longer match the repo (missing copies are skipped)."""
    stale = []
    for relative, source in CLIENT_COPIES.items():
        path = home / relative
        if not path.is_file():
            continue
        text, template = path.read_text(encoding="utf-8", errors="replace"), (repo / source).read_text(encoding="utf-8")
        if source == "docs/client-rules.md":
            version = re.search(r"Version: \S+", template)
            current = RULES_MARK not in text or (version is not None and version.group(0) in text)
        else:
            current = text == template
        if not current:
            stale.append(relative)
    return stale


def _print_stale_copies(stale: list[str]) -> None:
    for relative in stale:
        print(f"WARN client copy ~/{relative} is older than this repo; copy it again "
              "(docs/connecting-a-client.md, prompt C), or the agent gets conflicting rules.")


def _print_summary(lines: list[tuple[str, str, str]], enabled: list[str]) -> None:
    width = max(map(len, [*enabled, HUB_ID]))
    for name, state, reason in lines:
        print(f"{name:<{width}}  {state}  {reason}")
    warned = [name for name, state, _ in lines if state == "WARN"]
    for name in warned:
        print(f"WARN {name}: fill in its account or project folders in ../{name} (see contracts/{name}/setup.md).")
    if warned:
        print("Account values are typed only in each child's own repository, never into an AI chat.")
    if any(state == "FAIL" for _, state, _ in lines):
        print("Details: logs/batonworks.jsonl and the child's own logs.")


def _with_duration(server_id: str, verdict: tuple[str, str]) -> tuple[str, str]:
    state, reason = verdict
    seconds = DURATIONS.get(server_id)
    return state, reason if seconds is None else f"{reason} ({seconds:.1f} s)"


def main() -> None:
    try:
        enabled = list(load_config().servers)
    except Exception as exc:
        print(f"smoke=FAIL ({type(exc).__name__}: Hub config is invalid; see logs/batonworks.jsonl)")
        raise SystemExit(1) from exc

    if not enabled:
        print("No enabled child MCPs; Hub exposes hub__status.")
        raise SystemExit(0)

    started = datetime.now(UTC).isoformat()
    try:
        connected, calls = asyncio.run(_probe(enabled))
    except Exception as exc:
        # Hub exited (e.g. no child connected) or the probe itself broke: name the cause, the events below add detail.
        cause = _leaf_error(exc)
        print(f"WARN the Hub probe failed: {type(cause).__name__}: {str(cause)[:200]}")
        connected, calls = set(), {}
    events = _events_since(started)

    lines = [(server_id, *_with_duration(server_id, _report(server_id, connected, calls, events))) for server_id in enabled]
    lines.append((HUB_ID, *_hub_report(connected, calls, enabled)))
    _print_summary(lines, enabled)
    _print_stale_copies(_stale_client_copies(Path.home()))
    raise SystemExit(1 if any(state == "FAIL" for _, state, _ in lines) else 0)


if __name__ == "__main__":
    main()
