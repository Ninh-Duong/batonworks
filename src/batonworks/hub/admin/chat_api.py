"""Admin routes for the Chat page of batonworks Status: its plan mode, and the writes that wait for the user.

They sit under `/dashboard/`, where only the admin token is accepted, so an AI client cannot approve its own write.
"""
from __future__ import annotations

from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from ..planning.confirm import MODE_CHOICES


class ChatHandlers:
    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime

    def routes(self) -> list[Route]:
        return [
            Route("/dashboard/api/chat/mode", self.set_mode, methods=["POST"]),
            Route("/dashboard/api/chat/approvals", self.list_approvals, methods=["GET"]),
            Route("/dashboard/api/chat/approvals/{request_id:str}", self.decide, methods=["POST"]),
        ]

    async def set_mode(self, request: Request) -> Response:
        body = await _body(request)
        mode = body.get("mode")
        if mode not in MODE_CHOICES:
            return _error(f"mode must be one of: {', '.join(MODE_CHOICES)}.", 400)
        self.runtime.chat_mode = mode
        if body.get("new_question") is True:
            self.runtime.write_approvals.clear()
        return JSONResponse({"mode": mode})

    async def list_approvals(self, _request: Request) -> Response:
        return JSONResponse({"approvals": self.runtime.write_approvals.pending()})

    async def decide(self, request: Request) -> Response:
        action = (await _body(request)).get("action")
        if action not in ("approve", "reject"):
            return _error('Expected {"action": "approve"|"reject"}.', 400)
        if not self.runtime.decide_write(request.path_params["request_id"], action == "approve"):
            return _error("This request was already decided or has expired.", 409)
        return JSONResponse({"state": "approved" if action == "approve" else "rejected"})


async def _body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _error(message: str, status: int) -> Response:
    return JSONResponse({"error": message}, status_code=status)
