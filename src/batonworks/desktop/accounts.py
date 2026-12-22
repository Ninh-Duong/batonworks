"""AI agent accounts: find each agent's profile folders and switch the one VS Code and new terminals use.

A profile is a folder in the user's home named after the agent's own folder (`.claude`, `.claude-acc2`) that
holds the agent's sign-in file. The app only checks that the file exists; it never opens it. A switch writes
two targets the user chooses: the agent's variable entry in the VS Code user `settings.json` (edited in place,
so comments and every other byte stay), and the agent's variable in the Windows user environment.
"""
from __future__ import annotations

import codecs
import json
import os
import shutil
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import win32

DEFAULT, OTHER = "default", "other"
TARGETS = ("vscode", "terminal")
BACKUP_SUFFIX = ".batonworks.bak"
ENVIRONMENT_KEY = "Environment"
_SEPARATORS = "-_."
_PUNCTUATION = "{}[]:,"
_INDENT = "    "


@dataclass(frozen=True)
class Agent:
    id: str
    title: str  # a product name, shown as is in every language
    folder: str
    marker: str  # the sign-in file whose presence makes a folder a profile
    env_var: str
    vscode_key: str | None  # the VS Code setting that carries the variable, or None when the extension has none


@dataclass(frozen=True)
class Profile:
    name: str
    path: Path


@dataclass(frozen=True)
class AgentState:
    agent: Agent
    profiles: tuple[Profile, ...]
    vscode: str | None  # a profile name, OTHER, or None when the target does not apply or cannot be read
    terminal: str | None  # None when the user environment cannot be read (off Windows)
    vscode_error: bool = False


@dataclass(frozen=True)
class SwitchResult:
    agent_id: str
    profile: str
    states: tuple[AgentState, ...]
    failed: tuple[str, ...]  # the chosen targets that could not be written


CLAUDE = Agent("claude", "Claude Code", ".claude", ".credentials.json", "CLAUDE_CONFIG_DIR",
               "claudeCode.environmentVariables")
# The Codex extension has no setting for environment variables: VS Code passes on the user environment at its start.
CODEX = Agent("codex", "Codex", ".codex", "auth.json", "CODEX_HOME", None)
AGENTS = (CLAUDE, CODEX)


def supports(agent: Agent, target: str) -> bool:
    return target == "terminal" or agent.vscode_key is not None


# Profiles


def profile_name(agent: Agent, folder_name: str) -> str | None:
    """`default` for the agent's own folder, the suffix for `<folder>-<suffix>` (or `_`, `.`), else None."""
    if folder_name == agent.folder:
        return DEFAULT
    rest = folder_name[len(agent.folder):] if folder_name.startswith(agent.folder) else ""
    return rest[1:] if len(rest) > 1 and rest[0] in _SEPARATORS else None


def discover(agent: Agent, home: Path) -> tuple[Profile, ...]:
    """The agent's profiles in `home`, `default` first; only the sign-in file's existence is checked."""
    try:
        entries = list(home.iterdir())
    except OSError:
        return ()
    found = [Profile(name, entry) for entry in entries
             if (name := profile_name(agent, entry.name)) is not None and (entry / agent.marker).is_file()]
    return tuple(sorted(found, key=lambda profile: (profile.name != DEFAULT, profile.name.casefold())))


def _same_path(left: str, right: str) -> bool:
    return os.path.normcase(os.path.normpath(left)) == os.path.normcase(os.path.normpath(right))


def name_for(profiles: tuple[Profile, ...], value: str | None) -> str:
    """The profile a variable value points at: unset is the agent's default, an unknown folder is OTHER."""
    if not value:
        return DEFAULT
    return next((profile.name for profile in profiles if _same_path(str(profile.path), value)), OTHER)


# JSON with comments, as VS Code writes it: tokens with their spans, so one value can be replaced in place.

Token = tuple[str, int, int]  # kind (a punctuation character, `s` string, `v` other literal), start, end


def _literal_end(text: str, start: int) -> int:
    index = start
    while index < len(text) and not text[index].isspace() and text[index] not in _PUNCTUATION + '"/':
        index += 1
    if index == start:
        raise ValueError("unexpected character")
    return index


def _skip_comment(text: str, start: int) -> int:
    if text.startswith("//", start):
        end = text.find("\n", start)
        return len(text) if end < 0 else end
    end = text.find("*/", start + 2)
    if end < 0:
        raise ValueError("unterminated comment")
    return end + 2


def _scan(text: str) -> list[Token]:
    tokens: list[Token] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
        elif text.startswith(("//", "/*"), index):
            index = _skip_comment(text, index)
        elif char in _PUNCTUATION:
            tokens.append((char, index, index + 1))
            index += 1
        else:
            end = json.decoder.scanstring(text, index + 1)[1] if char == '"' else _literal_end(text, index)
            tokens.append(("s" if char == '"' else "v", index, end))
            index = end
    return tokens


