"""Health gate: start a real Hub with fake children and prove the critical cases still hold.

    uv run python scripts/health_check.py              every case, offline, in under a minute
    uv run python scripts/health_check.py --case H5    only the cases named (repeatable)
    uv run python scripts/health_check.py --live <id>  one real configured child, checked by scripts/check_child.py

The Hub runs as the shared service (`batonworks-service`) in its own process, with a temporary private folder and log
folder, so it never touches `config/private/`, `logs/` or the user's connection file. Its children are fake stdio
children (`tests/fake_stdio_child.py`): a normal one, one that hangs on initialize, one that crashes mid-call, one
that changes its tools, two that follow the child protocol (a valid and an invalid manifest), and the template child
(`templates/child-mcp/server.py`), which must come up compliant. Every case runs under a hard deadline and prints PASS or FAIL with its duration; the exit code
is non-zero when any case fails. The service token is read in this process and never printed.

The cases (spec 016, FR-060): H1 start with a hung child, H2 child states, H3 plan and policy, H4 batch on a slow child,
H5 no stall while a call is slow or hung, H6 crash and reconnect, H7 tools/list_changed, H8 large result and full
result, H9 plain and error results, H10 the stdio bridge.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult

from batonworks.core.audit import LOG_DIR_ENV
from batonworks.core.config import HUB_ROOT, PRIVATE_DIR_ENV
from batonworks.core.process_tree import kill_tree
from batonworks.core.tool_meta import TOOL_META_KEY
from batonworks.hub.results.runtime import RESULT_META_KEY
from batonworks.hub.bridge import hub_http_client
from batonworks.hub.service_config import CONNECTION_ENV

FAKE_CHILD = HUB_ROOT / "tests" / "fake_stdio_child.py"
TEMPLATE_CHILD = HUB_ROOT / "templates" / "child-mcp" / "server.py"
STARTUP_WAIT_SECONDS = 6.0
BOOT_DEADLINE_SECONDS = 45.0  # Python start, preflight-free service start and the startup wait, on a busy machine
CHILD_TIMEOUT_SECONDS = 3.0  # the normal child's call timeout, so a hung call ends quickly in H5
MAX_CONCURRENT_CALLS = 4
SLOW_CALL_SECONDS = 1.0
STATUS_BUDGET_SECONDS = 0.5
_PLAN_ID = re.compile(r'hub_plan_id="([^"]+)"')
_RESULT_ID = re.compile(r'result_id="([^"]+)"')


@dataclass
class CaseResult:
    case_id: str
    title: str
    ok: bool
    seconds: float
    detail: str


@dataclass
class HubSession:
    """A running Hub and an MCP client connected to it over HTTP."""
    client: Client
    env: dict[str, str]
    boot_seconds: float
    plan_ids: dict[str, str] = field(default_factory=dict)

    async def call(self, tool: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
        return await self.client.call_tool(tool, arguments or {})

    async def status(self) -> dict[str, Any]:
        return json.loads(text_of(await self.call("hub__status")))

    async def plan(self, servers: list[str], writes: list[str] | None = None) -> str:
        """A plan for `servers` (one per server set and writes), reused across cases."""
        key = json.dumps([sorted(servers), sorted(writes or [])])
        if key not in self.plan_ids:
            result = await self.call("hub__plan", {
                "task": "Health gate: exercise the fake children.", "servers": servers,
                "steps": ["Call the fake tools."], "writes": writes or [],
            })
            found = _PLAN_ID.search(text_of(result))
            if found is None:
                raise CheckFailed(f"hub__plan returned no plan id: {text_of(result)[:200]}")
            self.plan_ids[key] = found[1]
        return self.plan_ids[key]


@dataclass(frozen=True)
class Case:
    case_id: str
    title: str
    deadline: float
    run: Callable[[HubSession], Awaitable[str]]


class CheckFailed(Exception):
    """A case's assertion failed; the message is the reason shown in the table."""


