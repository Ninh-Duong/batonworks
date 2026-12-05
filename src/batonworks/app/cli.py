"""`baton`: start a run from a request, follow it, and answer its question (spec 011, US1).

    baton "read ticket AB-123 and analyze it for me"      start a run (also: baton run <request words>)
    baton status <run_id>                                  where a run is
    baton answer <run_id> <choice>                         pick one of the offered choices
    baton answer <run_id> --input project=orders ...       give the missing input

It talks to the running service over the same MCP endpoint an AI client uses, with the client token that Setup keeps in
`config/private/service.json`, so it needs no new credential. It prints plain text and never a token.
"""
from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, Implementation

from ..hub.bridge import hub_http_client
from ..hub.service_config import load_service_config

WAITING = ("awaiting_input", "awaiting_gate", "awaiting_choice", "done", "cancelled")
POLL_SECONDS = 2.0
USAGE = ("Usage: baton <request>             start a run (also: baton run <request> [--project <alias>] [--env <env>])",
         "       baton status <run_id>",
         "       baton answer <run_id> <choice>",
         "       baton answer <run_id> --input <key>=<value> [--input <key>=<value> ...]")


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
            raise CliError("The batonworks service did not answer. Is it running? Start it with: batonctl start") from None
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._stack.aclose()

    async def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return decode(await self._client.call_tool(tool, arguments))


@dataclass
class _Parsed:
    kind: str
    request: str = ""
    run_id: str = ""
    choice: str | None = None
    options: dict[str, str] = field(default_factory=dict)  # project, env
    answers: dict[str, str] = field(default_factory=dict)  # --input pairs


def _parse(args: list[str]) -> _Parsed:
    kind = args[0] if args and args[0] in ("run", "status", "answer") else "run"
    rest = args[1:] if args and args[0] in ("run", "status", "answer") else args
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
    if kind == "status":
        if len(words) != 1:
            raise UsageError("status needs one run ID.")
        return _Parsed("status", run_id=words[0])
    if not words or len(words) > 2 or (len(words) == 2) == bool(answers):
        raise UsageError("answer needs a run ID and either a choice or --input pairs.")
    return _Parsed("answer", run_id=words[0], choice=words[1] if len(words) == 2 else None, answers=answers)


def main(
    argv: list[str] | None = None, *, client_factory: Callable[[], Any] = McpFlowClient, out: Callable[[str], None] = print,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> int:
    try:
        parsed = _parse(sys.argv[1:] if argv is None else list(argv))
    except UsageError as problem:
        out(str(problem))
        for line in USAGE:
            out(line)
        return 2
    try:
        asyncio.run(_execute(parsed, client_factory, out, sleep))
    except CliError as problem:
        out(f"Error: {problem}")
        return 1
    return 0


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
    for item in workflow.get("optional_agents") or []:
        out(f"  {item['agent']}: {item['reason']}")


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
