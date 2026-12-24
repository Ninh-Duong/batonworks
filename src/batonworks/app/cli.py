"""`baton`: start a run from a request, follow it, answer its question, and decide its gates (spec 011, US1, US5).

    baton "read ticket AB-123 and analyze it for me"      start a run (also: baton run <request words>)
    baton status <run_id>                                  where a run is
    baton status                                           the runs that wait for a gate
    baton answer <run_id> <choice>                         pick one of the offered choices
    baton answer <run_id> --input project=orders ...       give the missing input
    baton approve <run_id> plan|diff                       show a gate's subject, then ask y/N (also: baton reject)
    baton worktree remove <run_id>                         delete the worktree of a write run

The run commands talk to the running service over the same MCP endpoint an AI client uses, with the client token that
Setup keeps in `config/private/service.json`. The gate commands use the admin routes with the admin token from the
connection file the service writes at every start: a gate is decided only here or in batonworks Status, never by an AI
client (FR-047). It prints plain text and never a token.
"""
from __future__ import annotations

import asyncio
import json
import sys
import urllib.request
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, Implementation

from ..desktop.connection import ConnectionMissing, load_connection
from ..desktop.status import OPENER
from ..flow.run_store import GATES
from ..hub.bridge import hub_http_client
from ..hub.service_config import load_service_config

WAITING = ("awaiting_input", "awaiting_gate", "awaiting_choice", "done", "cancelled")
POLL_SECONDS = 2.0
ADMIN_TIMEOUT_SECONDS = 10.0
SUBJECT_PAGE_CHARS = 10000
CHANNEL = "cli"
NOT_RUNNING = "The batonworks service did not answer. Is it running? Start it with: batonctl start"
ADMIN_KINDS = ("approve", "reject", "worktree", "gates")
USAGE = ("Usage: baton <request>             start a run (also: baton run <request> [--project <alias>] [--env <env>])",
         "       baton status [<run_id>]      one run, or without a run ID the runs that wait for a gate",
         "       baton answer <run_id> <choice>",
         "       baton answer <run_id> --input <key>=<value> [--input <key>=<value> ...]",
         "       baton approve <run_id> plan|diff     show the subject, then ask y/N (also: baton reject ...)",
         "       baton worktree remove <run_id>")


class CliError(Exception):
    """A failure to print as one line: the service said no, or it did not answer."""


class UsageError(Exception):
    pass


def decode(result: CallToolResult) -> dict[str, Any]:
    """The JSON a flow tool returned; an error result raises CliError with the service's reason."""
    text = "".join(block.text for block in result.content or [] if getattr(block, "type", "") == "text")
    try:
        payload = json.loads(text)
    except ValueError:
        raise CliError("The batonworks service did not answer as expected.") from None
    if result.is_error:
        raise CliError(str(payload.get("error") or text[:200]) if isinstance(payload, dict) else text[:200])
    return payload


NO_READY_FLOW = ("No flow is ready: its agents have no model. Add a provider and a model for them in config/private/agents.json, "
                 "then restart the service.")


class McpFlowClient:
    """The flow tools of the running service, over its MCP endpoint."""

    async def __aenter__(self) -> McpFlowClient:
        self._stack = AsyncExitStack()
        try:
            config = load_service_config(create=False)
            http = hub_http_client(config.token)
            await self._stack.enter_async_context(http)
            self._client = await self._stack.enter_async_context(Client(
                streamable_http_client(f"http://{config.host}:{config.port}/mcp", http_client=http),
                client_info=Implementation(name="baton", version="0.1.0"),
            ))
        except Exception:
            await self._stack.aclose()
            raise CliError(NOT_RUNNING) from None
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._stack.aclose()

    async def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if tool == "flow__start" and tool not in {listed.name for listed in (await self._client.list_tools()).tools}:
            raise CliError(NO_READY_FLOW)
        return decode(await self._client.call_tool(tool, arguments))


