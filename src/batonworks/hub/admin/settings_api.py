"""Hub settings over HTTP, so local clients (the desktop status app) never edit a Hub file themselves.

Only booleans, child ids and access group names go in or out. `hub_settings` stays the only writer of `hub.json`, and
`batonctl` the only owner of the sign-in task; both run off the event loop.
"""
from __future__ import annotations

import asyncio
from typing import Any
from collections.abc import Awaitable, Callable, Mapping

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import control
from .. import hub_settings
from ..children.access_runtime import ALL_ENVS
from ...core.child_requirements import remaining_keys
from ...core.access import Access
from ...core.config import ConfigError, ServerSwitch
from ...core.extensions import ACTIVITY_UI, BITNET


SourceReports = Mapping[str, Mapping[str, str]]
_NO_REPORTS: SourceReports = {}
AccessGroups = Mapping[str, list[dict[str, Any]]]
_NO_GROUPS: AccessGroups = {}


def settings_payload(
    settings: hub_settings.HubSettings, reports: SourceReports = _NO_REPORTS, groups: AccessGroups = _NO_GROUPS,
) -> dict[str, Any]:
    return {
        "editable": settings.editable,
        "activity_ui": settings.activity_ui,
        "bitnet": settings.bitnet,
        "servers": [{**_server_payload(item, reports.get(item.server_id)), "access": groups.get(item.server_id)}
                    for item in settings.servers],
    }


