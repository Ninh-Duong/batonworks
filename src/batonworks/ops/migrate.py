"""Move an installation from the old name (mcp-hub) to batonworks (spec 011, specs/011-batonworks-restructure/contracts/migration.md).

Setup runs it as the step "Move from mcp-hub": `python -m batonworks.ops.migrate`. It is safe to repeat. Every file it
edits is first copied to `<file>.mcp-hub.bak` (an existing backup is never overwritten), every data folder is copied,
checked and renamed `<name>.migrated` (never deleted), and a file it cannot edit safely is reported as `manual` with the
exact change. A client file, or a child's private config (`config/private/mcps/<id>.json`, whose `command` often goes
through `../mcp-hub/`), with a path through the old folder name is edited only once the repository folder itself is
named `batonworks`; before that it is `manual` ("rename the folder first, then run Setup again"). A report line holds a
fixed text only: never a configuration value, a token, or a full user path.

It reads and writes the user's own files, so it imports nothing but the standard library.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

OLD = "mcp-hub"
NEW = "batonworks"
BACKUP_SUFFIX = f".{OLD}.bak"
CHANGED, DONE, MANUAL = "changed", "already-done", "manual"
SERVER_KEYS = ("mcpServers", "servers")  # Claude Code, Cursor, Gemini, Antigravity | VS Code
LIST_KEYS = ("allow", "deny", "ask", "enabledMcpjsonServers", "disabledMcpjsonServers", "enabledMcpServers",
             "disabledMcpServers")
CHILD_PATH_KEYS = ("command", "cwd", "args", "pythonPath", "env")  # the keys of a child's private config that hold paths
_PATH_SEGMENT = re.compile(rf"(?<=[/\\]){OLD}(?=[/\\])")
# The folder name as a whole path part of a parsed string, also at its end (`../mcp-hub`).
_PATH_VALUE = re.compile(rf"(?<=[/\\]){OLD}(?=[/\\]|$)")
_PATH_VALUE_NEW = re.compile(rf"(?<=[/\\]){NEW}(?=[/\\]|$)")
_RULES_TITLE = "# Rules for agents using {}"


@dataclass(frozen=True)
class MigrationItem:
    item: str
    status: str
    detail: str = ""

    def line(self) -> str:
        return f"  {self.status:<13} {self.item:<30} {self.detail}".rstrip()


@dataclass(frozen=True)
class Profile:
    """Where the user's files are; tests give a temporary one."""
    home: Path
    local_appdata: Path | None
    appdata: Path | None
    repo_root: Path

    @classmethod
    def current(cls, repo_root: Path) -> Profile:
        def folder(name: str) -> Path | None:
            return Path(os.environ[name]) if os.environ.get(name) else None

        return cls(Path.home(), folder("LOCALAPPDATA"), folder("APPDATA"), repo_root)

    @property
    def folder_renamed(self) -> bool:
        """The repository folder already has its new name (Windows ignores case), so a path rewritten to it exists."""
        return self.repo_root.name.lower() == NEW


@dataclass(frozen=True)
class Client:
    name: str
    json_configs: tuple[Path, ...] = ()
    toml_configs: tuple[Path, ...] = ()
    settings: tuple[Path, ...] = ()  # JSON files that hold permissions or enabled-server lists
    skill_folders: tuple[Path, ...] = ()
    import_files: tuple[Path, ...] = ()  # files with an `@<path>/docs/client-rules.md` line
    rules_files: tuple[Path, ...] = ()  # files that hold a copy of the rules
    rule_file_folders: tuple[Path, ...] = ()  # folders of one-file-per-rule (Antigravity)
    command_folders: tuple[Path, ...] = ()  # Gemini CLI custom commands


