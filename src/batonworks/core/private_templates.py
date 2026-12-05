"""Which private configuration files exist, and a create-only copy that provisions them from their templates.

Leaf module: it imports nothing from batonworks, so the `private_config.py init` script and the Hub's "Open" action
share one copy. A target that already exists is never opened for reading, merged, or truncated: the copy asks the
operating system to create the file and treats "already exists" as done.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

SOURCE_CHILD = "mcp-read-source"
Outcome = Literal["created", "exists", "no_template"]

# What the user fills in, per file. Descriptions only: nothing here reads or writes a value.
_CHILD_HINTS = {
    "mcp-jira-sync": "Jira address, email, API token",
    "mcp-pr-companion": "Bitbucket workspace, repository, email, API token",
    "mcp-server-logs": "log provider address and credentials",
    "mcp-read-source": "source reader options",
    "mcp-sqlserver": "SQL Server address, login, allowed databases (a read-only login is recommended)",
}
_DEFAULT_CHILD_HINT = "this child's settings"
_PROJECTS_HINT = "project aliases and log targets"
_AGENTS_HINT = "provider, model and API key per agent role (only for investigation jobs)"
_SOURCE_PROJECTS_HINT = "your project folders, one alias per project"


@dataclass(frozen=True)
class TemplateTarget:
    template: Path
    target: Path
    label: str  # repo-relative path of the target, with forward slashes
    fill_hint: str


def manifest(hub_root: Path, *, private_root: Path | None = None, server: str | None = None) -> list[TemplateTarget]:
    """Every private file in fill order: child files, then `projects.json` and `agents.json`, then the source child's.

    With `server`, only that child's file. Raises OSError when `config/hub.example.json` cannot be read.
    """
    private = private_root if private_root is not None else hub_root / "config" / "private"
    children = [child for child in _example_servers(hub_root) if server is None or child == server]
    entries = [_child_entry(hub_root, private, child) for child in children]
    if server is not None:
        return entries
    for name, hint in (("projects", _PROJECTS_HINT), ("agents", _AGENTS_HINT)):
        entries.append(_hub_entry(hub_root, private, name, hint))
    entries.extend(_source_entries(hub_root))
    return entries


def copy_if_missing(entry: TemplateTarget) -> Outcome:
    """Create the target from its template unless it exists. Raises OSError when the template cannot be copied."""
    if not entry.template.is_file():
        return "no_template"
    content = entry.template.read_bytes()
    entry.target.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(entry.target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return "exists"
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
    except BaseException:
        entry.target.unlink(missing_ok=True)
        raise
    return "created"


def _example_servers(hub_root: Path) -> list[str]:
    try:
        raw = json.loads((hub_root / "config" / "hub.example.json").read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise OSError("config/hub.example.json is not valid JSON") from exc
    servers = raw.get("servers") if isinstance(raw, dict) else None
    return [name for name in servers if isinstance(name, str)] if isinstance(servers, dict) else []


def _child_entry(hub_root: Path, private: Path, child: str) -> TemplateTarget:
    target = private / "mcps" / f"{child}.json"
    return TemplateTarget(
        hub_root / "config" / "mcps" / f"{child}.example.json", target,
        _label(hub_root, target), _CHILD_HINTS.get(child, _DEFAULT_CHILD_HINT),
    )


def _hub_entry(hub_root: Path, private: Path, name: str, hint: str) -> TemplateTarget:
    target = private / f"{name}.json"
    return TemplateTarget(hub_root / "config" / f"{name}.example.json", target, _label(hub_root, target), hint)


def _source_entries(hub_root: Path) -> list[TemplateTarget]:
    """The source child's own `projects.json`, only when that child is installed next to the Hub."""
    child = hub_root.parent / SOURCE_CHILD
    if not child.is_dir():
        return []
    target = child / "config" / "private" / "projects.json"
    template = child / "config" / "projects.example.json"
    return [TemplateTarget(template, target, _label(hub_root, target), _SOURCE_PROJECTS_HINT)]


def _label(hub_root: Path, target: Path) -> str:
    try:
        return target.relative_to(hub_root).as_posix()
    except ValueError:
        try:
            return Path(os.path.relpath(target, hub_root)).as_posix()
        except ValueError:  # another drive on Windows: no relative path exists
            return target.as_posix()