def _server_payload(item: ServerSwitch, report: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Names and states only: the missing key paths, never the values behind them.

    A group the child reports as set through `baton_health` (for example from its own local files) is not missing.
    `state` is "unchecked" for an enabled child that has gaps in the Hub's file but no report: it keeps its values
    in its own files, which the Hub cannot read, so the gaps may not be real.
    """
    missing = remaining_keys(item.missing_groups, report) if item.missing_groups else item.missing
    return {
        "id": item.server_id,
        "enabled": item.enabled,
        "reason": item.reason,
        "missing": list(missing),
        "requirements": item.requirements,
        "config_file_exists": item.config_file_exists,
        "state": "unchecked" if item.enabled and missing and report is None else "checked",
    }


async def _enabled(request: Request) -> bool | None:
    """The `{"enabled": true|false}` body, or None when it is anything else."""
    try:
        body = await request.json()
    except ValueError:
        return None
    value = body.get("enabled") if isinstance(body, dict) else None
    return value if isinstance(value, bool) else None


async def _access_change(request: Request) -> tuple[str, str, bool] | None:
    """The `{"group", "env", "enabled"}` body, or None when it is anything else."""
    try:
        body = await request.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    group, env, enabled = body.get("group"), body.get("env"), body.get("enabled")
    return (group, env, enabled) if isinstance(group, str) and isinstance(env, str) and isinstance(enabled, bool) else None


def _error(message: str, status_code: int) -> Response:
    return JSONResponse({"error": message}, status_code=status_code)


class SettingsHandlers:
    def __init__(
        self,
        *,
        store: Any = hub_settings,
        read_autostart: Callable[[], dict[str, bool]] = control.autostart_state,
        write_autostart: Callable[[str, bool], dict[str, bool]] = control.set_autostart,
        source_reports: Callable[[], SourceReports] | None = None,
        reload_server: Callable[[str], Awaitable[bool]] | None = None,
    ) -> None:
        self.store, self.read_autostart, self.write_autostart = store, read_autostart, write_autostart
        self.source_reports = source_reports
        self.reload_server = reload_server
        self.access_groups: Callable[[], AccessGroups] = lambda: _NO_GROUPS
        self.apply_access: Callable[[str, Access], None] = lambda _server_id, _access: None
        self._access_lock = asyncio.Lock()  # a saved switch is applied before the next one is saved

    def use_access(self, groups: Callable[[], AccessGroups], apply: Callable[[str, Access], None]) -> None:
        """Where the running Hub knows its children's access groups, and applies a saved switch (set by DashboardHandlers)."""
        self.access_groups, self.apply_access = groups, apply

    def use_source_reports(self, source_reports: Callable[[], SourceReports]) -> None:
        """Where the running Hub keeps its children's `baton_health` reports (set by DashboardHandlers)."""
        if self.source_reports is None:
            self.source_reports = source_reports

    def use_reload_server(self, reload_server: Callable[[str], Awaitable[bool]]) -> None:
        """Live child hot-toggle hook on the running Hub runtime (set by DashboardHandlers)."""
        if self.reload_server is None:
            self.reload_server = reload_server

    def routes(self) -> list[Route]:
        return [
            Route("/dashboard/api/settings", self.settings, methods=["GET"]),
            Route("/dashboard/api/settings/tracking", self.tracking, methods=["POST"]),
            Route("/dashboard/api/settings/bitnet", self.bitnet, methods=["POST"]),
            Route("/dashboard/api/settings/servers/{server_id:str}", self.server, methods=["POST"]),
            Route("/dashboard/api/settings/servers/{server_id:str}/access", self.access, methods=["POST"]),
            Route("/dashboard/api/settings/servers/{server_id:str}/config-file", self.config_file, methods=["POST"]),
            Route("/dashboard/api/settings/files/{name:str}", self.private_file, methods=["POST"]),
            Route("/dashboard/api/settings/autostart", self.autostart, methods=["GET", "POST"]),
        ]

    async def _read(self, **extra: Any) -> Response:
        try:
            settings = await asyncio.to_thread(self.store.read_settings)
            reports = self.source_reports() if self.source_reports is not None else _NO_REPORTS
            return JSONResponse({**settings_payload(settings, reports, self.access_groups()), **extra})
        except (ConfigError, OSError):
            return _error("Hub settings could not be read.", 500)

    async def settings(self, _request: Request) -> Response:
        return await self._read()

    async def tracking(self, request: Request) -> Response:
        enabled = await _enabled(request)
        if enabled is None:
            return _error('Expected {"enabled": true|false}.', 400)
        return await self._write(self.store.set_extension, ACTIVITY_UI, enabled)

    async def bitnet(self, request: Request) -> Response:
        enabled = await _enabled(request)
        if enabled is None:
            return _error('Expected {"enabled": true|false}.', 400)
        return await self._write(self.store.set_extension, BITNET, enabled)

    async def server(self, request: Request) -> Response:
        enabled = await _enabled(request)
        if enabled is None:
            return _error('Expected {"enabled": true|false}.', 400)
        server_id = request.path_params["server_id"]
        try:
            current = await asyncio.to_thread(self.store.read_settings)
        except (ConfigError, OSError):
            return _error("Hub settings could not be read.", 500)
        if server_id not in {item.server_id for item in current.servers}:
            return _error("Unknown child MCP.", 404)
        try:
            await asyncio.to_thread(self.store.set_server_enabled, server_id, enabled)
        except (ConfigError, OSError):
            return _error("Hub settings could not be changed here.", 409)
        reloaded = False
        if self.reload_server is not None:
            try:
                await self.reload_server(server_id)
                reloaded = True
            except (ConfigError, OSError):
                reloaded = False
        return await self._read(reloaded=reloaded)

    async def access(self, request: Request) -> Response:
        """Save one access switch and use it from the next call on; nothing changes when saving fails."""
        change = await _access_change(request)
        if change is None:
            return _error('Expected {"group": "...", "env": "dev|stg|prod|all", "enabled": true|false}.', 400)
        group, env, enabled = change
        server_id = request.path_params["server_id"]
        switches = next((item["switches"] for item in self.access_groups().get(server_id, ()) if item["group"] == group), None)
        if switches is None or env not in switches:
            return _error("This child MCP has no such access switch.", 404)
        async with self._access_lock:
            try:
                saved = await asyncio.to_thread(
                    self.store.set_access, server_id, group, None if env == ALL_ENVS else env, enabled)
            except (ConfigError, OSError):
                return _error("Hub settings could not be changed here.", 409)
            self.apply_access(server_id, saved)
        return await self._read()

    async def config_file(self, request: Request) -> Response:
        """Create the child's private file from its template if needed; return its path for the app to open."""
        server_id = request.path_params["server_id"]
        try:
            path = await asyncio.to_thread(self.store.prepare_child_config, server_id)
        except KeyError:
            return _error("Unknown child MCP.", 404)
        except ConfigError as exc:
            return _error(str(exc), 409)
        except OSError:
            return _error("The child's config file could not be created.", 500)
        return JSONResponse({"path": str(path)})

    async def private_file(self, request: Request) -> Response:
        """Create `projects.json` or `agents.json` from its template if needed; return its path for the app to open."""
        try:
            path = await asyncio.to_thread(self.store.prepare_private_file, request.path_params["name"])
        except KeyError:
            return _error("Unknown private file.", 404)
        except (ConfigError, OSError):
            return _error("The private file could not be created.", 500)
        return JSONResponse({"path": str(path)})

    async def _write(self, write: Callable[..., None], *args: Any) -> Response:
        """Apply one change; a custom config (BATONWORKS_CONFIG) or an unreadable file is a conflict."""
        try:
            await asyncio.to_thread(write, *args)
        except (ConfigError, OSError):
            return _error("Hub settings could not be changed here.", 409)
        return await self._read()

    async def autostart(self, request: Request) -> Response:
        """The Hub's sign-in task only; the desktop app manages its own."""
        try:
            if request.method == "GET":
                state = await asyncio.to_thread(self.read_autostart)
            else:
                enabled = await _enabled(request)
                if enabled is None:
                    return _error('Expected {"enabled": true|false}.', 400)
                state = await asyncio.to_thread(self.write_autostart, "hub", enabled)
        except OSError:
            return _error("The sign-in task could not be read or changed.", 503)
        return JSONResponse({"hub": state["hub"]})