def clients(profile: Profile) -> list[Client]:
    home, gemini, claude, codex = profile.home, profile.home / ".gemini", profile.home / ".claude", profile.home / ".codex"
    code_users = [profile.appdata / name / "User" for name in ("Code", "Code - Insiders")] if profile.appdata else []
    vscode_configs = [folder / "mcp.json" for folder in code_users]
    for folder in code_users:
        vscode_configs += sorted(folder.glob("profiles/*/mcp.json"))
    return [
        Client("Claude Code", json_configs=(home / ".claude.json",),
               settings=(claude / "settings.json", claude / "settings.local.json",
                         profile.repo_root / ".claude" / "settings.local.json"),
               skill_folders=(claude / "skills",), import_files=(claude / "CLAUDE.md",)),
        Client("Codex", toml_configs=(codex / "config.toml",), rules_files=(codex / "AGENTS.md", codex / "AGENTS.override.md")),
        Client("Cursor", json_configs=(home / ".cursor" / "mcp.json",)),
        Client("VS Code", json_configs=tuple(vscode_configs), rules_files=(home / ".copilot" / "copilot-instructions.md",)),
        Client("Gemini CLI", json_configs=(gemini / "settings.json",), command_folders=(gemini / "commands",)),
        Client("Antigravity", json_configs=(gemini / "config" / "mcp_config.json", gemini / "antigravity" / "mcp_config.json"),
               skill_folders=(gemini / "config" / "skills", gemini / "antigravity-cli" / "skills"),
               rule_file_folders=(gemini / "config" / "rules",)),
        Client("Agent skills", skill_folders=(home / ".agents" / "skills",)),
    ]


def shown(path: Path, profile: Profile) -> str:
    """The path for a report: relative to the profile folder (`~/...`), else only its name."""
    try:
        return "~/" + path.relative_to(profile.home).as_posix()
    except ValueError:
        return path.name


# --- files ------------------------------------------------------------------------------------------------------


def _write_atomic(path: Path, data: bytes) -> None:
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _backup(path: Path) -> None:
    target = path.with_name(path.name + BACKUP_SUFFIX)
    if not target.exists():
        shutil.copy2(path, target)


def _edit_text(path: Path, change: Callable[[str], str | None]) -> bool:
    """Apply `change` to the file's text. When it returns new text, back the file up first, then write it atomically."""
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    new = change(raw.decode("utf-8-sig"))
    if new is None:
        return False
    _backup(path)
    _write_atomic(path, (b"\xef\xbb\xbf" if bom else b"") + new.encode("utf-8"))
    return True


def _retire(path: Path) -> None:
    """Keep the old file next to its replacement as `<name>.mcp-hub.bak`, never over an earlier backup."""
    os.replace(path, _free_name(path.with_name(path.name + BACKUP_SUFFIX)))


def _rename_path_segment(text: str) -> str:
    return _PATH_SEGMENT.sub(NEW, text).replace("MCP_HUB_", "BATONWORKS_")


def _rewrite_entry(node: Any) -> Any:
    """One server entry: the old folder name in its paths and the old variable prefix in its names and values."""
    if isinstance(node, str):
        return _rename_path_segment(node)
    if isinstance(node, list):
        return [_rewrite_entry(value) for value in node]
    if isinstance(node, dict):
        return {_rename_path_segment(key): _rewrite_entry(value) for key, value in node.items()}
    return node


# --- JSON configs and settings ---------------------------------------------------------------------------------


@dataclass
class _Tally:
    renamed: int = 0
    conflicts: int = 0
    already: int = 0


def _rename_servers(node: Any, tally: _Tally) -> None:
    if isinstance(node, list):
        for value in node:
            _rename_servers(value, tally)
    elif isinstance(node, dict):
        for key in list(node):
            value = node[key]
            if key in SERVER_KEYS and isinstance(value, dict) and (OLD in value or NEW in value):
                if OLD not in value:
                    tally.already += 1
                elif NEW in value:
                    tally.conflicts += 1
                else:
                    node[key] = {(NEW if name == OLD else name): (_rewrite_entry(entry) if name == OLD else entry)
                                 for name, entry in value.items()}
                    tally.renamed += 1
            elif key in LIST_KEYS and isinstance(value, list):
                node[key] = [_rename_setting(entry, tally) for entry in value]
            else:
                _rename_servers(value, tally)