class AdminClient:
    """The admin routes of the running service, with the admin token from its connection file. Synchronous: an admin
    command is a short question and answer. A refusal or an unreachable service raises CliError; the token is only
    ever sent to the service on 127.0.0.1 (the connection loader refuses any other address)."""

    def __init__(self, *, opener: Callable[..., Any] = OPENER.open, connection_file: Path | None = None) -> None:
        try:
            self._connection = load_connection(connection_file)
        except ConnectionMissing:
            raise CliError(NOT_RUNNING) from None
        self._opener = opener

    def pending(self) -> list[dict[str, Any]]:
        return self._call("GET", "/dashboard/api/runs?state=awaiting_gate")["runs"]

    def gate_page(self, run_id: str, gate: str, offset: int) -> dict[str, Any]:
        return self._call("GET", f"{_gate_path(run_id, gate)}?offset={offset}&limit={SUBJECT_PAGE_CHARS}")

    def decide(self, run_id: str, gate: str, action: str, digest: str, *, channel: str) -> dict[str, Any]:
        return self._call("POST", _gate_path(run_id, gate), {"action": action, "digest": digest}, channel=channel)

    def remove_worktree(self, run_id: str) -> dict[str, Any]:
        return self._call("POST", f"/dashboard/api/runs/{quote(run_id, safe='')}/worktree/remove", {})

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None, *, channel: str | None = None) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._connection.token}"}
        if method == "POST":
            headers["Content-Type"] = "application/json"
        if channel is not None:
            headers["X-Batonworks-Channel"] = channel
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(f"{self._connection.url}{path}", data=data, headers=headers, method=method)
        try:
            with self._opener(request, timeout=ADMIN_TIMEOUT_SECONDS) as response:
                raw = response.read()
        except HTTPError as refused:
            raise CliError(_reason(refused)) from None
        except (URLError, OSError):
            raise CliError(NOT_RUNNING) from None
        try:
            value = json.loads(raw.decode("utf-8"))
        except ValueError:
            value = None
        if not isinstance(value, dict):
            raise CliError("The batonworks service did not answer as expected.")
        return value


def _gate_path(run_id: str, gate: str) -> str:
    return f"/dashboard/api/runs/{quote(run_id, safe='')}/gates/{quote(gate, safe='')}"


def _reason(refused: HTTPError) -> str:
    """The plain sentence the service gave for a refusal, or its status when it gave none."""
    try:
        error = json.loads(refused.read().decode("utf-8")).get("error")
    except (OSError, ValueError, AttributeError):
        error = None
    return error if isinstance(error, str) and error else f"The service refused the request (HTTP {refused.code})."


@dataclass
class _Parsed:
    kind: str
    request: str = ""
    run_id: str = ""
    gate: str = ""
    choice: str | None = None
    options: dict[str, str] = field(default_factory=dict)  # project, env
    answers: dict[str, str] = field(default_factory=dict)  # --input pairs


def _parse(args: list[str]) -> _Parsed:
    named = bool(args) and args[0] in ("run", "status", "answer", "approve", "reject", "worktree")
    kind, rest = (args[0], args[1:]) if named else ("run", args)
    words, options, answers = [], {}, {}
    index = 0
    while index < len(rest):
        item = rest[index]
        if item in ("--project", "--env", "--input"):
            if index + 1 >= len(rest):
                raise UsageError(f"{item} needs a value.")
            value, index = rest[index + 1], index + 2
            if item == "--input":
                key, equals, text = value.partition("=")
                if not equals or not key or not text:
                    raise UsageError("--input takes key=value, for example --input project=orders.")
                answers[key] = text
            else:
                options[item[2:]] = value
        else:
            words.append(item)
            index += 1
    return _check(kind, words, options, answers)


def _check(kind: str, words: list[str], options: dict[str, str], answers: dict[str, str]) -> _Parsed:
    if kind == "run":
        if not words:
            raise UsageError("Say what to do: baton \"read ticket AB-123 and analyze it\".")
        return _Parsed("run", request=" ".join(words), options=options)
    if kind in ("approve", "reject", "worktree") and (options or answers):
        raise UsageError(f"{kind} takes no options.")
    if kind == "status":
        if len(words) > 1:
            raise UsageError("status takes at most one run ID.")
        return _Parsed("status", run_id=words[0]) if words else _Parsed("gates")
    if kind in ("approve", "reject"):
        if len(words) != 2 or words[1] not in GATES:
            raise UsageError(f"{kind} needs a run ID and a gate: {' or '.join(GATES)}.")
        return _Parsed(kind, run_id=words[0], gate=words[1])
    if kind == "worktree":
        if len(words) != 2 or words[0] != "remove":
            raise UsageError("worktree needs: remove <run_id>.")
        return _Parsed("worktree", run_id=words[1])
    if not words or len(words) > 2 or (len(words) == 2) == bool(answers):
        raise UsageError("answer needs a run ID and either a choice or --input pairs.")
    return _Parsed("answer", run_id=words[0], choice=words[1] if len(words) == 2 else None, answers=answers)


