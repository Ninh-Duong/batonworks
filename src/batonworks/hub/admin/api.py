from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from collections.abc import Callable

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .chat_api import ChatHandlers
from .control import launch_batonctl
from ..children.access_runtime import AccessMixin
from ...core.extensions import DashboardExtension, status_flags
from .runs_api import GateAdmin, create_run_routes
from .settings_api import SettingsHandlers
from .update_api import UpdateHandlers


class DashboardHandlers:
    """Request handlers for the local Hub API used by the desktop app."""

    def __init__(
        self,
        runtime: Any,
        *,
        control_launcher: Callable[[list[str]], None] | None = None,
        shutdown_callback: Callable[[], None] | None = None,
        extensions: Sequence[DashboardExtension] = (),
        settings: SettingsHandlers | None = None,
        updates: UpdateHandlers | None = None,
    ) -> None:
        self.runtime = runtime
        self.launch_control = control_launcher or launch_batonctl
        self.shutdown_callback = shutdown_callback
        self.extensions = tuple(extensions)
        self.settings = settings or SettingsHandlers()
        source_reports = getattr(runtime, "config_source_reports", None)
        if callable(source_reports):
            self.settings.use_source_reports(source_reports)
        reload_server = getattr(runtime, "reload_server", None)
        if callable(reload_server):
            self.settings.use_reload_server(reload_server)
        if isinstance(runtime, AccessMixin):
            self.settings.use_access(runtime.access_groups, runtime.apply_access)
        self.updates = updates or UpdateHandlers(control_launcher or launch_batonctl)

    def routes(self) -> list[Route]:
        extension_routes = [route for extension in self.extensions for route in extension.routes]
        return [
            Route("/dashboard/api/status", self.status, methods=["GET"]),
            *extension_routes,
            Route("/dashboard/api/control/{command:str}", self.service_control, methods=["POST"]),
            Route("/dashboard/api/service/shutdown", self.request_shutdown, methods=["POST"]),
            Route("/dashboard/api/security/pins/accept", self.accept_pins, methods=["POST"]),
            *self.settings.routes(),
            *self.updates.routes(),
            *ChatHandlers(self.runtime).routes(),
        ]

    def status_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": True,
            "children": self.runtime.child_states(),
            "protocol": self.runtime.protocol_status(),
            "config_incomplete": self.runtime.config_incomplete(),
            "extensions": status_flags(tuple(extension.name for extension in self.extensions)),
        }
        for extension in self.extensions:
            payload.update(extension.status_fields())
        return payload

    async def status(self, _request: Request) -> Response:
        return JSONResponse(self.status_payload())

    async def accept_pins(self, request: Request) -> Response:
        """Accept changed tool pins for one or all connected children (admin token only)."""
        server_id = None
        if await request.body():
            try:
                body = await request.json()
            except ValueError:
                return JSONResponse({"error": "Expected a JSON object."}, status_code=400)
            if not isinstance(body, dict):
                return JSONResponse({"error": "Expected a JSON object."}, status_code=400)
            server_id = body.get("server_id")
            if server_id is not None and (not isinstance(server_id, str) or not server_id.strip()):
                return JSONResponse({"error": "server_id must be a non-empty string."}, status_code=400)
        accept = getattr(self.runtime, "accept_pins", None)
        accepted = accept(server_id) if callable(accept) else []
        return JSONResponse({"accepted": accepted})

    async def service_control(self, request: Request) -> Response:
        command = request.path_params["command"]
        if command not in {"stop", "restart"}:
            return JSONResponse({"error": "Unsupported control."}, status_code=404)
        # A restart keeps the extensions this Hub runs with (for example -Ui).
        flags = [flag for extension in self.extensions for flag in extension.batonctl_flags] if command == "restart" else []
        try:
            self.launch_control([command, *flags])
        except OSError:
            return JSONResponse({"error": "Service control is available only on Windows."}, status_code=503)
        return JSONResponse({"accepted": True, "command": command})

    async def request_shutdown(self, _request: Request) -> Response:
        if self.shutdown_callback is None:
            return JSONResponse({"error": "Service shutdown is unavailable."}, status_code=503)
        self.shutdown_callback()
        return JSONResponse({"accepted": True})


def create_dashboard_routes(
    runtime: Any,
    *,
    control_launcher: Callable[[list[str]], None] | None = None,
    shutdown_callback: Callable[[], None] | None = None,
    extensions: Sequence[DashboardExtension] = (),
    settings: SettingsHandlers | None = None,
    updates: UpdateHandlers | None = None,
    gates: GateAdmin | None = None,
) -> list[Route]:
    handlers = DashboardHandlers(
        runtime,
        control_launcher=control_launcher, shutdown_callback=shutdown_callback, extensions=extensions,
        settings=settings,
        updates=updates,
    )
    return [*handlers.routes(), *(create_run_routes(gates) if gates is not None else [])]
