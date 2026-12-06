"""Inspect or edit config/private/mcps/<id>.json without printing secret values.

  uv run python scripts/private_config.py init [--server <id>]
  uv run python scripts/private_config.py keys <id>
  uv run python scripts/private_config.py set <id> <dotted.key> <json-value>
  uv run python scripts/private_config.py project-status
  uv run python scripts/private_config.py agent-status
  uv run python scripts/private_config.py client-status
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from batonworks.core import private_templates
from batonworks.core.config import HUB_ROOT, PRIVATE_ROOT, SECRET_PLACEHOLDER, is_sensitive_key

SHOWN = {"transport", "command", "cwd", "inheritEnv", "timeoutSeconds"}


def _walk(value: Any, prefix: str = ""):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _walk(child, f"{prefix}{key}.")
    else:
        yield prefix[:-1], value


def _print_agent_status() -> None:
    from batonworks.llm.config import RETIRED_NAMES, read_agent_report

    report = read_agent_report(path=PRIVATE_ROOT / "agents.json", private_root=PRIVATE_ROOT)
    for name, config in report.configs.items():
        model = config.model or "<unset>"
        who = f"runner={config.runner or '<unset>'}" if name == "writer" else f"provider={config.provider or '<unset>'}"
        print(f"{name}: {who}, model={model}, state={'configured' if config.configured else 'not configured'}")
    for old in report.ignored_names:
        print(f"old name ignored: {old} (now {RETIRED_NAMES[old]}); rename it in agents.json")
    if report.conflict:
        print(f"conflict: {report.conflict}")


def _print_project_status() -> None:
    from batonworks.core.projects import load_projects

    projects = load_projects(path=PRIVATE_ROOT / "projects.json", private_root=PRIVATE_ROOT)
    if not projects:
        print("No projects registered.")
        return
    for alias, project in projects.items():
        default = project.default_env or "<ask per job>"
        logs = ",".join(project.logs) or "<none>"
        sql = ",".join(project.sql) or "<none>"
        print(f"{alias}: default_env={default}, allowed_envs={','.join(project.allowed_envs)}, logs_envs={logs}, sql_envs={sql}")


def _print_client_status() -> None:
    from batonworks.core.client_profiles import load_client_profiles

    catalog = load_client_profiles(private_root=PRIVATE_ROOT)
    for key, profile in [("default", catalog.default), *sorted(catalog.profiles.items())]:
        print(
            f"{key}: mode={profile.default_mode} ({','.join(profile.modes)}), "
            f"orchestrate={','.join(profile.orchestrate_models)} [default={profile.default_orchestrate_model}], "
            f"execute={','.join(profile.execute_models)} [default={profile.default_execute_model}], "
            f"source={profile.source}"
        )


def _provision(server: str | None) -> tuple[list[private_templates.TemplateTarget], bool]:
    """Create each missing private file from its template, one line per file. Returns the entries and whether all worked."""
    entries = private_templates.manifest(HUB_ROOT, private_root=PRIVATE_ROOT, server=server)
    ok = True
    for entry in entries:
        try:
            outcome = private_templates.copy_if_missing(entry)
        except OSError as exc:
            print(f"failed  {entry.label} ({type(exc).__name__})")
            ok = False
            continue
        print(f"no template for {entry.target.stem}" if outcome == "no_template" else f"{outcome:<7} {entry.label}")
    return entries, ok


def _init(argv: list[str]) -> None:
    if len(argv) not in (0, 2) or (argv and argv[0] != "--server"):
        raise SystemExit(__doc__)
    server = argv[1] if argv else None
    try:
        entries, ok = _provision(server)
    except OSError as exc:
        raise SystemExit(f"Could not read the template list ({type(exc).__name__})") from exc
    if server is not None and not entries:
        raise SystemExit(f"Unknown server '{server}'")
    present = [entry for entry in entries if entry.target.is_file()]
    if present:
        print("Files to fill:")
    for number, entry in enumerate(present, 1):
        print(f"  {number}. {entry.label} ({entry.fill_hint})")
    if not ok:
        raise SystemExit(1)


def _server_file(server: str) -> Path:
    """The child's private file, created from its template when missing."""
    path = (PRIVATE_ROOT / "mcps" / f"{server}.json").resolve()
    if path.parent != (PRIVATE_ROOT / "mcps").resolve():
        raise SystemExit(f"No private config for server '{server}'")
    if not path.is_file():
        try:
            for entry in private_templates.manifest(HUB_ROOT, private_root=PRIVATE_ROOT, server=server):
                private_templates.copy_if_missing(entry)
        except OSError as exc:
            raise SystemExit(f"Could not create the private config ({type(exc).__name__})") from exc
    if not path.is_file():
        raise SystemExit(f"No private config for server '{server}'")
    return path


def main(argv: list[str]) -> None:
    if argv == ["agent-status"]:
        _print_agent_status()
        return
    if argv == ["project-status"]:
        _print_project_status()
        return
    if argv == ["client-status"]:
        _print_client_status()
        return
    if argv[:1] == ["init"]:
        _init(argv[1:])
        return
    if len(argv) < 2 or argv[0] not in {"keys", "set"} or (argv[0] == "set" and len(argv) != 4):
        raise SystemExit(__doc__)
    path = _server_file(argv[1])
    data = json.loads(path.read_text(encoding="utf-8"))

    if argv[0] == "keys":
        for key, value in _walk(data):
            shown = json.dumps(value) if key in SHOWN else SECRET_PLACEHOLDER if value == SECRET_PLACEHOLDER else "<set>"
            print(f"{key} = {shown}")
        return

    key_path = argv[2].split(".")
    *parents, leaf = key_path
    value = json.loads(argv[3])
    if any(is_sensitive_key(key) for key in key_path) and value != SECRET_PLACEHOLDER:
        raise SystemExit(f"'{leaf}' looks sensitive; agents may only set it to {SECRET_PLACEHOLDER}")
    target = data
    for key in parents:
        target = target.setdefault(key, {})
    target[leaf] = value
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"set {argv[2]}")


if __name__ == "__main__":
    main(sys.argv[1:])