def main(
    argv: list[str] | None = None, *, client_factory: Callable[[], Any] = McpFlowClient, out: Callable[[str], None] = print,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, admin_factory: Callable[[], Any] = AdminClient,
    ask: Callable[[str], str] = input, interactive: Callable[[], bool] = lambda: sys.stdin.isatty() and sys.stdout.isatty(),
) -> int:
    try:
        parsed = _parse(sys.argv[1:] if argv is None else list(argv))
    except UsageError as problem:
        out(str(problem))
        for line in USAGE:
            out(line)
        return 2
    try:
        if parsed.kind in ADMIN_KINDS:
            _admin(parsed, admin_factory(), out, ask, interactive)
        else:
            asyncio.run(_execute(parsed, client_factory, out, sleep))
    except CliError as problem:
        out(f"Error: {problem}")
        return 1
    return 0


def _admin(parsed: _Parsed, admin: Any, out: Callable[[str], None], ask: Callable[[str], str], interactive: Callable[[], bool]) -> None:
    if parsed.kind == "gates":
        _list_gates(admin, out)
    elif parsed.kind == "worktree":
        removed = admin.remove_worktree(parsed.run_id)
        out(f"Removed the worktree of {parsed.run_id}: {removed['path']}" if removed.get("removed")
            else f"{parsed.run_id} has no worktree to remove.")
    else:
        _decide(admin, parsed, out, ask, interactive)


def _list_gates(admin: Any, out: Callable[[str], None]) -> None:
    waiting = admin.pending()
    if not waiting:
        out("No run is waiting for a gate.")
        return
    for item in waiting:
        out(f"{item['run_id']}: {item['gate']} gate ({item['pipeline']}) {item['summary']}")
    out("Decide with: baton approve <run_id> <gate>   or: baton reject <run_id> <gate>")


def _read_subject(admin: Any, run_id: str, gate: str) -> tuple[str, str, str]:
    """The whole subject of a gate, page by page, with the digest of what was read and the gate's state."""
    pages: list[str] = []
    digest, offset = "", 0
    while offset is not None:
        page = admin.gate_page(run_id, gate, offset)
        if pages and page["digest"] != digest:
            raise CliError("The gate changed while it was being read. Run the command again.")
        digest = page["digest"]
        pages.append(page["subject"])
        following = page["next_offset"]
        if following is not None and following <= offset:
            raise CliError("The batonworks service did not answer as expected.")
        offset = following
    return digest, "".join(pages), page["state"]


def _plain(text: str) -> str:
    """The text without control and formatting characters (an escape sequence could redraw the lines being approved)."""
    return "".join(char for char in text if char in "\n\t" or char.isprintable())


def _decide(admin: Any, parsed: _Parsed, out: Callable[[str], None], ask: Callable[[str], str], interactive: Callable[[], bool]) -> None:
    run_id, gate = parsed.run_id, parsed.gate
    if not interactive():  # `echo y | baton approve` is a program deciding, not the user (FR-047)
        raise CliError(f"{parsed.kind} needs a terminal: type the answer yourself, it cannot be piped in.")
    digest, subject, state = _read_subject(admin, run_id, gate)
    if state != "pending":
        raise CliError(f"The {gate} gate of {run_id} was already {state}.")
    out(f"The {gate} gate of {run_id} asks you to {parsed.kind}:")
    out(_plain(subject))
    out("")
    try:
        answer = ask(f"{parsed.kind.capitalize()} the {gate} of {run_id}? [y/N] ")
    except EOFError:  # nobody is there to answer: that is a no
        answer = ""
    if answer.strip().lower() != "y":
        out("Nothing was sent. The gate is still waiting.")
        return
    decided = admin.decide(run_id, gate, parsed.kind, digest, channel=CHANNEL)
    out(f"{run_id}: the {gate} gate is {decided['state']}")


