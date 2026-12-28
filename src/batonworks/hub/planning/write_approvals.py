"""The user's approval of each write a chat in batonworks Status asks for.

A call of a tool that may write, made by the client named CHAT_CLIENT, is refused and kept here until the user decides
in the app (hub/admin/chat_api.py, admin token only, so an agent cannot approve its own call). An approval is bound to
the exact tool and arguments, is used once, and expires. Memory only: arguments are never logged or written to disk.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

# The name batonworks Status gives its bridge (`start.ps1 -ClientName`); only this client needs approvals.
CHAT_CLIENT = "batonworks Chat"
PENDING, APPROVED, REJECTED = "pending", "approved", "rejected"
MAX_REQUESTS = 32

_WAITING = (
    "Policy: {tool} may write, so the user must approve this exact call in batonworks Status first. It has not run. "
    "Say in one sentence what it would change, then end your turn. After the approval, repeat the identical call once."
)
_REJECTED = "Policy: the user rejected this call of {tool}. It has not run. Do not repeat it."


@dataclass
class WriteRequest:
    request_id: str
    tool: str
    server: str
    arguments: dict[str, Any]
    expires: float
    state: str = PENDING

    def public(self) -> dict[str, Any]:
        return {"id": self.request_id, "tool": self.tool, "server": self.server, "arguments": self.arguments}


def _digest(tool: str, arguments: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps([tool, arguments], sort_keys=True, default=str).encode("utf-8")).hexdigest()


class WriteApprovals:
    """The chat's write requests by the digest of tool and arguments."""

    def __init__(self, ttl_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl = ttl_seconds
        self._clock = clock
        self._requests: dict[str, WriteRequest] = {}

    def refusal(self, tool: str, server: str, arguments: Mapping[str, Any]) -> str | None:
        """None when the user approved this exact call (which uses the approval up); else why it does not run."""
        self._prune()
        key = _digest(tool, arguments)
        request = self._requests.get(key)
        if request is None:
            if len(self._requests) >= MAX_REQUESTS:
                return "Policy: too many writes already wait for the user's decision. End your turn."
            request = WriteRequest(secrets.token_urlsafe(12), tool, server, dict(arguments), self._clock() + self._ttl)
            self._requests[key] = request
        if request.state == APPROVED:
            del self._requests[key]
            return None
        return (_REJECTED if request.state == REJECTED else _WAITING).format(tool=tool)

    def pending(self) -> list[dict[str, Any]]:
        self._prune()
        return [request.public() for request in self._requests.values() if request.state == PENDING]

    def decide(self, request_id: str, approve: bool) -> WriteRequest | None:
        """Record the user's decision; None when the request is unknown, decided, or expired."""
        self._prune()
        request = next((r for r in self._requests.values() if r.request_id == request_id and r.state == PENDING), None)
        if request is not None:
            request.state = APPROVED if approve else REJECTED
            request.expires = self._clock() + self._ttl
        return request

    def clear(self) -> None:
        """The user asked something new: nothing asked, approved or rejected before it counts any more."""
        self._requests.clear()

    def _prune(self) -> None:
        now = self._clock()
        self._requests = {key: request for key, request in self._requests.items() if request.expires > now}
