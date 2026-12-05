from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..core.jsonio import read_json
from ..core.config import PRIVATE_ROOT, SECRET_PLACEHOLDER


# The ten agents of spec 011, in the order of the spec. Each has one file in skills/ and one entry in agents.json.
AGENT_NAMES = ("planner", "ticket", "source", "data", "runtime", "pr", "analyst", "test", "writer", "code-reviewer")
# Names the file may still use for one release, and the agent each now means.
LEGACY_NAMES = {"coordinator": "analyst", "logs": "runtime", "sql": "data", "jira": "ticket"}
# The roles the investigation job runner still uses, until `investigate` runs on the flow engine (spec 011 Phase D).
AGENT_ROLES = ("coordinator", "logs", "source", "jira", "pr", "sql")
RUNNERS = ("claude-code", "codex")
PROVIDERS = frozenset({"openai", "gemini", "anthropic", "opencode"})
DEFAULT_OPENCODE_BASE_URL = "https://opencode.ai/zen/v1"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class AgentConfigError(ValueError):
    """Raised for an invalid private agent configuration."""


@dataclass(frozen=True)
class AgentConfig:
    name: str
    provider: str | None
    model: str | None
    api_key: str | None = field(default=None, repr=False)
    base_url: str | None = None
    runner: str | None = None  # the writer only: the coding CLI that edits the worktree

    @property
    def configured(self) -> bool:
        if self.name == "writer":
            return bool(self.runner)
        return bool(self.provider and self.model and self.api_key)


@dataclass(frozen=True)
class AgentReport:
    """What `agents.json` says: the ten agents, the old names it still uses, and a Writer/Code reviewer conflict."""
    configs: dict[str, AgentConfig]
    legacy_names: tuple[str, ...]
    conflict: str | None


def load_agent_configs(
    *,
    path: str | Path | None = None,
    private_root: str | Path = PRIVATE_ROOT,
) -> dict[str, AgentConfig]:
    """The ten agents' configuration, plus each old role name pointing at the agent it became.

    A Writer and Code reviewer that share a model are refused (FR-014); `read_agent_report` returns that case as data.
    """
    report = read_agent_report(path=path, private_root=private_root)
    if report.conflict:
        raise AgentConfigError(report.conflict)
    return {**report.configs, **{old: report.configs[new] for old, new in LEGACY_NAMES.items()}}


def read_agent_report(
    *,
    path: str | Path | None = None,
    private_root: str | Path = PRIVATE_ROOT,
) -> AgentReport:
    agents = _read_agents(path, private_root)
    if agents is None:
        return AgentReport({name: AgentConfig(name, None, None) for name in AGENT_NAMES}, (), None)
    unknown = set(agents) - set(AGENT_NAMES) - set(LEGACY_NAMES)
    if unknown:
        raise AgentConfigError("Agent config contains an unsupported role")
    legacy = tuple(old for old in LEGACY_NAMES if old in agents)
    for old in legacy:
        if LEGACY_NAMES[old] in agents:
            raise AgentConfigError(f"'{old}' is the old name of '{LEGACY_NAMES[old]}': keep only '{LEGACY_NAMES[old]}'")
    renamed = {LEGACY_NAMES.get(key, key): item for key, item in agents.items()}
    configs = {name: _parse_agent(name, renamed.get(name, {})) for name in AGENT_NAMES}
    return AgentReport(configs, legacy, _model_conflict(configs))


def _read_agents(path: str | Path | None, private_root: str | Path) -> dict[str, Any] | None:
    root = Path(private_root).resolve()
    config_path = Path(path) if path is not None else root / "agents.json"
    if not config_path.is_absolute():
        config_path = root / config_path
    config_path = config_path.resolve()
    if not config_path.is_relative_to(root):
        raise AgentConfigError("Agent config must be inside config/private/")
    if not config_path.exists():
        return None
    try:
        raw = read_json(config_path)
    except (OSError, json.JSONDecodeError) as exc:
        raise AgentConfigError(f"Could not read agent config ({type(exc).__name__})") from exc
    if not isinstance(raw, dict) or type(raw.get("version")) is not int or raw["version"] != 1:
        raise AgentConfigError("Unsupported agent config version")
    agents = raw.get("agents")
    if not isinstance(agents, dict):
        raise AgentConfigError("agents must be an object")
    return agents


def _parse_agent(name: str, item: Any) -> AgentConfig:
    if not isinstance(item, dict):
        raise AgentConfigError(f"Configuration for agent '{name}' must be an object")
    if name == "writer":
        return _parse_writer(item)
    if "runner" in item:
        raise AgentConfigError(f"Agent '{name}' cannot have a runner: only the writer runs a coding CLI")
    provider = _optional_string(item.get("provider"), "provider")
    if provider is not None and provider not in PROVIDERS:
        raise AgentConfigError(f"Agent '{name}' has an unsupported provider")
    return AgentConfig(
        name, provider, _optional_string(item.get("model"), "model"), _optional_string(item.get("api_key"), "api_key"),
        _validated_base_url(item.get("base_url"), provider),
    )


def _parse_writer(item: dict[str, Any]) -> AgentConfig:
    extra = [key for key in item if key not in ("runner", "model") and _optional_string(item[key], key) is not None]
    if extra:
        raise AgentConfigError("Agent 'writer' takes 'runner' and 'model' only")
    runner = _optional_string(item.get("runner"), "runner")
    if runner is not None and runner not in RUNNERS:
        raise AgentConfigError(f"Agent 'writer' has an unsupported runner (use {' or '.join(RUNNERS)})")
    return AgentConfig("writer", None, _optional_string(item.get("model"), "model"), runner=runner)


def _model_conflict(configs: dict[str, AgentConfig]) -> str | None:
    """A message that names both settings, never a value, when the Writer and the Code reviewer share a model."""
    writer, reviewer = configs["writer"].model, configs["code-reviewer"].model
    if writer and writer == reviewer:
        return ("agents.writer.model and agents.code-reviewer.model must differ: the Code reviewer needs a "
                "different model from the Writer")
    return None


def _validated_base_url(value: object, provider: str | None) -> str | None:
    raw = _optional_string(value, "base_url")
    if raw is None:
        return DEFAULT_OPENCODE_BASE_URL if provider == "opencode" else None
    if provider != "opencode":
        raise AgentConfigError("Agent base_url is only supported for the 'opencode' provider")
    parsed = urlparse(raw)
    if parsed.username or parsed.password:
        raise AgentConfigError("Agent base_url must not contain credentials")
    if parsed.scheme == "https" and parsed.netloc:
        return raw.rstrip("/")
    if parsed.scheme == "http" and (parsed.hostname or "").lower() in _LOOPBACK_HOSTS:
        return raw.rstrip("/")
    raise AgentConfigError("Agent base_url must be an https URL or loopback http URL")


def _optional_string(value: object, label: str) -> str | None:
    if value is None or value == "" or value == SECRET_PLACEHOLDER:
        return None
    if not isinstance(value, str):
        raise AgentConfigError(f"Agent {label} must be a string")
    return value.strip() or None
