"""A fake user profile that holds every artifact the old name (mcp-hub) left behind (spec 011 T033).

`build_old_profile(root)` writes under a temporary folder: AI client configs (HTTP and stdio-bridge entries), skills,
rules, and the data folders, plus a small copy of the repository files the migration reads (the rules and the
templates). Nothing here touches the real profile or the real checkout.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from batonworks.ops.migrate import Profile

REAL_ROOT = Path(__file__).resolve().parents[2]
OLD_ROOT = "work/mcp-hub"  # the checkout path an old client entry holds (a string only; it is not on disk)
SECRET = "tok-4d1f-secret"  # a value no report line may ever show
OLD_RULES = """# Rules for agents using mcp-hub

Old copy of the rules.

## Plan first

```text
# a comment inside a fence is not a heading
```
"""
FRONTMATTER = "---\ntrigger: always_on\n---\n"
# A child's private config as an old setup wrote it: the command goes through the old folder name, one env value ends with
# it, another is a Windows path through it; the account values hold a secret and a URL with the same word.
OLD_CHILD_CONFIG = {
    "transport": "stdio",
    "command": "../mcp-hub/.venv/Scripts/python.exe",
    "args": ["server.py", "--hub", "../mcp-hub/config"],
    "cwd": "../mcp-jira-sync",
    "env": {"CENTRAL_CONFIG_PATH": "..\\mcp-hub", "HUB_FILE": "work\\mcp-hub\\config\\hub.json"},
    "jira": {"base_url": "https://example.com/mcp-hub/", "api_token": SECRET},
}


def snapshot(root: Path) -> dict[str, str]:
    """Every file and folder under `root`: its relative path with its size and the SHA-256 of its content."""
    state: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        key = path.relative_to(root).as_posix()
        state[key] = "folder" if path.is_dir() else f"{path.stat().st_size} {hashlib.sha256(path.read_bytes()).hexdigest()}"
    return state


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _json(path: Path, value: object) -> Path:
    return _write(path, json.dumps(value, indent=2) + "\n")


def stdio_entry(client: str) -> dict:
    return {"command": "powershell", "args": ["-NoProfile", "-File", f"{OLD_ROOT}/scripts/start.ps1", "-Bridge",
                                              "-ClientName", client], "env": {"MCP_HUB_CLIENT_NAME": client}}


def http_entry() -> dict:
    return {"type": "http", "url": "http://127.0.0.1:8765/mcp",
            "headersHelper": f'powershell.exe -File "{OLD_ROOT}/scripts/http_headers.ps1"'}


def build_old_profile(root: Path) -> Profile:
    # The repository folder is already renamed: the migration rewrites a client path only then (a test renames it back).
    home, local, roaming, repo = root / "home", root / "local", root / "roaming", root / "batonworks"
    other = {"command": "node", "env": {"API_KEY": SECRET}}

    (repo / "docs").mkdir(parents=True)
    shutil.copy2(REAL_ROOT / "docs" / "client-rules.md", repo / "docs" / "client-rules.md")
    shutil.copytree(REAL_ROOT / "docs" / "clients" / "templates", repo / "docs" / "clients" / "templates")

    # Claude Code
    _json(home / ".claude.json", {
        "numStartups": 3,
        "mcpServers": {"other": other, "mcp-hub": http_entry()},
        "projects": {"work/app": {"mcpServers": {"mcp-hub": stdio_entry("Claude Code")}, "enabledMcpjsonServers": ["mcp-hub"]}},
    })
    _json(home / ".claude" / "settings.json", {"permissions": {"allow": [
        "mcp__mcp-hub__hub__plan", "mcp__mcp-hub", "Bash(git status)"]}})
    _write(home / ".claude" / "skills" / "mcp-hub" / "SKILL.md", "old skill\n")
    _write(home / ".claude" / "CLAUDE.md", f"Global notes\n@{OLD_ROOT}/docs/client-rules.md\nMore notes\n")

    # Codex
    _write(home / ".codex" / "config.toml", f"""model = "gpt-5"

[mcp_servers.mcp-hub]
command = "powershell"
args = ['-NoProfile', '-File', '{OLD_ROOT}/scripts/start.ps1', '-Bridge', '-ClientName', 'Codex']
startup_timeout_sec = 120

[mcp_servers.mcp-hub.env]
MCP_HUB_CLIENT_NAME = "Codex"

[mcp_servers.other]
command = "node"

[projects.'work\\mcp-hub']
trust_level = "trusted"
""")
    _write(home / ".codex" / "AGENTS.md", f"# My rules\n\nBe brief.\n\n# mcp-hub\n\n{OLD_RULES}\n# Other section\n\nKeep this.\n")

    # Cursor, VS Code, Gemini CLI
    _json(home / ".cursor" / "mcp.json", {"mcpServers": {"mcp-hub": stdio_entry("Cursor")}})
    _json(roaming / "Code" / "User" / "mcp.json", {"servers": {"mcp-hub": {"type": "stdio", **stdio_entry("VS Code")}}, "inputs": []})
    _write(home / ".copilot" / "copilot-instructions.md", f"Be kind.\n\n{OLD_RULES}")
    _json(home / ".gemini" / "settings.json", {"mcpServers": {"mcp-hub": stdio_entry("Gemini CLI")}})
    _write(home / ".gemini" / "commands" / "mcp-hub.toml", 'description = "old command"\n')

    # Antigravity and the shared skills folder
    for config in (home / ".gemini" / "config" / "mcp_config.json", home / ".gemini" / "antigravity" / "mcp_config.json"):
        _json(config, {"mcpServers": {"mcp-hub": stdio_entry("Antigravity")}})
    _write(home / ".gemini" / "config" / "rules" / "mcp-hub.md", FRONTMATTER + "\n" + OLD_RULES)
    _write(home / ".gemini" / "config" / "skills" / "mcp-hub" / "SKILL.md", "old skill\n")
    _write(home / ".agents" / "skills" / "mcp-hub" / "SKILL.md", "old skill\n")

    # Private configs of two children: one with old paths, one that needs nothing
    _json(repo / "config" / "private" / "mcps" / "mcp-jira-sync.json", OLD_CHILD_CONFIG)
    _json(repo / "config" / "private" / "mcps" / "mcp-server-logs.json",
          {"transport": "stdio", "command": "node", "args": ["start.mjs"], "cwd": "../mcp-server-logs"})

    # Data folders
    _json(local / "mcp-hub" / "connection.json", {"url": "http://127.0.0.1:8765", "token": SECRET})
    _json(local / "mcp-hub-status" / "update.json", {"state": "idle"})
    _json(roaming / "mcp-hub-status" / "desktop.json", {"language": "en"})
    _write(roaming / "mcp-hub-status" / "logs" / "app.log", "line\n")
    return Profile(home, local, roaming, repo)