def _rename_setting(entry: Any, tally: _Tally) -> Any:
    """A server name, or a permission such as `mcp__mcp-hub__hub__plan`, in an allow, deny, or enabled list."""
    if isinstance(entry, str):
        if entry in (OLD, f"mcp__{OLD}") or entry.startswith(f"mcp__{OLD}__"):
            tally.renamed += 1
            return entry.replace(OLD, NEW, 1)
        if entry in (NEW, f"mcp__{NEW}") or entry.startswith(f"mcp__{NEW}__"):
            tally.already += 1
    return entry


def _json_layout(text: str) -> tuple[Any, str | None]:
    lines = text.splitlines()
    indent: Any = None
    if len(lines) > 1:
        lead = re.match(r"[ \t]*", lines[1]).group(0)
        indent = "\t" if lead.startswith("\t") else (len(lead) or None)
    return indent, ("\r\n" if "\r\n" in text else None)


def _dump_json(data: Any, text: str) -> str:
    """`data` as JSON in the layout of `text`: its indent, its line ends and its final newline."""
    indent, newline = _json_layout(text)
    out = json.dumps(data, indent=indent, ensure_ascii=False)
    if text.endswith(("\n", "\r\n")):
        out += "\n"
    return out.replace("\n", newline) if newline else out


def _edit_json(path: Path) -> _Tally:
    """Rename the old server, its paths and variables, and the old permission and enabled-list names in a JSON file."""
    tally = _Tally()

    def change(text: str) -> str | None:
        data = json.loads(text)
        _rename_servers(data, tally)
        return _dump_json(data, text) if tally.renamed and not tally.conflicts else None

    _edit_text(path, change)
    return tally


# --- a child's private config ----------------------------------------------------------------------------------


def _rename_child_paths(node: Any, tally: _Tally) -> Any:
    """The old folder name as a path part in every string under one path key (a `env` value, an `args` entry, ...)."""
    if isinstance(node, str):
        new = _PATH_VALUE.sub(NEW, node)
        tally.renamed += new != node
        tally.already += bool(_PATH_VALUE_NEW.search(node))
        return new
    if isinstance(node, list):
        return [_rename_child_paths(value, tally) for value in node]
    if isinstance(node, dict):
        return {key: _rename_child_paths(value, tally) for key, value in node.items()}
    return node


def _edit_child_config(path: Path, write: bool) -> _Tally:
    """Rename the old folder in the path keys of a child config. Account values (`jira`, `mssql`, ...) are never touched.
    With `write` false it only counts what it would rename."""
    tally = _Tally()

    def change(text: str) -> str | None:
        data = json.loads(text)
        if not isinstance(data, dict):
            return None
        for key in CHILD_PATH_KEYS:
            if key in data:
                data[key] = _rename_child_paths(data[key], tally)
        return _dump_json(data, text) if tally.renamed and write else None

    _edit_text(path, change)
    return tally


# --- Codex config.toml -----------------------------------------------------------------------------------------

_TOML_HEADER = re.compile(r"^\s*\[\[?")
_OLD_TABLE = re.compile(rf"""^(\s*\[\s*mcp_servers\s*\.\s*)(?:"{OLD}"|'{OLD}'|{OLD})(\s*(?:\.[^\]]*)?\]\s*(?:\#.*)?)$""")


def _rename_toml_tables(text: str) -> str:
    out: list[str] = []
    inside = False
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        eol = line[len(stripped):]
        table = _OLD_TABLE.match(stripped)
        if table:
            inside = True
            out.append(f"{table[1]}{NEW}{table[2]}{eol}")
        elif _TOML_HEADER.match(stripped):
            inside = False
            out.append(line)
        else:
            out.append(_rename_path_segment(stripped) + eol if inside else line)
    return "".join(out)


def _toml_servers(text: str) -> dict[str, Any]:
    servers = tomllib.loads(text).get("mcp_servers", {})
    return servers if isinstance(servers, dict) else {}


# --- skills, rules, commands -----------------------------------------------------------------------------------


def _rules_text(profile: Profile) -> str:
    return (profile.repo_root / "docs" / "client-rules.md").read_text(encoding="utf-8")


def _template(profile: Profile, *parts: str) -> str:
    return (profile.repo_root / "docs" / "clients" / "templates" / Path(*parts)).read_text(encoding="utf-8")


