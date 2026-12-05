"""The knowledge base tools: `kb__search` and `kb__read` serve the Markdown files under `kb/` (spec 011, research R7).

Plain Python: the base holds tens to hundreds of small files, so there is no index. Both tools only read, run on a
worker thread, and never leave `kb/`: a path with `..`, an absolute path, a non-Markdown file, or a link that points
outside is refused. No agent writes to `kb/` (FR-023).
"""
from __future__ import annotations

import asyncio
import json
from itertools import islice
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from mcp.types import CallToolResult, TextContent, Tool

from ..core.settings import KbSettings
from ..core.textnorm import fold
from .planning import policy

SEARCH_TOOL = "kb__search"
READ_TOOL = "kb__read"
KB_TOOLS = frozenset({SEARCH_TOOL, READ_TOOL})
AREAS = ("standards", "decisions", "private")
QUERY_CHARS = (2, 200)
MAX_SEARCH_LIMIT = 20
MAX_READ_LIMIT = 400
MATCH_CHARS = 300
READ_LINE_CHARS = 2000


class _ToolError(Exception):
    def __init__(self, error_type: str, message: str) -> None:
        super().__init__(message)
        self.error_type = error_type


class KnowledgeBase:
    """`kb/` as two read-only tools. `root` is the folder; `settings` gives the bounds."""

    def __init__(self, root: Path, settings: KbSettings) -> None:
        self.root = root
        self.settings = settings

    def tool_definitions(self) -> list[Tool]:
        return [
            Tool(
                name=SEARCH_TOOL,
                description=(
                    "Search the shared knowledge base (the Markdown files under kb/: report and coding standards, "
                    "decisions, project notes) for a word or phrase. Case and diacritics are ignored. Returns the path, "
                    "line and text of each match."
                ),
                input_schema=policy.with_plan_id({
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "minLength": QUERY_CHARS[0], "maxLength": QUERY_CHARS[1]},
                        "area": {"type": "string", "enum": list(AREAS), "description": "Only this folder of kb/."},
                        "limit": {"type": "integer", "minimum": 1, "maximum": MAX_SEARCH_LIMIT,
                                  "description": f"Most matches to return (default {self.settings.search_limit})."},
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                }),
                annotations={"readOnlyHint": True},
            ),
            Tool(
                name=READ_TOOL,
                description=(
                    "Read one Markdown file of the knowledge base, a page of lines at a time. `path` is relative to "
                    "kb/ (for example standards/ticket-analysis.md); `next_offset` is the line to ask for next."
                ),
                input_schema=policy.with_plan_id({
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "offset": {"type": "integer", "minimum": 1, "description": "First line to return (default 1)."},
                        "limit": {"type": "integer", "minimum": 1, "maximum": MAX_READ_LIMIT,
                                  "description": f"Most lines to return (default {self.settings.read_lines})."},
                    },
                    "required": ["path"],
                    "additionalProperties": False,
                }),
                annotations={"readOnlyHint": True},
            ),
        ]

    async def call(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        """Run one tool. A bad argument or path is a tool error, never an exception."""
        try:
            if name == SEARCH_TOOL:
                query, area, limit = self._search_arguments(arguments)
                result = await asyncio.to_thread(self._search, query, area, limit)
            elif name == READ_TOOL:
                path, offset, limit = self._read_arguments(arguments)
                result = await asyncio.to_thread(self._read, path, offset, limit)
            else:
                raise _ToolError("invalid_arguments", f"{name} is not a knowledge base tool")
        except _ToolError as error:
            return _result({"error_type": error.error_type, "error": str(error)}, is_error=True)
        return _result(result)

    # --- arguments -----------------------------------------------------------------------------------------

    def _search_arguments(self, arguments: dict[str, Any]) -> tuple[str, str | None, int]:
        query = arguments.get("query")
        if not isinstance(query, str) or not QUERY_CHARS[0] <= len(query) <= QUERY_CHARS[1]:
            raise _ToolError("invalid_arguments", f"query must be text of {QUERY_CHARS[0]} to {QUERY_CHARS[1]} characters")
        area = arguments.get("area")
        if area is not None and area not in AREAS:
            raise _ToolError("invalid_arguments", f"area must be one of: {', '.join(AREAS)}")
        return query, area, _bounded(arguments.get("limit"), self.settings.search_limit, MAX_SEARCH_LIMIT)

    def _read_arguments(self, arguments: dict[str, Any]) -> tuple[str, int, int]:
        path = arguments.get("path")
        if not isinstance(path, str):
            raise _ToolError("invalid_arguments", "path must be text")
        offset = arguments.get("offset", 1)
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 1:
            raise _ToolError("invalid_arguments", "offset must be a whole number of at least 1")
        return path, offset, _bounded(arguments.get("limit"), self.settings.read_lines, MAX_READ_LIMIT)

    # --- the two tools (run on a worker thread) ------------------------------------------------------------

    def _search(self, query: str, area: str | None, limit: int) -> dict[str, Any]:
        needle = fold(query)
        base = self.root / area if area else self.root
        matches: list[dict[str, Any]] = []
        for path in sorted(base.rglob("*.md")) if base.is_dir() else ():
            if not self._searchable(path):
                continue
            relative = path.relative_to(self.root).as_posix()
            for number, line in enumerate(path.read_text(encoding="utf-8-sig", errors="replace").splitlines(), 1):
                if needle in fold(line):
                    if len(matches) == limit:
                        return {"matches": matches, "truncated": True}
                    matches.append({"path": relative, "line": number, "text": line.rstrip()[:MATCH_CHARS]})
        return {"matches": matches, "truncated": False}

    def _read(self, path: str, offset: int, limit: int) -> dict[str, Any]:
        target = self._resolve(path)
        with target.open(encoding="utf-8-sig", errors="replace") as handle:
            lines = [line.rstrip("\r\n")[:READ_LINE_CHARS] for line in islice(handle, offset - 1, offset + limit)]
        return {
            "path": target.relative_to(self.root.resolve()).as_posix(),
            "offset": offset,
            "lines": lines[:limit],
            "next_offset": offset + limit if len(lines) > limit else None,
        }

    # --- paths ---------------------------------------------------------------------------------------------

    def _searchable(self, path: Path) -> bool:
        try:
            inside = path.is_file() and path.resolve().is_relative_to(self.root.resolve())
            return inside and path.stat().st_size <= self.settings.max_file_bytes
        except OSError:
            return False

    def _resolve(self, path: str) -> Path:
        """The Markdown file `path` names inside kb/, or a tool error."""
        text = path.replace("\\", "/")
        parts = PurePosixPath(text).parts
        if (not text or "\x00" in text or ".." in parts or PurePosixPath(text).is_absolute()
                or PureWindowsPath(text).drive or not text.lower().endswith(".md")):
            raise _ToolError("invalid_path", "path must be a Markdown file inside kb/, written relative to kb/ without '..'")
        target = (self.root / text).resolve()
        if not target.is_relative_to(self.root.resolve()):
            raise _ToolError("invalid_path", "path leaves kb/")
        if not target.is_file():
            raise _ToolError("not_found", f"kb/{text} does not exist")
        return target


def _bounded(value: Any, default: int, maximum: int) -> int:
    """`value` as a whole number from 1 to `maximum`; `default` when it is absent."""
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise _ToolError("invalid_arguments", f"limit must be a whole number from 1 to {maximum}")
    return value


def _result(payload: dict[str, Any], *, is_error: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))], is_error=is_error)
