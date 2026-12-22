"""Per-child supervision of stdio child MCPs.

Each enabled child runs in its own asyncio task that owns its MCP client, transport
task groups, and stderr log, so a child failure (a crash, a closed session, a reader
error) ends only that task's session and never reaches the service task or another
child. The supervisor publishes a live client through `on_connected`, withdraws it
through `on_lost`, and reconnects with exponential backoff until it is stopped.

States: `connecting` (first attempt), `connected`, `reconnecting` (after a failed
attempt or a lost session).

A child's `notifications/tools/list_changed` relists its tools on the same session, then
awaits `on_tools_changed` with the server id; the new listing is then in `supervisor.tools`.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, Protocol, TextIO
from collections.abc import AsyncIterator

import anyio
import httpx2
from mcp import Client, StdioServerParameters
from mcp.client.session import IncomingMessage, MessageHandlerFnT
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Tool, ToolListChangedNotification

from ...core.audit import AuditLog, describe_exception
from .child_logs import CappedLog, pipe_into
from ...core.config import ServerConfig, child_environment

CONNECTING = "connecting"
CONNECTED = "connected"
RECONNECTING = "reconnecting"
# error_type of `server.disconnected` when the session ended without an exception (e.g. the child exited).
CONNECTION_CLOSED = "ConnectionClosed"

logger = logging.getLogger(__name__)


class ChildOpener(Protocol):
    """Opens one child's MCP client; `message_handler` receives the notifications the child sends."""

    def __call__(
        self,
        config: ServerConfig,
        errlog: TextIO,
        on_closed: Callable[[], None],
        *,
        message_handler: MessageHandlerFnT,
    ) -> AbstractAsyncContextManager[Client]: ...


ConnectedCallback = Callable[[str, Client, dict[str, Tool]], None]
LostCallback = Callable[[str], None]
ToolsChangedCallback = Callable[[str], Awaitable[None]]


class ChildUnavailable(RuntimeError):
    """A routed call reached a child that has no live session (connecting or reconnecting)."""


class ChildBusy(RuntimeError):
    """A call waited for a free slot of its child for as long as the child's own call timeout, and gave up."""


@dataclass(frozen=True)
class Backoff:
    """Reconnect delays: `initial` seconds, doubled after each failed attempt, at most `maximum`.

    A session counts as a failed attempt unless it stayed up for `maximum` seconds, so a
    child that crashes right after connecting is not restarted every `initial` seconds.
    """

    initial: float = 1.0
    maximum: float = 60.0

    def delay(self, failures: int) -> float:
        return min(self.maximum, self.initial * 2 ** min(failures, 32))


_DEFAULT_BACKOFF = Backoff()


def open_stdio_client(
    config: ServerConfig,
    errlog: TextIO,
    on_closed: Callable[[], None],
    *,
    encoding_error_handler: Literal["strict", "ignore", "replace"] = "replace",
    message_handler: MessageHandlerFnT | None = None,
) -> Client:
    """A not-yet-entered MCP client for one stdio child; `on_closed` fires when its session ends.

    Undecodable child stdout is replaced instead of crashing the transport reader.
    `message_handler` receives the child's notifications (and transport faults).
    """
    params = StdioServerParameters(
        command=config.command,
        args=list(config.args),
        env=child_environment(config),
        cwd=str(config.cwd),
        encoding_error_handler=encoding_error_handler,
    )
    return Client(_watched(stdio_client(params, errlog=errlog), on_closed), message_handler=message_handler)


@asynccontextmanager
async def open_http_client(
    config: ServerConfig,
    errlog: TextIO,
    on_closed: Callable[[], None],
    *,
    message_handler: MessageHandlerFnT | None = None,
) -> AsyncIterator[Client]:
    """Open one remote/local Streamable HTTP child MCP client; ignores env proxies for credential safety."""
    del errlog
    if not config.url:
        raise ValueError(f"server {config.server_id} has no streamable-http url")
    timeout = httpx2.Timeout(config.connect_timeout_seconds, read=None)
    async with httpx2.AsyncClient(headers=dict(config.headers), timeout=timeout, trust_env=False) as http_client:
        transport = _watched(streamable_http_client(config.url, http_client=http_client), on_closed)
        async with Client(transport, message_handler=message_handler) as client:
            yield client


