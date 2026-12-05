"""Optional Hub extensions: the observer contract and the start-time launch flags.

The core tool-call path (`server`, `http`, `dashboard/api.py` core routes) never imports an extension.
`service.py` reads the launch flags once at start and installs only the requested extensions.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Any, Literal, Protocol, get_args, runtime_checkable
from collections.abc import Callable

from mcp.types import CallToolResult, Tool

from .jsonio import read_json
from .config import PRIVATE_ROOT, ConfigError, resolved_config_path

ACTIVITY_UI = "activity-ui"
BITNET = "bitnet"
# Top-level key of the Hub config that keeps extensions on across starts.
EXTENSIONS_KEY = "extensions"
KNOWN_EXTENSIONS = frozenset({ACTIVITY_UI, BITNET})
# Dashboard status flag for each extension, always reported so the UI knows what is installed.
STATUS_FLAGS = {ACTIVITY_UI: "activityUi", BITNET: "bitnet"}
LAUNCH_FILE = PRIVATE_ROOT / "launch.json"

ProcessingOperation = Literal["plan", "child_call", "condense", "job_plan", "local_summary"]
ProcessingState = Literal["started", "succeeded", "failed", "fallback"]
ProcessingSource = Literal["bitnet", "rules", "child", "cache", "fallback", "local"]
ProcessingError = Literal["timeout", "unavailable", "cancelled", "tool_error", "unexpected"]


@dataclass(frozen=True)
class ProcessingEvent:
    """Content-free orchestration metadata; observers must never receive call data."""

    operation: ProcessingOperation
    state: ProcessingState
    source: ProcessingSource
    server_id: str | None = None
    tool_name: str | None = None
    duration_ms: int | None = None
    error_code: ProcessingError | None = None

    def __post_init__(self) -> None:
        for name, codes in (("operation", ProcessingOperation), ("state", ProcessingState),
                            ("source", ProcessingSource), ("error_code", ProcessingError)):
            value = getattr(self, name)
            if value not in get_args(codes) and not (name == "error_code" and value is None):
                raise ValueError("Invalid processing code")
        if self.duration_ms is not None and type(self.duration_ms) is not int:
            raise ValueError("Invalid processing duration")
        if self.duration_ms is not None:
            object.__setattr__(self, "duration_ms", min(3_600_000, max(0, self.duration_ms)))
        for name in ("server_id", "tool_name"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value)):
                object.__setattr__(self, name, None)


class ProcessingObserver(Protocol):
    """Receives fixed, content-free events; perform only bounded in-memory work."""

    def processing_event(self, event: ProcessingEvent) -> None: ...


def emit_processing(observer: ProcessingObserver | None, event: ProcessingEvent) -> None:
    """An optional observer cannot change an operation's result or policy."""
    if observer is not None:
        try:
            observer.processing_event(event)
        except Exception:
            pass


async def processing_step(
    observer: ProcessingObserver | None, operation: ProcessingOperation, action: Awaitable[Any],
    *, source: ProcessingSource = "local",
) -> Any:
    """Observe an existing async stage without changing its result or exception behavior."""
    if observer is None:
        return await action
    started = monotonic()
    emit_processing(observer, ProcessingEvent(operation, "started", source))
    try:
        result = await action
    except (Exception, asyncio.CancelledError) as exc:
        error: ProcessingError = "cancelled" if isinstance(exc, asyncio.CancelledError) else (
            "timeout" if isinstance(exc, TimeoutError) else "unexpected"
        )
        emit_processing(observer, ProcessingEvent(operation, "failed", "fallback",
                        duration_ms=int((monotonic() - started) * 1000), error_code=error))
        raise
    outcome_source = getattr(result, "source", source) if result is not None else "fallback"
    if outcome_source not in ("bitnet", "rules", "local"):
        outcome_source = "fallback"
    state = "fallback" if outcome_source == "fallback" else "succeeded"
    emit_processing(observer, ProcessingEvent(operation, state, outcome_source,
                    duration_ms=int((monotonic() - started) * 1000)))
    return result


@runtime_checkable
class ToolProvider(Protocol):
    """Extra MCP tools that another part serves through the hub. `app` installs the providers at start."""

    def tool_definitions(self) -> Iterable[Tool]: ...

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> CallToolResult: ...


@dataclass(frozen=True)
class PlanContext:
    task: str                                  # the user's request (never logged)
    playbooks: Mapping[str, str]               # playbook id -> "when to use"
    servers: tuple[str, ...]                   # connected child server IDs
    envs: tuple[str, ...]                      # the project's allowed envs ("" tuple when no project)
    now: datetime                              # timezone-aware UTC