def _strict(text: str, tokens: list[Token]) -> str:
    """Plain JSON: the tokens without comments and without a comma before a closing bracket."""
    kept = [text[start:end] for index, (kind, start, end) in enumerate(tokens)
            if not (kind == "," and index + 1 < len(tokens) and tokens[index + 1][0] in "}]")]
    return " ".join(kept)


def parse_settings(text: str) -> dict[str, Any]:
    """The settings object; empty text is an empty object, anything but an object raises ValueError."""
    tokens = _scan(text)
    if not tokens:
        return {}
    data = json.loads(_strict(text, tokens))
    if not isinstance(data, dict):
        raise ValueError("settings are not an object")
    return data


def _skip_value(tokens: list[Token], index: int) -> int:
    """The index just after the value that starts at `index`."""
    if tokens[index][0] in ("}", "]", ":", ","):
        raise ValueError("expected a value")
    if tokens[index][0] not in ("{", "["):
        return index + 1
    depth = 0
    for position in range(index, len(tokens)):
        kind = tokens[position][0]
        depth += (kind in ("{", "[")) - (kind in ("}", "]"))
        if depth == 0:
            return position + 1
    raise ValueError("unclosed bracket")


def _decode(text: str, token: Token) -> str:
    return json.loads(text[token[1]:token[2]])


def _members(text: str, tokens: list[Token], index: int) -> tuple[list[tuple[str, int, int]], int]:
    """(key, value start, value end) of the object opening at `index`, and the index of its closing brace."""
    members, position = [], index + 1
    while tokens[position][0] != "}":
        if tokens[position][0] != "s" or tokens[position + 1][0] != ":":
            raise ValueError("unexpected object member")
        end = _skip_value(tokens, position + 2)
        members.append((_decode(text, tokens[position]), position + 2, end))
        position = end + (tokens[end][0] == ",")
        if tokens[end][0] not in (",", "}"):
            raise ValueError("missing comma")
    return members, position


def _items(tokens: list[Token], index: int) -> tuple[list[tuple[int, int]], int]:
    """(start, end) of each item of the array opening at `index`, and the index of its closing bracket."""
    items, position = [], index + 1
    while tokens[position][0] != "]":
        end = _skip_value(tokens, position)
        items.append((position, end))
        position = end + (tokens[end][0] == ",")
        if tokens[end][0] not in (",", "]"):
            raise ValueError("missing comma")
    return items, position


def _string_at(tokens: list[Token], span: tuple[int, int] | None) -> Token:
    if span is None or span[1] - span[0] != 1 or tokens[span[0]][0] != "s":
        raise ValueError("expected a string")
    return tokens[span[0]]


def _entry_value(text: str, tokens: list[Token], start: int, name: str) -> Token | None:
    """The `value` token of the `{"name": ..., "value": ...}` entry at `start` when it names the variable."""
    if tokens[start][0] != "{":
        raise ValueError("an entry is not an object")
    members, _close = _members(text, tokens, start)
    fields = {key: (value_start, value_end) for key, value_start, value_end in members}
    if _decode(text, _string_at(tokens, fields.get("name"))) != name:
        return None
    return _string_at(tokens, fields.get("value"))


def _insert(tokens: list[Token], close: int, piece: str, lead: str) -> tuple[int, int, str]:
    """Insert `piece` as the last member of the container closing at `close`, after a comma when one is needed."""
    previous = tokens[close - 1]
    if previous[0] in ("{", "["):
        trail = "\n" if lead.startswith("\n") else " "
        return previous[2], previous[2], lead + piece + trail
    comma = "" if previous[0] == "," else ","
    return previous[2], previous[2], comma + lead + piece


def _entry(name: str, value: str) -> str:
    return f'{{ "name": {json.dumps(name)}, "value": {json.dumps(value)} }}'


def _edit(text: str, key: str, name: str, value: str) -> tuple[int, int, str]:
    """The one change that sets the variable `name` to `value` in the setting `key`: (start, end, new text)."""
    tokens = _scan(text)
    if not tokens:
        return 0, len(text), f"{{\n{_INDENT}{json.dumps(key)}: [{_entry(name, value)}]\n}}\n"
    if tokens[0][0] != "{" or _skip_value(tokens, 0) != len(tokens):
        raise ValueError("settings are not one object")
    members, close = _members(text, tokens, 0)
    found = [member for member in members if member[0] == key]
    if not found:
        return _insert(tokens, close, f"{json.dumps(key)}: [{_entry(name, value)}]", "\n" + _INDENT)
    start = found[-1][1]
    if tokens[start][0] != "[":
        raise ValueError("the setting is not a list")
    items, close = _items(tokens, start)
    for item_start, _item_end in items:
        token = _entry_value(text, tokens, item_start, name)
        if token is not None:
            return token[1], token[2], json.dumps(value)
    return _insert(tokens, close, _entry(name, value), " ")


# The VS Code target


def vscode_settings_path(environ: Mapping[str, str] = os.environ) -> Path:
    """The VS Code (stable) user settings file."""
    base = Path(environ.get("APPDATA") or Path.home() / ".config")
    return base / "Code" / "User" / "settings.json"


