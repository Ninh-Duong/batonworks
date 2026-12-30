"""The Hub's settings and service control, over its HTTP API: the app never edits a Hub file itself.

Every call raises OSError (the Hub is unreachable or refused) or ValueError (no connection file, or an
unexpected answer); the window turns either into a footer message.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote

from . import gates, status
from .constants import APP_NAME
from .connection import load_connection

CONTROL_COMMANDS = ("restart", "stop")
UPDATE_PATH = "/dashboard/api/update"


@dataclass(frozen=True)
class UpdateStatus:
    run_id: str
    state: str
    components: tuple[dict[str, Any], ...]
    events: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class AccessGroup:
    """What a child can do, as it declares it, and the user's switches: environment (or `all`) -> on."""
    group: str
    switches: dict[str, bool] | None  # None: the child does not support the group


@dataclass(frozen=True)
class ServerSwitch:
    server_id: str
    enabled: bool
    # Why an enabled child cannot run yet (for example "credentials required"), else None.
    reason: str | None = None
    # Required key paths still empty (names only), the state of the child's requirements file
    # (`declared`, `none`, or `invalid`), and whether its private config file exists.
    missing: tuple[str, ...] = ()
    requirements: str = "none"
    config_file_exists: bool = False
    # "unchecked": the child keeps its values in its own files, which the Hub cannot read.
    state: str = "checked"
    # None while the child is off or not connected: only a connected child says what it can do.
    access: tuple[AccessGroup, ...] | None = None


@dataclass(frozen=True)
class HubSettings:
    activity_ui: bool
    servers: tuple[ServerSwitch, ...]
    # False when the Hub runs with a custom BATONWORKS_CONFIG: the app then only shows the values.
    editable: bool
    bitnet: bool = False


def settings_from(value: dict[str, Any]) -> HubSettings:
    servers = value.get("servers")
    if not isinstance(servers, list) or not all(isinstance(item, dict) for item in servers):
        raise ValueError("The Hub returned unexpected settings")
    switches = tuple(_switch_from(item) for item in servers)
    return HubSettings(
        value.get("activity_ui") is True,
        switches,
        value.get("editable") is True,
        bitnet=value.get("bitnet") is True,
    )


def _switch_from(item: dict[str, Any]) -> ServerSwitch:
    missing = item.get("missing")
    requirements = item.get("requirements")
    return ServerSwitch(
        str(item.get("id")),
        item.get("enabled") is True,
        item.get("reason") if isinstance(item.get("reason"), str) else None,
        missing=tuple(key for key in missing if isinstance(key, str)) if isinstance(missing, list) else (),
        requirements=requirements if requirements in {"declared", "none", "invalid"} else "none",
        config_file_exists=item.get("config_file_exists") is True,
        state="unchecked" if item.get("state") == "unchecked" else "checked",
        access=_access_from(item.get("access")),
    )


def _access_from(value: Any) -> tuple[AccessGroup, ...] | None:
    if not isinstance(value, list):
        return None
    return tuple(AccessGroup(str(item.get("group")), switches if isinstance(switches := item.get("switches"), dict) else None)
                 for item in value if isinstance(item, dict))


@dataclass(frozen=True)
class WriteRequest:
    """A write the Chat page's agent asked for, exactly as it would run."""

    id: str
    tool: str
    server: str
    arguments: dict[str, Any]