async def _execute(parsed: _Parsed, client_factory: Callable[[], Any], out: Callable[[str], None], sleep: Callable[[float], Awaitable[None]]) -> None:
    async with client_factory() as flow:
        if parsed.kind == "run":
            await _run(flow, parsed, out, sleep)
        elif parsed.kind == "status":
            _show(await flow.call("flow__status", {"run_id": parsed.run_id}), out)
        else:
            arguments: dict[str, Any] = {"run_id": parsed.run_id}
            arguments.update({"choice": parsed.choice} if parsed.choice is not None else {"input": parsed.answers})
            answered = await flow.call("flow__answer", arguments)
            out(f"{answered['run_id']}: {answered['state']}")
            if answered.get("note"):
                out(answered["note"])
            if answered["run_id"] != parsed.run_id:
                out(f"A new run started. Follow it with: baton status {answered['run_id']}")


async def _run(flow: Any, parsed: _Parsed, out: Callable[[str], None], sleep: Callable[[float], Awaitable[None]]) -> None:
    started = await flow.call("flow__start", {"request": parsed.request, **parsed.options})
    run_id = started["run_id"]
    out(f"Run {run_id}")
    _show_workflow(started.get("workflow"), out)
    status = started
    while status["state"] not in WAITING:
        await sleep(POLL_SECONDS)
        status = await flow.call("flow__status", {"run_id": run_id})
    if status["state"] == "awaiting_choice":
        await _print_report(flow, run_id, out)
    _show(status, out)


def _show_workflow(workflow: dict[str, Any] | None, out: Callable[[str], None]) -> None:
    if not workflow:
        return
    out(f"Workflow: {workflow.get('pipeline') or 'none'} (project {workflow.get('project') or '-'}, environment {workflow.get('env') or '-'})")
    for key, value in (workflow.get("inputs") or {}).items():
        out(f"  {key}: {value}")
    if workflow.get("agents"):
        out("  agents, in order: " + ", ".join(workflow["agents"]))
    for item in workflow.get("optional_agents") or []:
        out(f"  {item['agent']}: {item['reason']}")
    for item in workflow.get("unavailable") or []:
        out(f"  not available: {item['agent']} ({item['reason']})")
    if workflow.get("budget"):
        budget = workflow["budget"]
        out(f"  budget: {budget['seconds']:g} seconds, {budget['calls']} calls, {budget['rounds']} rounds per agent")
    if "gates" in workflow:
        out("  gates: " + (", ".join(workflow["gates"]) or "none"))


async def _print_report(flow: Any, run_id: str, out: Callable[[str], None]) -> None:
    pages: list[str] = []
    offset: int | None = 0
    try:
        while offset is not None:
            page = await flow.call("flow__detail", {"run_id": run_id, "part": "report", "offset": offset})
            pages.append(page["content"])
            offset = page["next_offset"]
    except CliError:
        return  # a run that ended early has no report; the question below says why
    out("")
    out("".join(pages))


def _show(status: dict[str, Any], out: Callable[[str], None]) -> None:
    flags = [name for name in ("partial", "failed") if status.get(name)]
    out(f"{status['run_id']}: {status['state']}" + (f" ({', '.join(flags)})" if flags else ""))
    for step, state in (status.get("step_states") or {}).items():
        out(f"  {step}: {state}")
    question = status.get("question")
    if question:
        out(question["text"])
        for choice in question.get("choices") or []:
            out(f"  {choice['id']}: {choice['label']}")
        if question.get("choices"):
            out(f"Answer with: baton answer {status['run_id']} <choice>")
        if question.get("fields"):
            out(f"Answer with: baton answer {status['run_id']} " + " ".join(f"--input {name}=<value>" for name in question["fields"]))
    if status.get("gate"):
        out(status["gate"]["how_to_approve"])


if __name__ == "__main__":
    sys.exit(main())
