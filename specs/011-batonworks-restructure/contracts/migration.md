# Contract: rename and machine migration

`ops/migrate.py` implements the migration, `batonctl migrate` (`Move-FromMcpHub`) wraps it, and Setup runs that as step 1 of 7, "Move from mcp-hub". It is safe to repeat, and every file edit is preceded by a backup.

## Name map

| Old | New |
|---|---|
| GitHub `<owner>/mcp-hub` | `<owner>/batonworks` (manual rename in GitHub settings) |
| Folder `../mcp-hub` | `../batonworks` (the user moves it after the old Hub has stopped and the new code is pulled) |
| Package `mcp_hub`, distribution `mcp-hub` | `batonworks` |
| Scripts `mcp-hub` (stdio server), `mcp-hub-service`, `mcp-hub-bridge` | `batonworks`, `batonworks-service`, `batonworks-bridge`. The new `baton` CLI is added in Phase C. |
| `scripts/hubctl.ps1` | `scripts/batonctl.ps1` |
| Scheduled tasks `mcp-hub`, `mcp-hub-status` | `batonworks`, `batonworks-status` |
| `%LOCALAPPDATA%\mcp-hub\` | `%LOCALAPPDATA%\batonworks\` |
| `%APPDATA%\mcp-hub-status\`, `%LOCALAPPDATA%\mcp-hub-status\` | `…\batonworks-status\` |
| `%LOCALAPPDATA%\Programs\mcp-hub Status` | `%LOCALAPPDATA%\Programs\batonworks Status` (in-place upgrade, same AppId) |
| Environment variables `MCP_HUB_*` | `BATONWORKS_*` |
| MCP server name `mcp-hub` | `batonworks` (tool prefix `hub__` unchanged) |
| Client skill `mcp-hub` | `batonworks` |
| Client rule heading or file `mcp-hub` | `batonworks` |
| Release asset `mcp-hub-status-setup-*` | `batonworks-status-setup-*` |

The installed old Status app (v0.11.0) looks only for assets named `mcp-hub-status-setup-*`, so it cannot find a `batonworks-status-setup-*` release and does not update itself across the rename. Only Setup upgrades it (research R11).

## Order on the user's machine

1. Close the AI clients (Setup edits their files, and an open client may write them back).
2. Stop the old Hub with `hubctl.ps1 stop` and close the old Status app. Do this before the pull: the pull removes `hubctl.ps1`.
3. `git pull`.
4. Rename the repository in GitHub, then run `git remote set-url origin https://github.com/<owner>/batonworks.git`.
5. Rename the folder `mcp-hub` to `batonworks`.
6. Run Setup. Its step 1 is the order below.
7. Restart the AI clients, then run `batonctl pins` to accept the child tool definitions that changed with the rename (default `security.toolPinMode` is `warn`, so they keep working until then).

## Order (Setup step "Move from mcp-hub")

There is no separate detection step. Each part below does nothing, and prints no item, when it finds nothing old; a machine that never had the old name ends with `nothing to move`.

1. `Move-FromMcpHub` stops the old Hub through the old connection file and the old task name, when the old Hub left a connection file (it asks it to shut down; it never ends the task), and closes the old Status app found through `HKCU:\Software\mcp-hub-status`.
2. When no working Python environment exists (a fresh clone, or a renamed folder whose `.venv` still points at the old path), it prepares one first, because the migration runs in it. It changes nothing else.
3. `python -m batonworks.ops.migrate` runs in this order:
   1. The three data folders: each file is copied to `<name>.part`, its size is checked, and only then it gets its name; the old folder is renamed `<name>.migrated`. Never delete it.
   2. The AI client files, as described in [../research.md](../research.md) R9. A backup is written next to each file as `<file>.mcp-hub.bak` before it is edited.
   3. The private config of each child (`config/private/mcps/<id>.json`): the old folder name in its path keys. A backup is written the same way.
   4. The table of items and the counts.
4. Each `manual` line is shown by Setup as a warning.
5. The sign-in task is registered under its new name (an autostart the user turned off stays off), then the old tasks `mcp-hub` and `mcp-hub-status` are removed.
6. If `git remote get-url origin` still points to `/mcp-hub(.git)`, it prints the GitHub rename step and the `git remote set-url` command. It never runs them.
7. Later Setup steps do the rest: step 3 installs the Status app over the old one (same AppId), and step 4 starts the Hub. `batonctl migrate` alone prints nothing about either.

## Report line format

```text
  changed       client:Claude Code:config   server renamed to batonworks (backup: <file>.mcp-hub.bak)
  manual        client:Codex:config         could not parse; change [mcp_servers.mcp-hub] to [mcp_servers.batonworks] and the path on the next line
  already-done  data-folder:local/batonworks
```

An item is `changed`, `already-done` or `manual`. There is no per-item `failed`: what cannot be moved safely is `manual`. When the migration program itself fails, `batonctl migrate` exits with an error and Setup shows step 1 as FAILED.

The detail text never contains a configuration value, a token or a full user path. It uses `~` for the profile folder.

## Items

| Item | What is edited |
|---|---|
| `data-folder:local/batonworks`, `data-folder:local/batonworks-status`, `data-folder:roaming/batonworks-status` | The three data folders, copied through `<name>.part` (a file already in the new folder is kept; a `.part` left by an interrupted run is replaced), checked by size, and the old one renamed `<name>.migrated` (`.1`, `.2` when that name is taken) |
| `client:<name>:config` | The `mcp-hub` server entry in `mcpServers` or `servers` (Claude Code user and project scope, Cursor, VS Code user and profile `mcp.json`, Gemini CLI, Antigravity) or the Codex `[mcp_servers.mcp-hub]` tables, with the folder name in its paths and `MCP_HUB_*` names |
| `client:Claude Code:settings` | Permission and enabled-server lists: `mcp__mcp-hub__*` and `mcp-hub` entries |
| `client:<name>:skill`, `client:<name>:command` | The skill or Gemini command, written from the new template; the old file is kept as `<file>.mcp-hub.bak` |
| `client:<name>:rule` | The `CLAUDE.md` import line, the copy of the rules in Codex `AGENTS.md` or Copilot instructions (up to the next top-level heading), or the Antigravity rule file |
| `child-config:<id>` | The old folder name as a whole path part in the strings under `command`, `cwd`, `args`, `pythonPath` and `env` of `config/private/mcps/<id>.json` (a `command` of `../mcp-hub/.venv/Scripts/python.exe` is the usual one; a path that ends with the folder name counts too). Account values (`jira`, `mssql`, ...), keys and the file's indent and key order are kept. Without it the Hub cannot start that child after the rename (`FileNotFoundError`, the child stays `reconnecting`) |

A file is `manual` when it holds both names, does not parse, has an unknown shape, or cannot be written (a skill, command or rule folder, or a missing template). A client config, import line or child config whose paths go through the old folder name is also `manual` while the repository folder is not yet named `batonworks` ("rename the repository folder to batonworks first, then run Setup again"): it is not edited, because the new path would not exist and a rerun would call the file done. A backup is never overwritten.

Never edited: a workspace `.mcp.json`, a workspace Cursor rule file, and `MCP_HUB_*` variables the user set elsewhere.

Added to the installer (`packaging/desktop/installer.iss`), not to `migrate.py`: removal of `mcp-hub-status.exe`, the old shortcuts, `HKCU\Software\mcp-hub-status` and the old sign-in entry.