class HubClient:
    def __init__(self, *, opener: status.Opener = status.OPENER.open, connection_file: Path | None = None) -> None:
        self.opener, self.connection_file = opener, connection_file

    def _call(self, path: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> dict[str, Any]:
        connection = load_connection(self.connection_file)
        method = "GET" if body is None else "POST"
        return status.request_json(
            self.opener, f"{connection.url}{path}", connection.token, method=method, body=body, extra_headers=headers,
        )

    def _gate_call(self, path: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> dict[str, Any]:
        """A gate request; the Hub's refusal (400, 404, 409) comes back as a GateError with its plain sentence."""
        try:
            return self._call(path, body, headers)
        except HTTPError as exc:
            raise gates.GateError(gates.error_sentence(exc)) from exc

    def read_gate_runs(self) -> tuple[gates.GateRun, ...]:
        """The pipeline runs that wait at an approval gate."""
        return gates.runs_from(self._gate_call(gates.RUNS_PATH))

    def read_gate_page(self, run_id: str, gate: str, offset: int) -> gates.GatePage:
        """One page of the plan or the diff, starting at `offset`."""
        page = gates.page_from(self._gate_call(gates.page_path(run_id, gate, offset)))
        gates.check_page(page, gate, offset)
        return page

    def decide_gate(self, run_id: str, gate: str, action: str, digest: str) -> str:
        """Approve or reject a gate with the digest of the text that was read; returns the run's new state."""
        body = gates.decision_body(action, digest)
        return gates.state_from(self._gate_call(gates.gate_path(run_id, gate), body, gates.CHANNEL_HEADERS))

    def start_chat_turn(self, mode: str, new_question: bool) -> None:
        """How the Hub answers the agent's plan question (`auto` or `plan`); a new question drops every older approval."""
        self._call("/dashboard/api/chat/mode", {"mode": mode, "new_question": new_question})

    def read_chat_approvals(self) -> tuple[WriteRequest, ...]:
        """The writes of the Chat page's agent that wait for the user."""
        return tuple(WriteRequest(item["id"], item["tool"], item["server"], item["arguments"])
                     for item in self._call("/dashboard/api/chat/approvals").get("approvals", []))

    def decide_chat_write(self, request_id: str, approve: bool) -> None:
        """Raises OSError when the request has expired."""
        self._call(f"/dashboard/api/chat/approvals/{quote(request_id, safe='')}", {"action": "approve" if approve else "reject"})

    def read_settings(self) -> HubSettings:
        return settings_from(self._call("/dashboard/api/settings"))

    def set_activity_ui(self, enabled: bool) -> None:
        self._call("/dashboard/api/settings/tracking", {"enabled": enabled})

    def set_bitnet(self, enabled: bool) -> None:
        self._call("/dashboard/api/settings/bitnet", {"enabled": enabled})

    def install_bitnet(self) -> None:
        """Start the BitNet install in the Hub; its progress comes with the next status reads."""
        self._call("/dashboard/api/bitnet/install", {})

    def set_server_enabled(self, server_id: str, enabled: bool) -> bool:
        """Save a child's switch; True when the Hub already applied it, so no restart is needed."""
        value = self._call(f"/dashboard/api/settings/servers/{quote(server_id, safe='')}", {"enabled": enabled})
        return value.get("reloaded") is True

    def set_access(self, server_id: str, group: str, env: str, enabled: bool) -> None:
        """One access switch of a child; the Hub saves it and uses it from the next call on."""
        self._call(f"/dashboard/api/settings/servers/{quote(server_id, safe='')}/access",
                   {"group": group, "env": env, "enabled": enabled})

    def prepare_child_config(self, server_id: str) -> str:
        """The child's private config file path, created from its template when missing (the Hub returns only the path)."""
        return self._path_of(self._call(f"/dashboard/api/settings/servers/{quote(server_id, safe='')}/config-file", {}))

    def prepare_private_file(self, name: str) -> str:
        """`projects.json` or `agents.json`: the path, created from its template when missing."""
        return self._path_of(self._call(f"/dashboard/api/settings/files/{quote(name, safe='')}", {}))

    @staticmethod
    def _path_of(value: dict[str, Any]) -> str:
        path = value.get("path")
        if not isinstance(path, str) or not path:
            raise ValueError("The Hub returned no config file path")
        return path

    def read_hub_autostart(self) -> bool:
        return _hub_flag(self._call("/dashboard/api/settings/autostart"))

    def set_hub_autostart(self, enabled: bool) -> bool:
        return _hub_flag(self._call("/dashboard/api/settings/autostart", {"enabled": enabled}))

    def control(self, command: str) -> None:
        """Restart or stop the Hub; starting it is not an HTTP call (system.start_hub)."""
        if command not in CONTROL_COMMANDS:
            raise ValueError(f"Unknown Hub command: {command}")
        self._call(f"/dashboard/api/control/{command}", {})

    def read_update(self) -> UpdateStatus:
        return update_status_from(self._call(UPDATE_PATH))

    def start_update(self) -> UpdateStatus:
        return update_status_from(self._call(UPDATE_PATH, {}))

    def check_updates(self) -> UpdateStatus:
        return update_status_from(self._call(f"{UPDATE_PATH}/check", {}))

    def retry_update(self, components: tuple[str, ...]) -> UpdateStatus:
        return update_status_from(self._call(f"{UPDATE_PATH}/retry", {"components": list(components)}))

    def accept_pins(self, server_id: str | None = None) -> list[dict[str, Any]]:
        body = {"server_id": server_id} if server_id else {}
        accepted = self._call("/dashboard/api/security/pins/accept", body).get("accepted")
        return accepted if isinstance(accepted, list) else []

    @staticmethod
    def read_saved_update() -> UpdateStatus | None:
        """Read the app's sanitized update status while the Hub is restarting."""
        root = os.environ.get("LOCALAPPDATA")
        if not root:
            return None
        try:
            value = json.loads((Path(root) / APP_NAME / "update.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        try:
            return update_status_from(value)
        except ValueError:
            return None


def update_status_from(value: dict[str, Any]) -> UpdateStatus:
    """Accept only the bounded public state shape; never render raw process output."""
    if not isinstance(value, dict):
        raise ValueError("The Hub returned unexpected update status")
    run_id, state = value.get("run_id", ""), value.get("state", "idle")
    components, events = value.get("components", []), value.get("events", [])
    if not isinstance(run_id, str) or len(run_id) > 80 or state not in {"idle", "running", "partial", "complete"}:
        raise ValueError("The Hub returned unexpected update status")
    if not isinstance(components, list) or len(components) > 32 or not all(isinstance(item, dict) for item in components):
        raise ValueError("The Hub returned unexpected update components")
    if not isinstance(events, list) or len(events) > 100 or not all(isinstance(item, dict) for item in events):
        raise ValueError("The Hub returned unexpected update events")
    return UpdateStatus(run_id, state, tuple(components), tuple(events))


def _hub_flag(value: dict[str, Any]) -> bool:
    if not isinstance(value.get("hub"), bool):
        raise ValueError("The Hub returned an unexpected sign-in state")
    return value["hub"]