def text_of(result: CallToolResult) -> str:
    return "\n".join(getattr(block, "text", "") for block in result.content)


def expect(condition: bool, reason: str) -> None:
    if not condition:
        raise CheckFailed(reason)


# ---------------------------------------------------------------- the Hub under test

def _child(private: Path, server_id: str, env: dict[str, str], script: Path = FAKE_CHILD, **extra: Any) -> dict[str, Any]:
    """A fake stdio child's config file, written to the temporary private folder."""
    path = private / f"{server_id}.json"
    path.write_text(json.dumps({
        "transport": "stdio", "command": sys.executable, "args": [str(script)], "cwd": str(HUB_ROOT),
        "env": env, **extra,
    }), encoding="utf-8")
    return {"enabled": True, "configFile": str(path)}


def _route(server_id: str, tool: str, alias: str) -> dict[str, str]:
    return {"server": server_id, "name": tool, "exposeAs": alias}


def write_hub_config(private: Path, port: int) -> Path:
    """The private Hub manifest: the fake children and their allowlisted tools."""
    private.mkdir(parents=True, exist_ok=True)
    reader = {"FAKE_CHILD_READ_TOOL": "1", "FAKE_CHILD_HOOKS": "1"}
    servers = {
        # Without a manifest its write tool is `execute`, which is off until the user turns it on.
        "alpha": {**_child(private, "alpha", reader, timeoutSeconds=CHILD_TIMEOUT_SECONDS), "access": {"execute": True}},
        "crashy": _child(private, "crashy", reader),
        "hang": _child(private, "hang", {"FAKE_CHILD_HANG_INITIALIZE": "1"}),
        "changer": _child(private, "changer", {"FAKE_CHILD_TOOL_CHANGE": "1"}),
        "bcp": _child(private, "bcp", {"FAKE_CHILD_BCP": "valid"}),
        "badbcp": _child(private, "badbcp", {"FAKE_CHILD_BCP": "invalid"}),
        "template": _child(private, "template", {}, script=TEMPLATE_CHILD),
    }
    tools = [
        _route("alpha", "read_item", "alpha__read"), _route("alpha", "echo_unicode", "alpha__echo"),
        _route("crashy", "read_item", "crashy__read"), _route("hang", "echo_unicode", "hang__echo"),
        _route("changer", "echo_unicode", "changer__echo"), _route("changer", "added_tool", "changer__added"),
        _route("bcp", "read_item", "bcp__read"), _route("bcp", "echo_unicode", "bcp__sync"), _route("badbcp", "read_item", "badbcp__read"),
        _route("template", "list_items", "template__list"),
    ]
    hub = private / "hub.json"
    hub.write_text(json.dumps({
        "version": 1, "servers": servers,
        "settings": {
            "http": {"port": port}, "policy": {"confirmPlaybook": "off"},
            # `legacy`: the plain fake children stand in for outside servers; a non-BCP child is rejected by default.
            "children": {"startupWaitSeconds": STARTUP_WAIT_SECONDS, "maxConcurrentCalls": MAX_CONCURRENT_CALLS, "protocolMode": "legacy"},
        },
        "features": {"health": {"enabled": True, "tools": tools}},
    }), encoding="utf-8")
    return hub


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def isolated_env(temp: Path, port: int) -> dict[str, str]:
    env = os.environ.copy()
    env[PRIVATE_DIR_ENV] = str(temp / "private")
    env[LOG_DIR_ENV] = str(temp / "logs")
    env["BATONWORKS_CONFIG"] = str(write_hub_config(temp / "private", port))
    env.pop(CONNECTION_ENV, None)  # the service then writes its connection file in the temporary private folder
    return env


def start_service(env: dict[str, str], stderr: Any) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", "from batonworks.app.service import main; main()"], cwd=HUB_ROOT, env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr, start_new_session=sys.platform != "win32",
    )


