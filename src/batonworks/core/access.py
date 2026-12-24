"""Access groups of child tools and the user's switches for them (spec 021). Leaf module.

A group is what a tool does (`read`, `sync`, `execute`, ...), as its manifest declares it or as derived from its `kind`
and `writes`. `Access` holds what the user switched for one child (`servers.<id>.access` in the Hub config);
`ToolAccess` says which switch one tool needs and which of its arguments name the environment.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from .tool_meta import picks_a_branch

READ, SCHEMA, DATA, SYNC, EXPORT, EXECUTE = GROUPS = ("read", "schema", "data", "sync", "export", "execute")
ENVS = ("dev", "stg", "prod")
_READ_PARTS = (SCHEMA, DATA)  # a child may split `read` into these; they follow `read` until they are set
_LABELS = {READ: "Read", SCHEMA: "Read schema", DATA: "Read data", SYNC: "Sync cache", EXPORT: "Export files",
           EXECUTE: "Execute"}


def derived_group(kind: str, writes: str | None) -> str:
    """The group of a tool that declares none: from its `kind` and `writes`."""
    if writes == "external":
        return EXECUTE
    if kind == "write" and writes == "local_files":
        return EXPORT
    return SYNC if kind in ("cache_sync", "write") else READ


def group_fits(group: str, kind: str, writes: str | None) -> bool:
    """Whether a declared group agrees with the tool's `kind` and `writes`: only `read` may be split."""
    derived = derived_group(kind, writes)
    return group == derived or (derived == READ and group in _READ_PARTS)


@dataclass(frozen=True)
class Access:
    """One child's switches: group -> on or off, or group -> {environment: on or off}. An absent value is the default:
    on, except `execute`."""
    stored: Mapping[str, bool | Mapping[str, bool]] = field(default_factory=dict)

    def on(self, group: str) -> frozenset[str]:
        """The environments where the group is on."""
        return frozenset(env for env in ENVS if self._value(group, env))

    def _value(self, group: str, env: str) -> bool:
        for name in (group, READ) if group in _READ_PARTS else (group,):
            value = self.stored.get(name)
            value = value.get(env) if isinstance(value, Mapping) else value
            if value is not None:
                return value
        return group != EXECUTE

    def with_value(self, group: str, env: str | None, enabled: bool) -> Access:
        """The switches after one click; without `env` the click is for the whole group."""
        if env is None:
            return Access({**self.stored, group: enabled})
        current = self.stored.get(group, {})
        envs = current if isinstance(current, Mapping) else dict.fromkeys(ENVS, current)
        return Access({**self.stored, group: {**envs, env: enabled}})


def parse_access(value: Any) -> Access:
    """The `access` object of a server entry; ValueError names the first thing that is wrong, so nothing is on by mistake."""
    if not isinstance(value, dict):
        raise ValueError("access must be an object")
    for group, switch in value.items():
        if group not in GROUPS:
            raise ValueError(f"access has an unknown group; use {', '.join(GROUPS)}")
        switches = switch if isinstance(switch, dict) else {ENVS[0]: switch}
        if not all(env in ENVS and isinstance(enabled, bool) for env, enabled in switches.items()):
            raise ValueError(f"access.{group} must be true, false, or true/false per {', '.join(ENVS)}")
    return Access(value)


class Refusal(NamedTuple):
    group: str
    message: str


@dataclass(frozen=True)
class ToolAccess:
    """The switch one tool needs. `env_arguments` name a data environment, never a git branch."""
    group: str
    kind: str
    env_arguments: tuple[str, ...] = ()

    def refusal(self, server_id: str, access: Access, arguments: Mapping[str, Any]) -> Refusal | None:
        """Why the user's switches refuse this call, or None."""
        on = access.on(self.group)
        if len(on) == len(ENVS):
            return None
        off = ", ".join(env.upper() for env in ENVS if env not in on)
        if on and not self.env_arguments:
            if self.kind in ("list", "check"):  # its results are not evidence, so it reads no environment's data
                return None
        elif on:
            named = [str(arguments.get(name) or "").strip().lower() for name in self.env_arguments]
            if all(env in on for env in named):
                return None
            if not all(env in ENVS for env in named):
                return Refusal(self.group, (
                    f"Policy: '{_LABELS[self.group]}' of {server_id} is turned off in {off}, so this call must name its "
                    f"environment: pass {', '.join(self.env_arguments)} as one of {', '.join(ENVS)}."))
            off = ", ".join(sorted({env.upper() for env in named if env not in on}))
        return Refusal(self.group, off_message(server_id, self.group, off))

    def is_off(self, access: Access, env: str | None) -> bool:
        """Whether no call of the tool can pass in the plan's environment (without one: in any environment)."""
        on = access.on(self.group)
        return not on or (env in ENVS and bool(self.env_arguments) and env not in on)


def off_message(server_id: str, group: str, where: str) -> str:
    """The refusal an agent reads. "No access" makes it `no_access`, so a workflow stops instead of retrying."""
    return (f"Policy: No access: the user turned off '{_LABELS[group]}' of {server_id} in {where}. Tell the user; they can "
            "turn it on in batonworks Status > Settings > MCPs. Do not retry, switch environment or read it another way.")


def tool_access(meaning: Mapping[str, Any] | None, read_only: bool, accepts_env: bool) -> ToolAccess:
    """The switch a routed tool needs. An outside server's tool has no meaning: only `readOnlyHint` makes it a read."""
    if not meaning:
        return ToolAccess(READ if read_only else EXECUTE, "read" if read_only else "write", ("env",) if accepts_env else ())
    kind = meaning["kind"]
    names = [argument for argument, entity in (meaning.get("entities") or {}).items() if entity == "env"]
    if accepts_env and "env" not in names and not picks_a_branch(meaning):
        names.append("env")
    return ToolAccess(meaning.get("access") or derived_group(kind, meaning.get("writes")), kind, tuple(names))
