"""Checks that a child MCP follows the Batonworks Child Protocol v1 (docs/child-protocol.md), without the Hub.

    uv run python scripts/check_child.py <server-id>          # a child of the Hub config, started as the Hub starts it
    uv run python scripts/check_child.py --command "<cmd>"    # any stdio child, e.g. the template in templates/child-mcp/

It starts the child over stdio and checks, in order: the handshake (`baton_describe` is listed), the manifest (schema),
the tools (every described tool listed, reserved tools present, annotations and access groups agree, environment
arguments declared), `baton_health` (config), the envelope of every described read-only tool that needs no argument and
reaches no outside system (`openWorldHint`), and `baton_fetch` of an unknown ref (`not_found`).
It prints `PASS|FAIL <check>: <detail>` per check and `child_check=PASS|FAIL` last. Exit code 0, 1 on a failure, 2 on a
usage error. It never prints a setting value or a tool result: details name fields and reasons only.
"""
from __future__ import annotations

import asyncio
import shlex
import sys
from typing import Any, NamedTuple

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from batonworks.core.child_protocol import (
    DESCRIBE_TOOL, FETCH_TOOL, HEALTH_TOOL, ManifestError, check_against_tools, parse_manifest, result_payload,
    undeclared_env_arguments, validate_payload,
)
from batonworks.core.tool_meta import is_read_only_tool

CHECK_TIMEOUT_SECONDS = 60
CALL_TIMEOUT_SECONDS = 15


class Check(NamedTuple):
    name: str
    ok: bool
    detail: str


def _envelope_problem(result: Any) -> str | None:
    """Why a result is not a valid `batonworks.result/v1` envelope in `structuredContent`, or None."""
    payload = getattr(result, "structured_content", None)
    if not isinstance(payload, dict):
        return "invalid_envelope: no structuredContent"
    problems = validate_payload("result", payload)
    return f"invalid_envelope: {problems[0]}" if problems else None


async def _call(client: Client, name: str, arguments: dict[str, Any]) -> Any:
    return await asyncio.wait_for(client.call_tool(name, arguments), CALL_TIMEOUT_SECONDS)


async def _manifest_checks(client: Client, tools: dict[str, Any]) -> tuple[list[Check], Any]:
    try:
        manifest = parse_manifest(result_payload(await _call(client, DESCRIBE_TOOL, {})))
    except ManifestError as exc:
        return [Check("manifest", False, f"{exc.reason}: {exc.detail.split(':')[0]}")], None
    problems = check_against_tools(manifest, tools) + undeclared_env_arguments(manifest, tools)
    checks = [Check("manifest", True, f"protocol {manifest.protocol}, {len(manifest.tools)} tools"),
              Check("tools", not problems, problems[0] if problems else "listed, reserved, annotated and grouped as described")]
    return checks, manifest


async def _health_check(client: Client) -> Check:
    problems = validate_payload("health", result_payload(await _call(client, HEALTH_TOOL, {"check": "config"})))
    return Check("health", not problems, f"invalid_health: {problems[0]}" if problems else "config report is valid")


def _local_read(tool: Any) -> bool:
    """A read-only tool that needs no argument and reaches no outside system: the checker never calls upstream."""
    remote = getattr(tool.annotations, "open_world_hint", None) is True
    return is_read_only_tool(tool) and not remote and not (tool.input_schema or {}).get("required")


async def _envelope_checks(client: Client, tools: dict[str, Any], manifest: Any) -> list[Check]:
    checks = []
    for name in manifest.tools:
        if name not in tools or not _local_read(tools[name]):
            continue
        try:
            problem = _envelope_problem(await _call(client, name, {}))
        except TimeoutError:
            problem = f"timeout: no answer in {CALL_TIMEOUT_SECONDS} s"
        checks.append(Check(f"envelope:{name}", problem is None, problem or "valid envelope"))
    return checks


async def _fetch_check(client: Client) -> Check:
    payload = getattr(await _call(client, FETCH_TOOL, {"ref": "batonworks-check-unknown"}), "structured_content", None)
    kind = payload.get("error", {}).get("kind") if isinstance(payload, dict) else None
    return Check("fetch", kind == "not_found", "unknown ref gives not_found" if kind == "not_found" else f"fetch_unknown_ref: {kind}")


async def check_child(params: StdioServerParameters) -> list[Check]:
    """Every check, stopping at the first that leaves nothing more to check."""
    async with Client(stdio_client(params)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        if DESCRIBE_TOOL not in tools:
            return [Check("handshake", False, f"not_bcp: {DESCRIBE_TOOL} is not listed")]
        checks = [Check("handshake", True, f"{len(tools)} tools listed")]
        manifest_checks, manifest = await _manifest_checks(client, tools)
        checks += manifest_checks
        if manifest is None:
            return checks
        return [*checks, await _health_check(client), *await _envelope_checks(client, tools, manifest), await _fetch_check(client)]


def _server_params(server_id: str) -> StdioServerParameters | None:
    from batonworks.core.config import child_environment, load_config

    server = load_config().servers.get(server_id)
    if server is None or server.transport != "stdio":
        return None
    return StdioServerParameters(command=server.command, args=list(server.args), cwd=str(server.cwd), env=child_environment(server))


def verdict(checks: list[Check]) -> bool:
    return bool(checks) and all(check.ok for check in checks)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["--command"] and len(args) == 2:
        command, *rest = shlex.split(args[1], posix=False)
        params = StdioServerParameters(command=command.strip('"'), args=[part.strip('"') for part in rest])
    elif len(args) == 1 and not args[0].startswith("-"):
        params = _server_params(args[0])
        if params is None:
            print(f"Unknown or non-stdio server ID {args[0]}: name a server of the Hub config, or use --command.")
            return 2
    else:
        print(__doc__.split("\n\n")[1])
        return 2
    checks = asyncio.run(asyncio.wait_for(check_child(params), CHECK_TIMEOUT_SECONDS))
    for check in checks:
        print(f"{'PASS' if check.ok else 'FAIL'} {check.name}: {check.detail}")
    passed = verdict(checks)
    print("child_check=" + ("PASS" if passed else "FAIL"))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