def _replace_rules_section(text: str, rules: str) -> str | None:
    """Swap the copy of the rules (and its `# mcp-hub` heading, when present) for the current rules text."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if line.strip() == _RULES_TITLE.format(OLD)), None)
    if start is None:
        return None
    head = start - 1
    while head >= 0 and not lines[head].strip():
        head -= 1
    heading = head >= 0 and lines[head].strip() == f"# {OLD}"
    end, fenced = len(lines), False
    for i in range(start + 1, len(lines)):
        if lines[i].lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif not fenced and lines[i].startswith("# "):
            end = i
            break
    eol = "\r\n" if "\r\n" in text else "\n"
    block = (f"# {NEW}{eol}{eol}" if heading else "") + rules.strip("\r\n").replace("\r\n", "\n").replace("\n", eol) + eol
    if end < len(lines):
        block += eol
    return "".join(lines[:head if heading else start]) + block + "".join(lines[end:])


def _replace_import_line(text: str) -> str | None:
    lines = text.splitlines(keepends=True)
    changed = False
    for i, line in enumerate(lines):
        if line.lstrip().startswith("@") and "client-rules.md" in line and _PATH_SEGMENT.search(line):
            lines[i] = _PATH_SEGMENT.sub(NEW, line)
            changed = True
    return "".join(lines) if changed else None


# --- the steps -------------------------------------------------------------------------------------------------


def _json_step(profile: Profile, client: Client, path: Path, kind: str) -> MigrationItem | None:
    label = f"client:{client.name}:{kind}"
    try:
        tally = _edit_json(path)
    except (OSError, ValueError, UnicodeDecodeError):
        return MigrationItem(label, MANUAL, f"could not edit {shown(path, profile)}; rename the \"{OLD}\" server to "
                                            f"\"{NEW}\" and replace /{OLD}/ with /{NEW}/ in its paths")
    if tally.conflicts:
        return MigrationItem(label, MANUAL, f"{shown(path, profile)} has both \"{OLD}\" and \"{NEW}\"; remove \"{OLD}\"")
    if tally.renamed:
        return MigrationItem(label, CHANGED, f"renamed to {NEW} in {shown(path, profile)} (backup: {path.name}{BACKUP_SUFFIX})")
    return MigrationItem(label, DONE) if tally.already else None


def _toml_step(profile: Profile, client: Client, path: Path) -> MigrationItem | None:
    label = f"client:{client.name}:config"
    manual = MigrationItem(label, MANUAL, f"could not edit {shown(path, profile)}; change [mcp_servers.{OLD}] to "
                                          f"[mcp_servers.{NEW}] and the path on the next line")
    try:
        servers = _toml_servers(path.read_text(encoding="utf-8-sig"))
        if OLD not in servers:
            return MigrationItem(label, DONE) if NEW in servers else None
        if NEW in servers:
            return MigrationItem(label, MANUAL, f"{shown(path, profile)} has both [mcp_servers.{OLD}] and "
                                                f"[mcp_servers.{NEW}]; remove the first")

        def change(text: str) -> str | None:
            new = _rename_toml_tables(text)
            after = _toml_servers(new)
            return new if NEW in after and OLD not in after else None

        if not _edit_text(path, change):
            return manual
    except (OSError, ValueError, UnicodeDecodeError):
        return manual
    return MigrationItem(label, CHANGED, f"renamed to {NEW} in {shown(path, profile)} (backup: {path.name}{BACKUP_SUFFIX})")


def _replace_file(label: str, old: Path, new: Path, content: Callable[[], str], where: str) -> MigrationItem | None:
    """A skill, a Gemini command, or an Antigravity rule file: write `new` (unless it exists) and keep `old` as a backup."""
    if not old.is_file():
        return MigrationItem(label, DONE) if new.is_file() else None
    try:
        new.parent.mkdir(parents=True, exist_ok=True)
        if not new.exists():
            _write_atomic(new, content().encode("utf-8"))
        _retire(old)  # a SKILL.md left next to it would load as a second skill
    except (OSError, UnicodeDecodeError):
        return MigrationItem(label, MANUAL, f"could not write the {NEW} file in {where}; add it as docs/connecting-a-client.md "
                                            f"describes and remove the {OLD} one")
    return MigrationItem(label, CHANGED, f"{new.name} written in {where}; the old file is kept as {old.name}{BACKUP_SUFFIX}")


def _rule_file_text(profile: Profile, old: Path) -> str:
    """The Antigravity rule file: the old file's frontmatter (it drops a file without one) and the current rules."""
    frontmatter = re.match(r"---\r?\n.*?\r?\n---[ \t]*\r?\n", old.read_text(encoding="utf-8-sig"), re.S)
    return (frontmatter.group(0) if frontmatter else "---\ntrigger: always_on\n---\n") + "\n" + _rules_text(profile)