async def wait_until_healthy(port: int, process: subprocess.Popen, deadline: float) -> None:
    url = f"http://127.0.0.1:{port}/health"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise CheckFailed(f"the service exited with code {process.returncode}")
        try:
            await asyncio.to_thread(lambda: urllib.request.urlopen(url, timeout=1).close())
            return
        except OSError:
            await asyncio.sleep(0.2)
    raise CheckFailed("the service did not answer /health in time")


def service_token(private: Path) -> str:
    """The client bearer token the service wrote; kept in memory, never printed."""
    return json.loads((private / "service.json").read_text(encoding="utf-8"))["token"]


async def open_session(stack: AsyncExitStack, temp: Path) -> HubSession:
    """Start the service, wait for it, and connect a client over HTTP; the stack ends both."""
    port = free_port()
    env = isolated_env(temp, port)
    (temp / "logs").mkdir(parents=True, exist_ok=True)
    stderr = stack.enter_context(open(temp / "logs" / "health-service.err", "w", encoding="utf-8"))
    started = time.monotonic()
    process = start_service(env, stderr)
    stack.callback(kill_tree, process)
    await wait_until_healthy(port, process, started + BOOT_DEADLINE_SECONDS)
    http = await stack.enter_async_context(hub_http_client(service_token(temp / "private")))
    client = await stack.enter_async_context(Client(streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http)))
    await client.call_tool("hub__status", {})
    return HubSession(client=client, env=env, boot_seconds=time.monotonic() - started)


# ---------------------------------------------------------------- the cases

_COUNTER = iter(range(1, 1_000_000))


def fresh(text: str) -> str:
    """A unique argument, so the Hub's short read cache and its no-repeat rule never answer for the child."""
    return f"{text}-{next(_COUNTER)}"


def sleep_text(seconds: float) -> str:
    return f"sleep:{seconds + next(_COUNTER) / 1_000_000:.6f}"


async def read(session: HubSession, alias: str, text: str) -> tuple[CallToolResult, float]:
    server = alias.split("__", 1)[0]
    plan_id = await session.plan([server])
    started = time.monotonic()
    result = await session.call(alias, {"text": text, "hub_plan_id": plan_id})
    return result, time.monotonic() - started


async def h1_start_with_hung_child(session: HubSession) -> str:
    status = await session.status()
    children = status.get("children", {})
    expect(all(children.get(c) == "connected" for c in ("alpha", "crashy", "changer")), f"children: {children}")
    expect(children.get("hang") != "connected", "the hung child reports connected")
    return f"served after {session.boot_seconds:.1f} s (startup wait {STARTUP_WAIT_SECONDS:.0f} s)"


async def h2_child_states(session: HubSession) -> str:
    status = await session.status()
    children = status.get("children", {})
    expect(children.get("hang") in ("connecting", "reconnecting"), f"hang is {children.get('hang')}")
    deadline = time.monotonic() + 8
    while any((protocol := status.get("protocol", {})).get(sid, {}).get("state") in (None, "pending") for sid in ("bcp", "template")):
        expect(time.monotonic() < deadline, "the protocol probe of a BCP child never settled")
        await asyncio.sleep(0.2)
        status = await session.status()
    states = {sid: protocol.get(sid, {}).get("state") for sid in ("alpha", "bcp", "badbcp", "template")}
    expected = {"alpha": "legacy", "bcp": "compliant", "badbcp": "rejected", "template": "compliant"}
    expect(states == expected, f"protocol states: {states}")
    tools = {tool.name: tool for tool in (await session.client.list_tools()).tools}
    expect("alpha__read" in tools and "hang__echo" not in tools, "a hung child's tools are exposed")
    expect("badbcp__read" not in tools, "a rejected child's tool is exposed")
    meaning = (tools["bcp__read"].meta or {}).get(TOOL_META_KEY, {}) if "bcp__read" in tools else {}
    expect(meaning.get("kind") == "read", "a compliant child's tool lacks its meaning")
    expect("template__list" in tools, "the template child's tool is not routed")
    return "legacy, compliant (fake and template) and rejected children routed by state; the hung child is not"


