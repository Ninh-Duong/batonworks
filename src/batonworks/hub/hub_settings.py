"""Hub settings the desktop app may change: child MCPs on or off, their access switches, and the saved extensions.

Only `servers.<id>.enabled`, `servers.<id>.access` and the top-level `extensions` list are ever written to
`config/private/hub.json`, so the file stays free of secrets; every other key is kept as it is.
This module only saves: the settings API applies a child's switch to the running Hub, an extension waits for the next start.
"""
from __future__ import annotations

import copy
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.access import Access, parse_access
from ..core.jsonio import read_json, write_json_atomic
from ..core import config, private_templates
from ..core.extensions import ACTIVITY_UI, BITNET, EXTENSIONS_KEY, KNOWN_EXTENSIONS, saved_extensions

PRIVATE_FILES = ("projects", "agents")
_EMPTY_CONFIG = {"version": 1, "servers": {}, "features": {}}
# One read-change-write at a time, so two quick clicks cannot lose each other's change.
_CHANGE_LOCK = threading.Lock()


@dataclass(frozen=True)
class HubSettings:
    activity_ui: bool
    servers: tuple[config.ServerSwitch, ...]
    # False with BATONWORKS_CONFIG set: that file belongs to the user, so the app only shows it.
    editable: bool
    bitnet: bool = False


def read_settings(config_path: str | Path | None = None) -> HubSettings:
    path = config.resolved_config_path(config_path)
    saved = saved_extensions(path)
    return HubSettings(
        activity_ui=ACTIVITY_UI in saved,
        servers=config.server_switches(config_path),
        editable=config.uses_default_config(config_path),
        bitnet=BITNET in saved,
    )


def set_server_enabled(server_id: str, enabled: bool, config_path: str | Path | None = None) -> None:
    if server_id not in {switch.server_id for switch in config.server_switches(config_path)}:
        raise config.ConfigError("Unknown child MCP")
    with _CHANGE_LOCK:
        raw = _editable_config(config_path)
        _server_entry(raw, server_id)["enabled"] = bool(enabled)
        _write(config.resolved_config_path(config_path), raw)


def set_access(
    server_id: str, group: str, env: str | None, enabled: bool, config_path: str | Path | None = None,
) -> Access:
    """Save one access switch of a child (`env` None: the whole group) and return all its switches. The caller has
    checked the child and the switch; a malformed `access` already in the file is refused, not replaced."""
    with _CHANGE_LOCK:
        raw = _editable_config(config_path)
        entry = _server_entry(raw, server_id)
        try:
            access = parse_access(entry.get("access", {})).with_value(group, env, enabled)
        except ValueError as exc:
            raise config.ConfigError(f"server {server_id} {exc}") from None
        entry["access"] = access.stored
        _write(config.resolved_config_path(config_path), raw)
    return access


def _server_entry(raw: dict[str, Any], server_id: str) -> dict[str, Any]:
    """The child's object in the private config, added when missing."""
    servers = raw.setdefault("servers", {})
    if not isinstance(servers, dict) or not isinstance(servers.setdefault(server_id, {}), dict):
        raise config.ConfigError("servers must be an object")
    return servers[server_id]


def prepare_child_config(server_id: str, config_path: str | Path | None = None) -> Path:
    """The child's private config file, created from its template when it does not exist yet.

    Only the template is copied; nothing is read back, so the file's values never reach the caller.
    """
    if not config.uses_default_config(config_path):
        raise config.ConfigError("BATONWORKS_CONFIG is set; change that file instead")
    if server_id not in {switch.server_id for switch in config.server_switches(config_path)}:
        raise KeyError(server_id)
    template = config.HUB_ROOT / "config" / "mcps" / f"{server_id}.example.json"
    return _provisioned(template, config.child_config_file(server_id, config_path), "child MCP")


def prepare_private_file(name: str) -> Path:
    """`projects.json` or `agents.json` in the private folder, created from its template when it does not exist yet."""
    if name not in PRIVATE_FILES:
        raise KeyError(name)
    template = config.HUB_ROOT / "config" / f"{name}.example.json"
    return _provisioned(template, config.PRIVATE_ROOT / f"{name}.json", "private file")


def _provisioned(template: Path, target: Path, what: str) -> Path:
    if not target.is_file():
        entry = private_templates.TemplateTarget(template, target, target.name, "")
        if private_templates.copy_if_missing(entry) == "no_template":
            raise config.ConfigError(f"No template for this {what}")
    return target


def set_extension(name: str, enabled: bool, config_path: str | Path | None = None) -> None:
    """Add or remove an extension from the saved extensions list."""
    if name not in KNOWN_EXTENSIONS:
        raise config.ConfigError("Unknown extension")
    with _CHANGE_LOCK:
        raw = _editable_config(config_path)
        _change_extensions(raw, name, enabled)
        _write(config.resolved_config_path(config_path), raw)


def _change_extensions(raw: dict[str, Any], name: str, enabled: bool) -> None:
    existing = raw.get(EXTENSIONS_KEY, [])
    if not isinstance(existing, list):
        existing = []
    current = [item for item in existing if isinstance(item, str)]
    if enabled:
        if name not in current:
            current.append(name)
    else:
        current = [item for item in current if item != name]
    if current:
        raw[EXTENSIONS_KEY] = current
    else:
        raw.pop(EXTENSIONS_KEY, None)


def _editable_config(config_path: str | Path | None) -> dict[str, Any]:
    if not config.uses_default_config(config_path):
        raise config.ConfigError("BATONWORKS_CONFIG is set; change that file instead")
    path = config.resolved_config_path(config_path)
    if not path.is_file():
        return copy.deepcopy(_EMPTY_CONFIG)
    try:
        raw = read_json(path)
    except (OSError, ValueError) as exc:
        raise config.ConfigError(f"Could not read Hub config: {type(exc).__name__}") from exc
    if not isinstance(raw, dict):
        raise config.ConfigError("Hub config must be an object")
    return raw


def _write(path: Path, raw: dict[str, Any]) -> None:
    """Replace the file in one step, so the Hub never reads half a file."""
    write_json_atomic(path, raw, indent=2, trailing_newline=True)