def _text_step(profile: Profile, label: str, path: Path, change: Callable[[str], str | None], done: Callable[[str], bool],
               what: str) -> MigrationItem | None:
    try:
        if _edit_text(path, change):
            return MigrationItem(label, CHANGED, f"{what} in {shown(path, profile)} (backup: {path.name}{BACKUP_SUFFIX})")
        return MigrationItem(label, DONE) if done(path.read_text(encoding="utf-8-sig")) else None
    except (OSError, UnicodeDecodeError):
        return MigrationItem(label, MANUAL, f"could not edit {shown(path, profile)}; {what} by hand")


def _pending_item(profile: Profile, label: str, path: Path) -> MigrationItem:
    return MigrationItem(label, MANUAL, f"{shown(path, profile)} has paths through the {OLD} folder; rename the repository "
                                        f"folder to {NEW} first, then run Setup again")


def _folder_pending(profile: Profile, label: str, path: Path) -> MigrationItem | None:
    """Before the repository folder is renamed, a file with a path through the old folder name is not edited: the new path
    would point at a folder that does not exist yet, and a rerun would call the file done. It is `manual` until then."""
    if profile.folder_renamed:
        return None
    try:
        if not _PATH_SEGMENT.search(path.read_text(encoding="utf-8-sig")):
            return None
    except (OSError, UnicodeDecodeError):
        return None  # the step that edits the file reports one it cannot read
    return _pending_item(profile, label, path)


def _client_items(profile: Profile, client: Client) -> Iterator[MigrationItem | None]:
    for path in filter(Path.is_file, client.json_configs):
        yield _folder_pending(profile, f"client:{client.name}:config", path) or _json_step(profile, client, path, "config")
    for path in filter(Path.is_file, client.toml_configs):
        yield _folder_pending(profile, f"client:{client.name}:config", path) or _toml_step(profile, client, path)
    for path in filter(Path.is_file, client.settings):
        yield _json_step(profile, client, path, "settings")
    for folder in filter(Path.is_dir, client.skill_folders):
        yield _replace_file(f"client:{client.name}:skill", folder / OLD / "SKILL.md", folder / NEW / "SKILL.md",
                            lambda: _template(profile, NEW, "SKILL.md"), shown(folder, profile))
    for folder in filter(Path.is_dir, client.command_folders):
        yield _replace_file(f"client:{client.name}:command", folder / f"{OLD}.toml", folder / f"{NEW}.toml",
                            lambda: _template(profile, f"{NEW}.toml"), shown(folder, profile))
    for folder in filter(Path.is_dir, client.rule_file_folders):
        old = folder / f"{OLD}.md"
        yield _replace_file(f"client:{client.name}:rule", old, folder / f"{NEW}.md",
                            partial(_rule_file_text, profile, old), shown(folder, profile))
    for path in filter(Path.is_file, client.import_files):
        yield _folder_pending(profile, f"client:{client.name}:rule", path) or _text_step(
            profile, f"client:{client.name}:rule", path, _replace_import_line,
            lambda text: f"/{NEW}/" in text and "client-rules.md" in text, "replace the import line")
    for path in filter(Path.is_file, client.rules_files):
        yield _text_step(profile, f"client:{client.name}:rule", path,
                         lambda text: _replace_rules_section(text, _rules_text(profile)),
                         lambda text: _RULES_TITLE.format(NEW) in text, "replace the copy of the rules")