async def h3_plan_and_policy(session: HubSession) -> str:
    result, _ = await read(session, "alpha__read", fresh("plain"))
    expect(not result.is_error, f"read failed: {text_of(result)[:120]}")
    plan_id = await session.plan(["alpha"])
    refused = await session.call("alpha__echo", {"text": fresh("w"), "hub_plan_id": plan_id})
    expect(refused.is_error and text_of(refused).startswith("Policy:"), "an undeclared write was not refused")
    allowed = await session.call("alpha__echo", {"text": fresh("w"), "hub_plan_id": await session.plan(["alpha"], ["alpha__echo"])})
    expect(not allowed.is_error, f"a declared write failed: {text_of(allowed)[:120]}")
    await _declared_sync_on_an_unknown_child(session)
    return "read ok, undeclared write refused, declared write ok; an unknown child's declared sync gated the same way"


async def _declared_sync_on_an_unknown_child(session: HubSession) -> None:
    """A BCP child the Hub code never names: its manifest alone makes `bcp__sync` the cache sync of `bcp__read`."""
    tools = {tool.name: tool for tool in (await session.client.list_tools()).tools}
    meaning = (tools["bcp__read"].meta or {}).get(TOOL_META_KEY, {})
    expect(meaning.get("cache", {}).get("sync_tool") == "bcp__sync", f"bcp__read meaning: {meaning}")
    refused = await session.call("bcp__sync", {"text": fresh("s"), "hub_plan_id": await session.plan(["bcp"])})
    expect(refused.is_error and text_of(refused).startswith("Policy:"), "an undeclared cache sync was not refused")
    allowed = await session.call("bcp__sync", {"text": fresh("s"), "hub_plan_id": await session.plan(["bcp"], ["bcp__sync"])})
    expect(not allowed.is_error, f"a declared cache sync failed: {text_of(allowed)[:120]}")


async def h4_batch_on_slow_child(session: HubSession) -> str:
    calls = [{"tool": "crashy__read", "arguments": {"text": sleep_text(SLOW_CALL_SECONDS)}} for _ in range(8)]
    started = time.monotonic()
    result = await session.call("hub__batch", {"calls": calls, "hub_plan_id": await session.plan(["crashy"])})
    elapsed = time.monotonic() - started
    expect(not result.is_error, f"batch failed: {text_of(result)[:160]}")
    waves = 8 / MAX_CONCURRENT_CALLS
    expect(elapsed < 8 * SLOW_CALL_SECONDS * 0.75, f"batch ran serially ({elapsed:.1f} s)")
    expect(elapsed >= waves * SLOW_CALL_SECONDS * 0.9, f"the per-child cap did not hold ({elapsed:.1f} s)")
    return f"8 calls of {SLOW_CALL_SECONDS:.0f} s in {elapsed:.1f} s (cap {MAX_CONCURRENT_CALLS})"


async def _status_latency(session: HubSession) -> float:
    started = time.monotonic()
    await session.call("hub__status")
    return time.monotonic() - started


async def h5_no_stall(session: HubSession) -> str:
    slow = asyncio.create_task(read(session, "crashy__read", sleep_text(5)))
    hung = asyncio.create_task(read(session, "alpha__read", sleep_text(3600)))
    await asyncio.sleep(0.5)
    samples = [await _status_latency(session) for _ in range(3)]
    other, other_seconds = await read(session, "alpha__read", fresh("during"))
    (hung_result, hung_seconds), (slow_result, _) = await hung, await slow
    median = statistics.median(samples)
    expect(median < STATUS_BUDGET_SECONDS, f"hub__status median {median * 1000:.0f} ms during a slow call")
    expect(not other.is_error and other_seconds < 2, "another call waited behind the hung one")
    expect(hung_result.is_error and hung_seconds < CHILD_TIMEOUT_SECONDS + 5, f"hung call took {hung_seconds:.1f} s")
    expect(not slow_result.is_error, "the slow call failed")
    return f"status median {median * 1000:.0f} ms; hung call ended at {hung_seconds:.1f} s"


