"""Project aliases from `config/private/projects.json`: allowed environments, and where each one's logs live.

The `logs` block gives, per environment, the OpenObserve organization, stream, and request-ID field that the
playbooks need, so an agent never has to discover them. The `repo`, `base_branch`, `test_command` and `lint_command`
keys let the `ticket-to-pr` pipeline change that project's code in a worktree and check it; they come only from this
private file and are never sent to a client or an agent. The user fills the file in; agents never open it.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from pathlib import Path

from .jsonio import read_json
from .config import PRIVATE_ROOT


ALIAS_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ENVIRONMENTS = frozenset({"dev", "stg", "prod"})


class ProjectConfigError(ValueError):
    """Raised when a private project registration is invalid."""


@dataclass(frozen=True)
class LogTarget:
    organization: str
    stream: str
    rcid_field: str = "rcid"


@dataclass(frozen=True)
class SqlTarget:
    default_database: str | None = None
    databases: tuple[str, ...] = ()


@dataclass(frozen=True)
class WriteTarget:
    """Where `ticket-to-pr` works: the local git repository, its base branch, and the commands that check a change."""
    repo: str
    base_branch: str = "main"
    test_command: str | None = None
    lint_command: str | None = None


@dataclass(frozen=True)
class ProjectConfig:
    alias: str
    allowed_envs: tuple[str, ...]
    default_env: str | None = None
    logs: dict[str, LogTarget] = field(default_factory=dict)
    sql: dict[str, SqlTarget] = field(default_factory=dict)
    write: WriteTarget | None = None


def validate_project_env(project: ProjectConfig, env: str) -> str:
    if not isinstance(env, str) or env not in project.allowed_envs:
        raise ValueError(f"Environment must be one of: {', '.join(project.allowed_envs)}")
    return env


def load_projects(
    *,
    path: str | Path | None = None,
    private_root: str | Path = PRIVATE_ROOT,
) -> dict[str, ProjectConfig]:
    root = Path(private_root).resolve()
    config_path = Path(path) if path is not None else root / "projects.json"
    if not config_path.is_absolute():
        config_path = root / config_path
    config_path = config_path.resolve()
    if not config_path.is_relative_to(root):
        raise ProjectConfigError("Project config must be inside config/private/")
    if not config_path.exists():
        return {}
    try:
        raw = read_json(config_path)
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectConfigError(f"Could not read project config ({type(exc).__name__})") from None
    if not isinstance(raw, dict) or type(raw.get("version")) is not int or raw["version"] != 1:
        raise ProjectConfigError("Unsupported project config version")
    entries = raw.get("projects")
    if not isinstance(entries, dict):
        raise ProjectConfigError("projects must be an object")

    result: dict[str, ProjectConfig] = {}
    for alias, value in entries.items():
        if not isinstance(alias, str) or not ALIAS_RE.fullmatch(alias):
            raise ProjectConfigError("Project aliases may contain only letters, digits, '_' and '-'")
        if not isinstance(value, dict):
            raise ProjectConfigError(f"Project '{alias}' must be an object")
        envs = value.get("allowed_envs", ["dev", "stg", "prod"])
        if not isinstance(envs, list) or not envs or any(not isinstance(env, str) or env not in ENVIRONMENTS for env in envs):
            raise ProjectConfigError(f"Project '{alias}' has invalid allowed_envs")
        if len(set(envs)) != len(envs):
            raise ProjectConfigError(f"Project '{alias}' has duplicate allowed_envs")
        default_env = value.get("default_env")
        if default_env == "":
            default_env = None
        if default_env is not None and (not isinstance(default_env, str) or default_env not in envs):
            raise ProjectConfigError(f"Project '{alias}' default_env must be one of its allowed_envs")
        result[alias] = ProjectConfig(
            alias, tuple(envs), default_env, _log_targets(alias, value.get("logs", {}), envs),
            _sql_targets(alias, value.get("sql", {}), envs), _write_target(alias, value),
        )
    return result


_BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")


def _write_target(alias: str, value: dict[str, Any]) -> WriteTarget | None:
    """The optional write keys of a project: `repo` is required as soon as one of them is given."""
    keys = ("repo", "base_branch", "test_command", "lint_command")
    given = {key: value[key] for key in keys if key in value}
    if not given:
        return None
    if "repo" not in given:
        raise ProjectConfigError(f"Project '{alias}' sets {', '.join(given)} but no repo")
    for key, item in given.items():
        if not isinstance(item, str) or not item.strip() or len(item) > 500:
            raise ProjectConfigError(f"Project '{alias}' {key} must be a non-empty string of at most 500 characters")
    branch = given.get("base_branch", "main").strip()
    if not _BRANCH_RE.fullmatch(branch) or ".." in branch or branch.endswith(("/", ".lock")):
        raise ProjectConfigError(f"Project '{alias}' base_branch is not a plain branch name")
    return WriteTarget(
        given["repo"].strip(), branch, (given.get("test_command") or "").strip() or None, (given.get("lint_command") or "").strip() or None,
    )


def _log_targets(alias: str, raw: Any, envs: list[str]) -> dict[str, LogTarget]:
    """Validate a project's `logs` block: {env: {organization, stream, rcid_field?}} for its allowed envs."""
    if not isinstance(raw, dict):
        raise ProjectConfigError(f"Project '{alias}' logs must be an object")
    targets = {}
    for env, target in raw.items():
        if env not in envs or not isinstance(target, dict):
            raise ProjectConfigError(f"Project '{alias}' logs keys must be allowed environments with an object each")
        values = {key: target.get(key) for key in ("organization", "stream", "rcid_field")}
        if values["rcid_field"] is None:
            values["rcid_field"] = "rcid"
        if any(not isinstance(value, str) or not value.strip() for value in values.values()):
            raise ProjectConfigError(f"Project '{alias}' logs.{env} needs non-empty organization and stream")
        targets[env] = LogTarget(**values)
    return targets


def _sql_targets(alias: str, raw: Any, envs: list[str]) -> dict[str, SqlTarget]:
    """Validate optional `sql` database hints: {env: {default_database?, databases?}} for allowed envs."""
    if not isinstance(raw, dict):
        raise ProjectConfigError(f"Project '{alias}' sql must be an object")
    targets: dict[str, SqlTarget] = {}
    for env, target in raw.items():
        if env not in envs or not isinstance(target, dict):
            raise ProjectConfigError(f"Project '{alias}' sql keys must be allowed environments with an object each")
        default_db = target.get("default_database")
        if default_db is not None and (not isinstance(default_db, str) or not default_db.strip()):
            raise ProjectConfigError(f"Project '{alias}' sql.{env}.default_database must be a non-empty string")
        dbs = target.get("databases", [])
        if not isinstance(dbs, list) or any(not isinstance(item, str) or not item.strip() for item in dbs):
            raise ProjectConfigError(f"Project '{alias}' sql.{env}.databases must be a list of non-empty names")
        targets[env] = SqlTarget(default_db.strip() if default_db else None, tuple(item.strip() for item in dbs))
    return targets