def _child_step(profile: Profile, label: str, path: Path) -> MigrationItem | None:
    try:
        tally = _edit_child_config(path, write=profile.folder_renamed)
    except (OSError, ValueError, UnicodeDecodeError):
        return MigrationItem(label, MANUAL, f"could not edit {shown(path, profile)}; replace /{OLD}/ with /{NEW}/ in its "
                                            f"command, cwd, args and env paths")
    if tally.renamed and not profile.folder_renamed:
        return _pending_item(profile, label, path)  # found in a path key, not written: the new folder does not exist yet
    if tally.renamed:
        return MigrationItem(label, CHANGED, f"paths renamed to {NEW} in {shown(path, profile)} (backup: {path.name}{BACKUP_SUFFIX})")
    return MigrationItem(label, DONE) if tally.already else None


def _child_config_items(profile: Profile) -> Iterator[MigrationItem | None]:
    """Each `config/private/mcps/<id>.json` of the repository: a backup (`.json.mcp-hub.bak`) is not matched."""
    for path in sorted((profile.repo_root / "config" / "private" / "mcps").glob("*.json")):
        yield _child_step(profile, f"child-config:{path.stem}", path)


# --- data folders ----------------------------------------------------------------------------------------------


def data_folders(profile: Profile) -> list[tuple[str, Path, Path]]:
    local, roaming = profile.local_appdata, profile.appdata
    folders: list[tuple[str, Path, Path]] = []
    if local:
        folders += [(f"data-folder:local/{NEW}", local / OLD, local / NEW),
                    (f"data-folder:local/{NEW}-status", local / f"{OLD}-status", local / f"{NEW}-status")]
    if roaming:
        folders.append((f"data-folder:roaming/{NEW}-status", roaming / f"{OLD}-status", roaming / f"{NEW}-status"))
    return folders


def _free_name(path: Path) -> Path:
    candidate, number = path, 1
    while candidate.exists():
        candidate, number = path.with_name(f"{path.name}.{number}"), number + 1
    return candidate


def _copy_checked(source: Path, target: Path) -> bool:
    """Copy through `<name>.part` and give it its final name only when its size matches, so a copy that stops halfway
    never leaves a partial file under the real name. A `.part` left by an earlier run is overwritten."""
    part = target.with_name(target.name + ".part")
    shutil.copy2(source, part)
    if part.stat().st_size != source.stat().st_size:
        return False
    os.replace(part, target)
    return True


def move_data_folder(label: str, old: Path, new: Path) -> MigrationItem | None:
    """Copy `old` to `new` (never over a file that is already there), check each copy, then rename `old`."""
    if not old.is_dir():
        return MigrationItem(label, DONE) if new.is_dir() else None
    copied = 0
    try:
        for source in sorted(old.rglob("*")):
            target = new / source.relative_to(old)
            if source.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            elif not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                if not _copy_checked(source, target):
                    return MigrationItem(label, MANUAL, "a copied file differs in size; the old folder was left in place")
                copied += 1
        os.replace(old, _free_name(old.with_name(old.name + ".migrated")))
    except OSError as error:
        return MigrationItem(label, MANUAL, f"{type(error).__name__} while copying; the old folder was left in place")
    return MigrationItem(label, CHANGED, f"copied {copied} files; the old folder is now {old.name}.migrated")


# --- entry point -----------------------------------------------------------------------------------------------


def migrate(profile: Profile) -> list[MigrationItem]:
    items = [move_data_folder(label, old, new) for label, old, new in data_folders(profile)]
    for client in clients(profile):
        items.extend(_client_items(profile, client))
    items.extend(_child_config_items(profile))
    return [item for item in items if item is not None]


def summary(items: list[MigrationItem]) -> str:
    counts = {status: sum(item.status == status for item in items) for status in (CHANGED, DONE, MANUAL)}
    return "migration: " + " ".join(f"{status}={count}" for status, count in counts.items())


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0]) if args else Path(__file__).resolve().parents[3]
    items = migrate(Profile.current(root))
    print(f"Move from {OLD}: " + ("nothing to move" if not items else f"{len(items)} items"))
    for item in items:
        print(item.line())
    print(summary(items))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