async def h6_crash_and_reconnect(session: HubSession) -> str:
    crashed, seconds = await read(session, "crashy__read", "exit")
    expect(crashed.is_error and seconds < 10, f"the crash took {seconds:.1f} s to report")
    deadline = time.monotonic() + 20
    while (await session.status()).get("children", {}).get("crashy") != "connected":
        expect(time.monotonic() < deadline, "the crashed child did not reconnect")
        await asyncio.sleep(0.3)
    after, _ = await read(session, "crashy__read", fresh("after"))
    expect(not after.is_error, f"the call after reconnect failed: {text_of(after)[:120]}")
    return f"crash reported in {seconds:.1f} s; reconnected"


async def h7_tools_list_changed(session: HubSession) -> str:
    deadline = time.monotonic() + 15
    while "changer__added" not in {tool.name for tool in (await session.client.list_tools()).tools}:
        expect(time.monotonic() < deadline, "the changed tool list never reached the routes")
        await asyncio.sleep(0.3)
    return "added tool routed without a reconnect"


async def h8_large_result(session: HubSession) -> str:
    result, _ = await read(session, "alpha__read", f"huge:{3000 + next(_COUNTER)}")
    text = text_of(result)
    found = _RESULT_ID.search(text)
    expect(not result.is_error and found is not None, "a large result was not condensed with a result id")
    full = await session.call("hub__get_full_result", {"result_id": found[1], "hub_plan_id": await session.plan(["alpha"])})
    expect(not full.is_error and len(text_of(full)) > len(text), "the full result is missing or shorter")
    pages = await _child_pages(session)
    return f"condensed to {len(text)} chars; full result {len(text_of(full))} chars; {pages}"


async def _child_pages(session: HubSession) -> str:
    """A compliant child's cut result names its next page; `hub__get_full_result` fetches it through `baton_fetch`."""
    first, _ = await read(session, "bcp__read", "pages")
    summary = (first.meta or {}).get(RESULT_META_KEY, {})
    expect(str(summary.get("result_id", "")).startswith("f-"), f"no child page id: {summary}")
    second = await session.call("hub__get_full_result", {"result_id": summary["result_id"], "hub_plan_id": await session.plan(["bcp"])})
    body = json.loads(text_of(second)) if not second.is_error else {}
    expect(body.get("evidence") == ["bcp:P2"] and "next_result_id" not in body, f"page 2 through baton_fetch: {text_of(second)[:160]}")
    return "child page 2 through baton_fetch"


async def h9_result_shapes(session: HubSession) -> str:
    plain, _ = await read(session, "alpha__read", fresh("shape"))
    failed, _ = await read(session, "alpha__read", "fail")
    expect(not plain.is_error and text_of(plain).startswith("item shape-"), "a plain result changed on the way")
    expect(failed.is_error and "read failed" in text_of(failed), "an error result lost its flag or text")
    shapes = [(r.meta or {}).get(RESULT_META_KEY, {}) for r in (plain, failed)]
    expect(shapes == [{"status": "ok"}, {"status": "error", "error_kind": "upstream"}], f"envelope summaries: {shapes}")
    return "plain result kept; error flag kept; both wrapped as envelopes (ok, error/upstream)"


async def h10_stdio_bridge(session: HubSession) -> str:
    params = StdioServerParameters(
        command=sys.executable, args=["-c", "from batonworks.hub.bridge import main; main()"], cwd=str(HUB_ROOT),
        env=session.env,
    )
    with open(os.devnull, "w", encoding="utf-8") as errlog:
        async with Client(stdio_client(params, errlog=errlog)) as bridge:
            bridged = json.loads(text_of(await bridge.call_tool("hub__status", {})))
    direct = await session.status()
    expect(bridged.get("children") == direct.get("children"), "the bridge reports other children than HTTP")
    return "bridge and HTTP agree"