def open_child_client(
    config: ServerConfig,
    errlog: TextIO,
    on_closed: Callable[[], None],
    *,
    message_handler: MessageHandlerFnT | None = None,
) -> AbstractAsyncContextManager[Client]:
    """Select the stdio or Streamable HTTP transport configured for one child."""
    if config.transport == "streamable-http":
        return open_http_client(config, errlog, on_closed, message_handler=message_handler)
    return open_stdio_client(config, errlog, on_closed, message_handler=message_handler)


@asynccontextmanager
async def _watched(transport: AbstractAsyncContextManager[Any], on_closed: Callable[[], None]) -> AsyncIterator[Any]:
    async with transport as (read_stream, write_stream):
        yield _ClosingReadStream(read_stream, on_closed), write_stream


class _ClosingReadStream:
    """A transport read stream that reports when the session stops reading it (EOF, error, or close).

    The end of the stream is reported as soon as a read finds it, before the session fails its pending requests with
    "Connection closed", so no caller sees a closed session still counted as connected (health check H6)."""

    def __init__(self, inner: Any, on_closed: Callable[[], None]) -> None:
        self._inner = inner
        self._on_closed = on_closed

    @property
    def last_context(self) -> Any:
        return getattr(self._inner, "last_context", None)

    async def receive(self) -> Any:
        try:
            return await self._inner.receive()
        except Exception:
            self._on_closed()
            raise

    def __aiter__(self) -> _ClosingReadStream:
        return self

    async def __anext__(self) -> Any:
        try:
            return await self._inner.__anext__()
        except Exception:  # StopAsyncIteration at EOF, or a transport error
            self._on_closed()
            raise

    async def aclose(self) -> None:
        self._on_closed()
        await self._inner.aclose()

    async def __aenter__(self) -> _ClosingReadStream:
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None,
    ) -> None:
        await self.aclose()


async def list_all_tools(client: Client) -> dict[str, Tool]:
    found: dict[str, Tool] = {}
    page = await client.list_tools()
    while True:
        for tool in page.tools:
            found[tool.name] = tool
        cursor = getattr(page, "next_cursor", None)
        if not cursor:
            return found
        page = await client.list_tools(cursor=cursor)


