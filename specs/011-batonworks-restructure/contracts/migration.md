# Contract: rename and machine migration

`ops/migrate.py` implements the migration, `batonctl migrate` (`Move-FromMcpHub`) wraps it, and Setup runs that as step 1 of 7, "Move from mcp-hub". It is safe to repeat, and every file edit is preceded by a backup.

## Name map

| Old | New |
|---|---|
| GitHub `<owner>/mcp-hub` | `<owner>/batonworks` (manual rename in GitHub settings) |
| Folder `../mcp-hub` | `../batonworks` (the user moves it after the service stops) |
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

## Order (Setup step "Move from mcp-hub")

1. Detect an old installation by looking for the old task, the old data folders and old client entries. If none is found, report `already-done` and stop.
2. Stop the old service task and the status app, using the same close logic Setup already has.
3. Copy each old data folder to its new name, verify the file count and sizes, then rename the old folder to `<name>.migrated`. Never delete it.
4. Re-register the scheduled tasks under the new names, then remove the old tasks.
5. For each detected AI client, edit its config, skill and rules as described in [../research.md](../research.md) R9. Write a backup next to each file as `<file>.mcp-hub.bak`.
6. If `git remote get-url origin` still points to `/mcp-hub(.git)`, print the GitHub rename step and the `git remote set-url` command. Never run them without the user.
7. Setup's install step starts the service and the status app (`batonctl migrate` alone prints nothing about it).
8. Print the migration table: item, status, detail.

## Report line format

```text
  changed       client:Claude Code:config   server renamed to batonworks (backup: <file>.mcp-hub.bak)
  manual        client:Codex:config         could not parse; change [mcp_servers.mcp-hub] to [mcp_servers.batonworks] and the path on the next line
  already-done  data-folder:local/batonworks
```

The detail text never contains a configuration value, a token or a full user path. It uses `~` for the profile folder.

## Items

| Item | What is edited |
|---|---|
| `data-folder:local/batonworks`, `data-folder:local/batonworks-status`, `data-folder:roaming/batonworks-status` | The three data folders, copied (a file already in the new folder is kept), checked by size, and the old one renamed `<name>.migrated` (`.1`, `.2` when that name is taken) |
| `client:<name>:config` | The `mcp-hub` server entry in `mcpServers` or `servers` (Claude Code user and project scope, Cursor, VS Code user and profile `mcp.json`, Gemini CLI, Antigravity) or the Codex `[mcp_servers.mcp-hub]` tables, with the folder name in its paths and `MCP_HUB_*` names |
| `client:Claude Code:settings` | Permission and enabled-server lists: `mcp__mcp-hub__*` and `mcp-hub` entries |
| `client:<name>:skill`, `client:<name>:command` | The skill or Gemini command, written from the new template; the old file is kept as `<file>.mcp-hub.bak` |
| `client:<name>:rule` | The `CLAUDE.md` import line, the copy of the rules in Codex `AGENTS.md` or Copilot instructions (up to the next top-level heading), or the Antigravity rule file |

A file that holds both names, does not parse, or has an unknown shape is `manual`. A backup is never overwritten.

Added to the installer (`packaging/desktop/installer.iss`), not to `migrate.py`: removal of `mcp-hub-status.exe`, the old shortcuts, `HKCU\Software\mcp-hub-status` and the old sign-in entry.