CASES = (
    Case("H1", "start while a child hangs on initialize", 10, h1_start_with_hung_child),
    Case("H2", "child states and routes", 10, h2_child_states),
    Case("H3", "plan, read, write policy", 15, h3_plan_and_policy),
    Case("H4", "batch on a slow child", 15, h4_batch_on_slow_child),
    Case("H5", "no stall while a call is slow or hung", 20, h5_no_stall),
    Case("H6", "crash mid-call and reconnect", 30, h6_crash_and_reconnect),
    Case("H7", "tools/list_changed", 20, h7_tools_list_changed),
    Case("H8", "large result and full result", 15, h8_large_result),
    Case("H9", "plain and error results", 10, h9_result_shapes),
    Case("H10", "stdio bridge", 30, h10_stdio_bridge),
)


# ---------------------------------------------------------------- running and reporting

async def run_case(case: Case, session: Any) -> CaseResult:
    """One case under its deadline; never raises."""
    started = time.monotonic()
    try:
        detail, ok = await asyncio.wait_for(case.run(session), case.deadline), True
    except TimeoutError:
        detail, ok = f"timeout after {case.deadline:.0f} s", False
    except CheckFailed as exc:
        detail, ok = str(exc), False
    except Exception as exc:  # a broken case must not hide the others
        detail, ok = f"{type(exc).__name__}: {str(exc)[:160]}", False
    return CaseResult(case.case_id, case.title, ok, time.monotonic() - started, detail)


async def run_cases(cases: tuple[Case, ...], session: Any) -> list[CaseResult]:
    return [await run_case(case, session) for case in cases]


def format_table(results: list[CaseResult]) -> list[str]:
    width = max((len(r.title) for r in results), default=0)
    lines = [f"{r.case_id:<4} {'PASS' if r.ok else 'FAIL'}  {r.title:<{width}}  {r.seconds:5.1f} s  {r.detail}" for r in results]
    failed = sum(not r.ok for r in results)
    lines.append(f"health={'FAIL' if failed else 'PASS'} ({len(results) - failed}/{len(results)} cases)")
    return lines


def select_cases(names: list[str] | None) -> tuple[Case, ...]:
    if not names:
        return CASES
    wanted = {name.upper() for name in names}
    unknown = wanted - {case.case_id for case in CASES}
    if unknown:
        raise SystemExit(f"Unknown case: {', '.join(sorted(unknown))}")
    return tuple(case for case in CASES if case.case_id in wanted)


async def run_offline(cases: tuple[Case, ...]) -> list[CaseResult]:
    with tempfile.TemporaryDirectory(prefix="batonworks-health-", ignore_cleanup_errors=True) as temp:
        async with AsyncExitStack() as stack:
            started = time.monotonic()
            try:
                session = await open_session(stack, Path(temp))
            except Exception as exc:
                detail = str(exc) if isinstance(exc, CheckFailed) else type(exc).__name__
                return [CaseResult("H0", "start the Hub", False, time.monotonic() - started, detail)]
            return await run_cases(cases, session)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--case", action="append", help="run only this case (H1 to H10); repeatable")
    parser.add_argument("--live", metavar="SERVER_ID", help="check one real configured child for BCP instead (scripts/check_child.py)")
    args = parser.parse_args(argv)
    if args.live:
        from check_child import main as check_child_main
        return check_child_main([args.live])
    started = time.monotonic()
    results = asyncio.run(run_offline(select_cases(args.case)))
    for line in format_table(results):
        print(line)
    print(f"took {time.monotonic() - started:.1f} s")
    return 1 if any(not r.ok for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