@dataclass(frozen=True)
class PlanHints:
    playbook: str | None = None
    servers: tuple[str, ...] = ()
    env: str | None = None
    since: datetime | None = None              # UTC
    until: datetime | None = None              # UTC
    source: str = "rules"                      # "rules" | "bitnet"


class PlanAssistant(Protocol):
    async def hints(self, context: PlanContext) -> PlanHints | None: ...


@dataclass(frozen=True)
class Condensed:
    text: str
    kept_lines: int
    total_lines: int
    source: str                                # "rules" | "bitnet"
    lossless: bool = False


class ResultCondenser(Protocol):
    async def condense(self, text: str, task: str | None) -> Condensed | None: ...


class ObservedCondenser:
    """Observe specialist condensation through the same core-neutral contract."""

    def __init__(self, condenser: ResultCondenser, observer: ProcessingObserver) -> None:
        self.condenser, self.observer = condenser, observer

    async def condense(self, text: str, task: str | None) -> Condensed | None:
        return await processing_step(self.observer, "condense", self.condenser.condense(text, task))


class DraftSummarizer(Protocol):
    async def summarize(self, question: str, findings: list[dict[str, Any]]) -> str | None: ...


class CallObserver(Protocol):
    """Receives call and client metadata; never tool arguments or results.

    The Hub calls observers only when at least one is installed, so the default path pays nothing.
    Observer methods run on the event loop and must not block.
    """

    def call_started(self, server_id: str, tool_name: str, client: str, agent_role: str | None) -> Any:
        """Return a token that is passed back to `call_finished`."""

    def call_finished(self, token: Any, state: str, error_type: str | None, duration_ms: int) -> None:
        """`state` is succeeded, failed, or interrupted."""

    def client_seen(self, ctx: Any) -> None:
        """An MCP request arrived with this request context."""


class ActivitySource(Protocol):
    """Live activity the dashboard can show; provided by the activity UI extension."""

    def activity_snapshot(self, server_ids: tuple[str, ...], tool_counts: dict[str, int]) -> dict[str, Any]: ...

    def client_snapshot(self) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class DashboardExtension:
    """What an extension adds to the dashboard: routes, status fields, and the batonctl flags that keep it on."""

    name: str
    routes: tuple[Any, ...] = ()
    status_fields: Callable[[], dict[str, Any]] = field(default=lambda: {})
    batonctl_flags: tuple[str, ...] = ()


def empty_activity() -> dict[str, Any]:
    return {"children": {}, "events": [], "sequence": 0, "stream_id": None}


def status_flags(installed: tuple[str, ...] | frozenset[str]) -> dict[str, bool]:
    return {flag: name in installed for name, flag in STATUS_FLAGS.items()}


def saved_extensions(config_path: Path | None = None) -> frozenset[str]:
    """Extensions kept on for every start: the `extensions` list in the Hub config (set from the desktop app).

    Never raises: a missing, unreadable, or malformed file means none, and the Hub starts in fast mode.
    """
    try:
        raw = read_json(config_path or resolved_config_path())
        names = raw.get(EXTENSIONS_KEY, [])
    except (OSError, ValueError, AttributeError, ConfigError):
        return frozenset()
    if not isinstance(names, list):
        return frozenset()
    return frozenset(name for name in names if isinstance(name, str))


def read_launch_extensions(path: Path = LAUNCH_FILE, audit: Any = None) -> frozenset[str]:
    """Return the extensions requested for this start, then delete the request.

    `batonctl start|restart -Ui` writes the file; deleting it makes the next start
    (including the logon-triggered one) use the saved mode (`saved_extensions`), fast by default.
    A file that cannot be read, decoded, parsed, or deleted never stops the start: it is logged as
    `launch.file.invalid` (when `audit` is given) and adds nothing.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return frozenset()
    except (OSError, UnicodeDecodeError) as exc:
        return _invalid_launch_file(audit, type(exc).__name__)
    finally:
        _remove_launch_file(path, audit)
    try:
        names = json.loads(text).get("extensions")
    except (ValueError, AttributeError) as exc:
        return _invalid_launch_file(audit, type(exc).__name__)
    if not isinstance(names, list):
        return _invalid_launch_file(audit, "ValueError")
    return frozenset(name for name in names if isinstance(name, str))


def _remove_launch_file(path: Path, audit: Any) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        _invalid_launch_file(audit, type(exc).__name__)


def _invalid_launch_file(audit: Any, error_type: str) -> frozenset[str]:
    if audit is not None:
        audit.write("launch.file.invalid", level=logging.WARNING, error_type=error_type)
    return frozenset()
