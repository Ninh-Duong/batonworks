"""A stand-in for a child MCP client that answers every call with one fixed text and remembers what it was asked."""
from __future__ import annotations

from mcp.types import CallToolResult, TextContent


class RecordingChild:
    """`calls` holds `(tool name, arguments)` for each call, in order."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        self.calls.append((name, arguments))
        return CallToolResult(content=[TextContent(type="text", text=self.text)])