class ChildSupervisor:
    """Keeps one child MCP connected in its own task; see the module docstring."""

    def __init__(
        self,
        config: ServerConfig,
        audit: AuditLog,
        on_connected: ConnectedCallback,
        on_lost: LostCallback,
        *,
        log_dir: Path,
        opener: ChildOpener = open_child_client,
        backoff: Backoff = _DEFAULT_BACKOFF,
        log_max_bytes: int | None = None,
        on_tools_changed: ToolsChangedCallback | None = None,
    ) -> None:
        self.config = config
        self.state = CONNECTING
        self._audit = audit
        self._on_connected = on_connected
        self._on_lost = on_lost
        self._opener = opener
        self._backoff = backoff
        log_path = log_dir / f"{config.server_id}.log"
        self._stderr_log = CappedLog(log_path) if log_max_bytes is None else CappedLog(log_path, log_max_bytes)
        self._first_attempt_done = asyncio.Event()
        self._scope = anyio.CancelScope()
        self._task: asyncio.Task[None] | None = None
        self._connected_at = 0.0
        self._on_tools_changed = on_tools_changed
        self._tools: dict[str, Tool] = {}
        self._tools_lock = asyncio.Lock()
        self._client: Client | None = None

    @property
    def tools(self) -> dict[str, Tool]:
        """The latest tool listing: the first one on connect, then each relist after a change."""
        return self._tools

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"batonworks-child-{self.config.server_id}")

    async def wait_first_attempt(self) -> None:
        """Return once the first connection attempt has connected, failed, or timed out."""
        await self._first_attempt_done.wait()

    async def stop(self) -> None:
        """Close the session and its process; no reconnect is attempted afterwards."""
        self._scope.cancel()
        if self._task is not None:
            with suppress(asyncio.CancelledError):
                await self._task
        self._stderr_log.close()

    async def _run(self) -> None:
        failures = 0
        try:
            with self._scope:
                while True:
                    was_connected = await self._attempt(failures)
                    stable = was_connected and time.monotonic() - self._connected_at >= self._backoff.maximum
                    failures = 0 if stable else failures + 1
                    self.state = RECONNECTING
                    self._first_attempt_done.set()
                    await anyio.sleep(self._backoff.delay(max(failures - 1, 0)))
        finally:
            self._first_attempt_done.set()  # startup never waits on a supervisor that ended

    async def _attempt(self, failures: int) -> bool:
        """One session: start, handshake, list tools, then serve until it ends. Returns whether it connected."""
        lost = anyio.Event()
        stage, connected, error = "connect", False, None
        errlog = pipe_into(self._stderr_log, self.config.server_id)
        try:
            with anyio.fail_after(self.config.connect_timeout_seconds) as deadline:
                async with self._opener(self.config, errlog, self._mark_lost(lost), message_handler=self._on_message) as client:
                    self._client = client
                    stage = "list_tools"
                    tools = await self._refresh_tools(client)
                    if lost.is_set():  # the stream ended right after the listing: never publish a closed session
                        raise ConnectionError("the child closed its connection during the handshake")
                    deadline.deadline = math.inf
                    connected = True
                    self._publish(client, tools)
                    await lost.wait()
        except Exception as exc:
            error = exc
        finally:
            errlog.close()
            self._client = None
            if connected:
                self._on_lost(self.config.server_id)
        if connected:
            self._report_lost(error)
        else:
            self._report_failed(stage, error, failures)
        return connected

    def _mark_lost(self, lost: anyio.Event) -> Callable[[], None]:
        """The transport's close callback for one session: a connected child is withdrawn at once (its routes stay, calls
        get the reconnecting answer), then the session is torn down. Safe to call more than once."""
        def closed() -> None:
            if self.state == CONNECTED and not lost.is_set():
                self.state = RECONNECTING
                self._on_lost(self.config.server_id)
            lost.set()
        return closed

    async def _refresh_tools(self, client: Client) -> dict[str, Tool]:
        """List the child's tools and store them; the lock keeps stored listings in request order."""
        async with self._tools_lock:
            self._tools = await list_all_tools(client)
            return self._tools

    async def _on_message(self, message: IncomingMessage) -> None:
        """The SDK's message handler: a tools list change relists the child, then tells the callback. Never raises."""
        client = self._client
        if client is None or not isinstance(message, ToolListChangedNotification):
            return
        try:
            await self._refresh_tools(client)
        except Exception as exc:
            logger.warning("Relisting the tools of child %s failed: %s", self.config.server_id, type(exc).__name__)
            return
        await self._notify_tools_changed()

    async def _notify_tools_changed(self) -> None:
        if self._on_tools_changed is None:
            return
        try:
            await self._on_tools_changed(self.config.server_id)
        except Exception as exc:
            logger.warning(
                "The tools-changed callback for child %s failed: %s", self.config.server_id, type(exc).__name__,
            )

    def _publish(self, client: Client, tools: dict[str, Tool]) -> None:
        event = "server.connected" if self.state == CONNECTING else "server.reconnected"
        self.state = CONNECTED
        self._connected_at = time.monotonic()
        self._audit.write(event, server=self.config.server_id, tools_count=len(tools))
        self._first_attempt_done.set()
        self._on_connected(self.config.server_id, client, tools)

    def _report_lost(self, error: BaseException | None) -> None:
        self.state = RECONNECTING
        fields = {"error_type": CONNECTION_CLOSED} if error is None else _error_fields(error)
        self._audit.write("server.disconnected", level=logging.WARNING, server=self.config.server_id, **fields)

    def _report_failed(self, stage: str, error: BaseException | None, failures: int) -> None:
        fields = _error_fields(error) if error is not None else {"error_type": CONNECTION_CLOSED}
        if self.state == CONNECTING:
            event = "server.connect.failed" if stage == "connect" else "server.list_tools.failed"
            self._audit.write(event, level=logging.ERROR, server=self.config.server_id, **fields)
            return
        self._audit.write(
            "server.reconnect.failed", level=logging.WARNING, server=self.config.server_id,
            retry_in_seconds=self._backoff.delay(failures), **fields,
        )


def _error_fields(error: BaseException) -> dict[str, str]:
    error_type, message = describe_exception(error)
    return {"error_type": error_type, "error": message}