def read_vscode(agent: Agent, path: Path) -> str | None:
    """The variable's value in the setting; None when the file, the setting, or the entry is missing."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    entries = parse_settings(text).get(agent.vscode_key, [])
    if not isinstance(entries, list):
        raise ValueError("the setting is not a list")
    for entry in entries:
        if isinstance(entry, dict) and entry.get("name") == agent.env_var:
            value = entry.get("value")
            return value if isinstance(value, str) else None
    return None


def _replace_file(path: Path, data: bytes) -> None:
    temp = path.with_name(path.name + ".tmp")
    try:
        temp.write_bytes(data)
        os.replace(temp, path)
    except OSError:
        temp.unlink(missing_ok=True)
        raise


def write_vscode(agent: Agent, path: Path, folder: Path) -> None:
    """Point the agent's variable at `folder`; keeps a backup of the old file. A shape it does not know raises ValueError."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raw = b""
    bom = codecs.BOM_UTF8 if raw.startswith(codecs.BOM_UTF8) else b""
    text = raw[len(bom):].decode("utf-8")
    start, end, piece = _edit(text, agent.vscode_key, agent.env_var, str(folder))
    new = text[:start] + piece + text[end:]
    parse_settings(new)  # never write a file VS Code could not read
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw:
        shutil.copyfile(path, path.with_name(path.name + BACKUP_SUFFIX))
    _replace_file(path, bom + new.encode("utf-8"))


# The terminal target: the Windows user environment


def read_terminal(agent: Agent, registry: Any) -> str | None:
    with registry.OpenKey(registry.HKEY_CURRENT_USER, ENVIRONMENT_KEY) as key:
        try:
            return str(registry.QueryValueEx(key, agent.env_var)[0])
        except FileNotFoundError:
            return None


def write_terminal(agent: Agent, value: str | None, registry: Any, broadcast: Callable[[], bool]) -> None:
    """Set the variable, or remove it when `value` is None, then tell running programs."""
    with registry.CreateKey(registry.HKEY_CURRENT_USER, ENVIRONMENT_KEY) as key:
        if value is None:
            try:
                registry.DeleteValue(key, agent.env_var)
            except FileNotFoundError:
                pass
        else:
            registry.SetValueEx(key, agent.env_var, 0, registry.REG_SZ, value)
    broadcast()


def _winreg() -> Any:
    try:
        import winreg  # Windows only
    except ImportError:
        return False
    return winreg


class AccountStore:
    """Reads and switches every agent's profile. `registry=False` means no user environment (off Windows)."""

    def __init__(self, *, home: Path | None = None, settings_path: Path | None = None, registry: Any = None,
                 broadcast: Callable[[], bool] | None = None, agents: tuple[Agent, ...] = AGENTS) -> None:
        self.home = home or Path.home()
        self.settings_path = settings_path or vscode_settings_path()
        self.registry = _winreg() if registry is None else registry
        self.broadcast = broadcast or win32.broadcast_environment_change
        self.agents = agents

    def read_states(self) -> tuple[AgentState, ...]:
        """Only agents with at least one profile."""
        states = (self._state(agent) for agent in self.agents)
        return tuple(state for state in states if state.profiles)

    def _state(self, agent: Agent) -> AgentState:
        profiles = discover(agent, self.home)
        vscode, error = None, False
        if agent.vscode_key is not None:
            try:
                vscode = name_for(profiles, read_vscode(agent, self.settings_path))
            except (OSError, ValueError):
                error = True
        return AgentState(agent, profiles, vscode, self._terminal(agent, profiles), error)

    def _terminal(self, agent: Agent, profiles: tuple[Profile, ...]) -> str | None:
        if not self.registry:
            return None
        try:
            return name_for(profiles, read_terminal(agent, self.registry))
        except OSError:
            return None

    def switch(self, agent_id: str, name: str, targets: Collection[str]) -> SwitchResult:
        """Write each chosen target the agent supports; one failing target does not stop the other."""
        agent = next((agent for agent in self.agents if agent.id == agent_id), None)
        if agent is None:
            raise ValueError(f"Unknown agent: {agent_id}")
        profile = next((profile for profile in discover(agent, self.home) if profile.name == name), None)
        if profile is None:
            raise ValueError(f"Unknown profile: {name}")
        chosen = [target for target in TARGETS if target in targets and supports(agent, target)]
        failed = tuple(target for target in chosen if not self._write(agent, profile, target))
        return SwitchResult(agent.id, profile.name, self.read_states(), failed)

    def _write(self, agent: Agent, profile: Profile, target: str) -> bool:
        try:
            if target == "vscode":
                write_vscode(agent, self.settings_path, profile.path)
            elif self.registry:
                value = None if profile.name == DEFAULT else str(profile.path)
                write_terminal(agent, value, self.registry, self.broadcast)
            else:
                return False
        except (OSError, ValueError):
            return False
        return True
