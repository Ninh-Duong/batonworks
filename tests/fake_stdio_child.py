"""A minimal stdio child MCP for tests and the call-path benchmark.

Test-only behaviors, controlled by environment variables:
- FAKE_CHILD_STDERR: a line written to stderr at start.
- FAKE_CHILD_HANG_INITIALIZE=1: write `pid=<pid>` to stderr and never answer (not even initialize).
- FAKE_CHILD_HOOKS=1: `echo_unicode` with text `exit` exits the process; `badutf8` writes invalid
  UTF-8 to stdout before answering; `badutf8-exit` writes invalid UTF-8 and exits.
- FAKE_CHILD_TOOL_CHANGE=1: its first tools/list sends one notifications/tools/list_changed on
  that request's stream (mcp 2.2.0 drops standalone notifications on a stdio session), and every
  later tools/list also lists `added_tool`.
- FAKE_CHILD_READ_TOOL=1: also lists `read_item`, a read-only tool for the health gate. Its `text` is a command:
  `sleep:<seconds>` answers after that long, `huge:<lines>` answers with that many distinct lines, `exit` exits the
  process mid-call, `fail` answers with an error result, anything else is echoed.
- FAKE_CHILD_BCP=valid|invalid: follows the Batonworks Child Protocol (docs/child-protocol.md): the handshake marker,
  `baton_describe`, `baton_health` and `baton_fetch`, and `read_item`. `valid` describes `read_item` and `echo_unicode`
  (its cache sync); `invalid` answers
  `baton_describe` with a manifest the schema refuses.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time

if os.environ.get("FAKE_CHILD_HANG_INITIALIZE") == "1":
    # Before the heavy imports below: on a busy machine they take seconds, and a test that waits for this line must not
    # depend on how fast they are.
    print(f"pid={os.getpid()}", file=sys.stderr, flush=True)
    time.sleep(3600)

from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    GetPromptRequestParams,
    GetPromptResult,
    ListPromptsResult,
    ListToolsResult,
    PaginatedRequestParams,
    Prompt,
    PromptArgument,
    PromptMessage,
    TextContent,
    Tool,
    ToolListChangedNotification,
)

_LIST_TOOLS_CALLS = 0


def _added_tool() -> Tool:
    return Tool(
        name="added_tool",
        description="Listed after the child announced a tool change.",
        inputSchema={"type": "object", "properties": {}},
    )


async def list_tools(ctx: ServerRequestContext, _params: PaginatedRequestParams | None) -> ListToolsResult:
    global _LIST_TOOLS_CALLS
    _LIST_TOOLS_CALLS += 1
    tools = [Tool(
        name="echo_unicode",
        description="Echo a string with Unicode text.",
        inputSchema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    )]
    if os.environ.get("FAKE_CHILD_BCP"):
        tools.extend(_bcp_tools())
    if os.environ.get("FAKE_CHILD_READ_TOOL") == "1" or os.environ.get("FAKE_CHILD_BCP"):
        tools.append(Tool(
            name="read_item",
            description="Read one item (test commands: sleep:<s>, huge:<lines>, exit, fail).",
            inputSchema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
            annotations={"readOnlyHint": True},
        ))
    if os.environ.get("FAKE_CHILD_TOOL_CHANGE") == "1":
        if _LIST_TOOLS_CALLS == 1:
            await ctx.session.send_notification(ToolListChangedNotification(), related_request_id=ctx.request_id)
        else:
            tools.append(_added_tool())
    return ListToolsResult(tools=tools)


# The protocol pipe, duplicated before the SDK diverts fd 1 to stderr while serving.
_WIRE: int | None = None


def _run_hook(text: str) -> None:
    if text in ("badutf8", "badutf8-exit") and _WIRE is not None:
        os.write(_WIRE, bytes([0xFF, 0xFE]) + b" not utf-8 " + bytes([0xC3]) + b"\n")
    if text in ("exit", "badutf8-exit"):
        os._exit(3)


async def _read_item(text: str) -> CallToolResult:
    command, _, value = text.partition(":")
    if command == "sleep":
        await asyncio.sleep(float(value))
    elif command == "huge":
        lines = "\n".join(f"item {n} status={'ok' if n % 3 else 'late'} owner=team-{n % 7}" for n in range(int(value)))
        return CallToolResult(content=[TextContent(type="text", text=lines)])
    elif command == "exit":
        os._exit(3)
    elif command == "fail":
        return CallToolResult(content=[TextContent(type="text", text="read failed")], isError=True)
    return CallToolResult(content=[TextContent(type="text", text=f"item {text}")])


_MANIFEST = {
    "schema": "batonworks.describe/v1", "protocol": "1.0", "domain": "items",
    "tools": {"read_item": {"kind": "read", "capability": "items.read", "evidence": ["row"],
                            "cache": {"missing_error": "cache_missing", "sync_tool": "echo_unicode"}},
              "echo_unicode": {"kind": "cache_sync", "capability": "items.sync", "writes": "local_cache"}},
}
_HEALTH = {"schema": "batonworks.health/v1", "status": "ok", "groups": {}, "upstream": "skipped"}


def _bcp_tools() -> list[Tool]:
    schemas = {"baton_describe": {}, "baton_health": {"check": {"enum": ["config", "connection"]}},
               "baton_fetch": {"ref": {"type": "string"}}}
    return [Tool(name=name, description=f"Batonworks protocol: {name}.", annotations={"readOnlyHint": True},
                 inputSchema={"type": "object", "properties": properties}) for name, properties in schemas.items()]


def _page(number: int, cursor: str | None) -> dict:
    """Page `number` of a two-page native result (`read_item` with "pages", then `baton_fetch`)."""
    page = {"returned": 1, "total": 2, "ref": "pages-ref", **({"next_cursor": cursor} if cursor else {})}
    return {"schema": "batonworks.result/v1", "status": "partial" if cursor else "ok", "data": {"rows": [number]},
            "evidence": [{"id": f"P{number}", "type": "row", "ref": f"items#{number}"}], "page": page}


def _envelope_result(payload: dict, error: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload))], structuredContent=payload, isError=error)


def _bcp_answer(name: str, arguments: dict) -> CallToolResult:
    if name == "baton_describe":
        payload = _MANIFEST if os.environ.get("FAKE_CHILD_BCP") == "valid" else {"schema": "batonworks.describe/v1"}
    elif name == "baton_health":
        payload = _HEALTH
    elif arguments.get("ref") == "pages-ref" and arguments.get("cursor") == "c2":
        return _envelope_result(_page(2, None))
    else:
        payload = {"schema": "batonworks.result/v1", "status": "error", "error": {"kind": "not_found", "message": "no such ref"}}
        return _envelope_result(payload, error=True)
    return _envelope_result(payload)


async def call_tool(_ctx: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
    if params.name.startswith("baton_"):
        return _bcp_answer(params.name, params.arguments or {})
    if params.name == "read_item" and os.environ.get("FAKE_CHILD_BCP") and params.arguments["text"] == "pages":
        return _envelope_result(_page(1, "c2"))
    if params.name == "read_item":
        return await _read_item(params.arguments["text"])
    if os.environ.get("FAKE_CHILD_HOOKS") == "1":
        _run_hook(params.arguments["text"])
    return CallToolResult(content=[TextContent(type="text", text=f"naïve café 🌺 {params.arguments['text']}")])


async def list_prompts(_ctx: ServerRequestContext, _params: PaginatedRequestParams | None) -> ListPromptsResult:
    return ListPromptsResult(prompts=[Prompt(
        name="child-guide",
        description="Fake child prompt for stdio integration tests.",
        arguments=[PromptArgument(name="task", required=True)],
    )])


async def get_prompt(_ctx: ServerRequestContext, params: GetPromptRequestParams) -> GetPromptResult:
    task = (params.arguments or {}).get("task", "")
    return GetPromptResult(messages=[PromptMessage(role="user", content=TextContent(type="text", text=f"Child task: {task}"))])


async def main() -> None:
    global _WIRE
    if os.environ.get("FAKE_CHILD_HOOKS") == "1":
        _WIRE = os.dup(1)
    if os.environ.get("FAKE_CHILD_STDERR"):
        print(os.environ["FAKE_CHILD_STDERR"], file=sys.stderr, flush=True)
    server = Server(
        "fake-child",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        on_list_prompts=list_prompts,
        on_get_prompt=get_prompt,
    )
    async with stdio_server() as (read_stream, write_stream):
        marker = {"batonworks": {"protocol": "1.0"}} if os.environ.get("FAKE_CHILD_BCP") else None
        await server.run(read_stream, write_stream, server.create_initialization_options(experimental_capabilities=marker, extensions=marker))


if __name__ == "__main__":
    asyncio.run(main())
