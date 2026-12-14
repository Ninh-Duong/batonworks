"""Progress and `_meta` forwarding shared by the Hub server and the stdio bridge. Leaf module: no batonworks imports.

A client's `_meta` has connection keys (the SDK sets them per connection) and a progress token. The Hub never forwards
the connection keys or the token to a child; the child's progress is relayed under the client's own token.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from time import monotonic
from typing import Any

from mcp.types import CLIENT_CAPABILITIES_META_KEY, CLIENT_INFO_META_KEY, PROTOCOL_VERSION_META_KEY

# The SDK's _meta key for the progress token (RequestParamsMeta.progress_token).
PROGRESS_TOKEN_KEY = "progress_token"
# The client's connection keys; the Hub connection has its own.
CONNECTION_META_KEYS = frozenset({PROTOCOL_VERSION_META_KEY, CLIENT_INFO_META_KEY, CLIENT_CAPABILITIES_META_KEY})

ProgressSender = Callable[[float, float | None, str | None], Awaitable[None]]


def progress_token(meta: Mapping[str, Any] | None) -> Any | None:
    """The client's progress token, or None when it sent none."""
    return (meta or {}).get(PROGRESS_TOKEN_KEY)


def forwarded_meta(meta: Mapping[str, Any] | None) -> dict[str, Any]:
    """The downstream request's _meta without the connection keys and the progress token."""
    skip = CONNECTION_META_KEYS | {PROGRESS_TOKEN_KEY}
    return {key: value for key, value in (meta or {}).items() if key not in skip}


def progress_sender(ctx: Any, token: Any) -> ProgressSender:
    """A sender that re-sends progress to the client under its own token, on the request's own stream."""

    async def send(progress: float, total: float | None, message: str | None) -> None:
        await ctx.session.send_progress_notification(
            token, progress, total, message, related_request_id=ctx.request_id,
        )

    return send


class Heartbeat:
    """Keeps a long call alive for a client that sent a progress token: one notification each `interval` seconds, so the
    call does not look frozen. A child's own progress (`forward`) counts as a notification and holds the next one back.

    `async with` runs the ticker for the length of the call. With no sender (the client sent no token) or an interval of
    0 it does nothing. Every value sent is larger than the one before, as the MCP progress rules ask.
    """

    def __init__(self, send: ProgressSender | None, interval: float, label: str = "call") -> None:
        self._send, self._interval, self._label = send, interval, label
        self._value = 0.0
        self._last = 0.0
        self._task: asyncio.Task[None] | None = None

    async def forward(self, progress: float, total: float | None, message: str | None) -> None:
        """A child's own progress, sent as it is (only wired when the client sent a token)."""
        self._value, self._last = max(self._value, progress), monotonic()
        await self._send(progress, total, message)

    async def notify(self, message: str) -> None:
        """One notification with a value above every value sent so far; a client that left is not an error."""
        if self._send is None:
            return
        self._value, self._last = self._value + 1, monotonic()
        try:
            await self._send(self._value, None, message)
        except Exception:
            pass

    async def _run(self) -> None:
        started = self._last
        while True:
            wait = self._last + self._interval - monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            else:
                await self.notify(f"{self._label}: still running, {round(monotonic() - started)} s")

    async def __aenter__(self) -> Heartbeat:
        if self._send is not None and self._interval > 0:
            self._last = monotonic()
            self._task = asyncio.create_task(self._run(), name="batonworks-heartbeat")
        return self

    async def __aexit__(self, *_exc: object) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
