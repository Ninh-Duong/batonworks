"""Admin routes for the approval gates of pipeline runs (spec 011, FR-047).

The routes sit under `/dashboard/`, where the bearer middleware accepts only the admin token: an AI client holds the
client token and so cannot reach them. The controller behind them is typed here as a `Protocol` (the hub never imports
`flow`); a refusal is any exception that carries an HTTP `status` and a plain sentence as its message.
"""
from __future__ import annotations

import logging
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

logger = logging.getLogger(__name__)

CHANNEL_HEADER = "x-batonworks-channel"
CHANNELS = ("status-app", "cli")
DEFAULT_PAGE = 4000


class GateAdmin(Protocol):
    """What the routes need from the gate controller."""

    async def pending(self) -> list[dict[str, Any]]: ...

    async def subject(self, run_id: str, gate: str, *, offset: int = 0, limit: int = DEFAULT_PAGE) -> dict[str, Any]: ...

    async def decide(self, run_id: str, gate: str, action: str, digest: str, *, channel: str) -> dict[str, Any]: ...

    async def remove_worktree(self, run_id: str) -> dict[str, Any]: ...


class RunHandlers:
    def __init__(self, controller: GateAdmin) -> None:
        self.controller = controller

    def routes(self) -> list[Route]:
        gate = "/dashboard/api/runs/{run_id:str}/gates/{gate:str}"
        return [
            Route("/dashboard/api/runs", self.list_runs, methods=["GET"]),
            Route(gate, self.read_gate, methods=["GET"]),
            Route(gate, self.decide_gate, methods=["POST"]),
            Route("/dashboard/api/runs/{run_id:str}/worktree/remove", self.remove_worktree, methods=["POST"]),
        ]

    async def list_runs(self, request: Request) -> Response:
        if request.query_params.get("state") != "awaiting_gate":
            return _error("Only state=awaiting_gate is supported.", 400)
        return await _answer(self._pending)

    async def read_gate(self, request: Request) -> Response:
        try:
            offset = int(request.query_params.get("offset", 0))
            limit = int(request.query_params.get("limit", DEFAULT_PAGE))
        except ValueError:
            return _error("offset and limit must be whole numbers.", 400)
        run_id, gate = request.path_params["run_id"], request.path_params["gate"]
        return await _answer(lambda: self.controller.subject(run_id, gate, offset=offset, limit=limit))

    async def decide_gate(self, request: Request) -> Response:
        channel = request.headers.get(CHANNEL_HEADER, "")
        if channel not in CHANNELS:
            return _error(f"Send the header X-Batonworks-Channel: {' or '.join(CHANNELS)}.", 400)
        try:
            body = await request.json()
        except ValueError:
            body = None
        action, digest = (body.get("action"), body.get("digest")) if isinstance(body, dict) else (None, None)
        if action not in ("approve", "reject") or not isinstance(digest, str) or not digest:
            return _error('Expected {"action": "approve"|"reject", "digest": "<the digest that was shown>"}.', 400)
        run_id, gate = request.path_params["run_id"], request.path_params["gate"]
        return await _answer(lambda: self.controller.decide(run_id, gate, action, digest, channel=channel))

    async def remove_worktree(self, request: Request) -> Response:
        return await _answer(lambda: self.controller.remove_worktree(request.path_params["run_id"]))

    async def _pending(self) -> dict[str, Any]:
        return {"runs": await self.controller.pending()}


def create_run_routes(controller: GateAdmin) -> list[Route]:
    return RunHandlers(controller).routes()


async def _answer(call: Any) -> Response:
    """The JSON of the controller's answer, or its refusal as `{error}`; never a stack trace and never the subject."""
    try:
        return JSONResponse(await call())
    except Exception as problem:
        status = getattr(problem, "status", None)
        if isinstance(status, int) and 400 <= status < 500:
            return _error(str(problem), status)
        logger.warning("A gate request failed (%s)", type(problem).__name__)
        return _error("The gate request could not be handled.", 500)


def _error(message: str, status: int) -> Response:
    return JSONResponse({"error": message}, status_code=status)
