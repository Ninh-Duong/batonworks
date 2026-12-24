"""A minimal child MCP that follows the Batonworks Child Protocol v1 (docs/child-protocol.md). Copy it to start a child.

It serves one domain tool, `list_items` (a paged read), and the three reserved tools the Hub calls: `baton_describe`
(the manifest), `baton_health` (settings and connection) and `baton_fetch` (the next page of a cut result).
Replace ITEMS with your own source, keep the envelope shape, and keep the manifest in step with the tool list.

`TEMPLATE_CHILD_MODE` breaks one rule on purpose, so `scripts/check_child.py` can show its reason:
`bad_manifest`, `no_marker` (no `baton_describe`), `bad_annotation` (a read without `readOnlyHint`), `bad_envelope`.
Run it: `python templates/child-mcp/server.py` (stdio). Check it: `uv run python scripts/check_child.py --command
"python templates/child-mcp/server.py"`.
"""
from __future__ import annotations

import asyncio
import json
import os

from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp.types import CallToolRequestParams, CallToolResult, ListToolsResult, PaginatedRequestParams, TextContent, Tool

MODE = os.environ.get("TEMPLATE_CHILD_MODE", "ok")
ITEMS = [{"id": n, "name": f"item {n}"} for n in range(1, 6)]
PAGE_SIZE = 2
RESULT = "batonworks.result/v1"
MANIFEST = {
    "schema": "batonworks.describe/v1", "protocol": "1.1", "domain": "items",
    "tools": {"list_items": {"kind": "read", "access": "read", "capability": "items.list", "evidence": ["row"],
                             "entities": {"project": "project"}, "limits": {"max_items": PAGE_SIZE}}},
}


def _tool(name: str, description: str, properties: dict, read_only: bool = True) -> Tool:
    return Tool(name=name, description=description, inputSchema={"type": "object", "properties": properties},
                annotations={"readOnlyHint": True} if read_only else None)


def tools() -> list[Tool]:
    listed = [_tool("list_items", "List items, one page at a time.", {"project": {"type": "string"}},
                    read_only=MODE != "bad_annotation")]
    reserved = [("baton_describe", "Batonworks protocol: the manifest.", {}),
                ("baton_health", "Batonworks protocol: settings and connection.", {"check": {"enum": ["config", "connection"]}}),
                ("baton_fetch", "Batonworks protocol: the next page of a result.", {"ref": {"type": "string"}, "cursor": {"type": "string"}})]
    return listed + [_tool(*item) for item in reserved if not (MODE == "no_marker" and item[0] == "baton_describe")]


def page(start: int) -> dict:
    """The page of ITEMS that begins at `start`, as a result envelope; `next_cursor` names the next one."""
    rows = ITEMS[start:start + PAGE_SIZE]
    envelope = {"schema": RESULT, "status": "partial" if start + PAGE_SIZE < len(ITEMS) else "ok", "data": {"items": rows},
                "evidence": [{"id": f"I{row['id']}", "type": "row", "ref": f"items:{row['id']}"} for row in rows],
                "page": {"returned": len(rows), "total": len(ITEMS), "ref": "items"}}
    if start + PAGE_SIZE < len(ITEMS):
        envelope["page"]["next_cursor"] = str(start + PAGE_SIZE)
    return envelope if MODE != "bad_envelope" else {"schema": RESULT, "status": "fine"}


def answer(payload: dict) -> CallToolResult:
    """A structured result plus one text block for clients that read only text; `isError` follows the status."""
    text = json.dumps(payload, ensure_ascii=False)
    return CallToolResult(content=[TextContent(type="text", text=text)], structuredContent=payload,
                          isError=payload.get("status") == "error")


def fetch(arguments: dict) -> dict:
    cursor = str(arguments.get("cursor", ""))
    if arguments.get("ref") != "items" or not cursor.isdigit():
        return {"schema": RESULT, "status": "error", "error": {"kind": "not_found", "message": "unknown or expired ref"}}
    return page(int(cursor))


async def call_tool(_ctx: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
    arguments = params.arguments or {}
    if params.name == "baton_describe":
        return answer({"schema": "wrong"} if MODE == "bad_manifest" else MANIFEST)
    if params.name == "baton_health":  # name each setting group's source, never a value
        return answer({"schema": "batonworks.health/v1", "status": "ok", "groups": {"items": "local"},
                       "upstream": "ok" if arguments.get("check") == "connection" else "skipped"})
    if params.name == "baton_fetch":
        return answer(fetch(arguments))
    if params.name == "list_items":
        return answer(page(0))
    return answer({"schema": RESULT, "status": "error", "error": {"kind": "invalid_input", "message": "unknown tool"}})


async def list_tools(_ctx: ServerRequestContext, _params: PaginatedRequestParams | None) -> ListToolsResult:
    return ListToolsResult(tools=tools())


async def main() -> None:
    server = Server("child-mcp-template", on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
