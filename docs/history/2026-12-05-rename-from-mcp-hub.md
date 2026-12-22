# 2026-12-05: mcp-hub became batonworks

The repository was restructured into parts (Phase A of spec 011) and then renamed. The spec is `specs/011-batonworks-restructure/`.

Spec 018 removed the migration (`batonctl migrate` and its Setup step). To move an older installation, check out the tag `v0.19.0`, run its `Setup.cmd` once, then update to the current version.

## What was renamed

| Old | New |
|---|---|
| Repository `<owner>/mcp-hub` | `<owner>/batonworks` (GitHub redirects the old address) |
| Package `mcp_hub`, distribution `mcp-hub` | `batonworks` |
| Scripts `mcp-hub`, `mcp-hub-service`, `mcp-hub-bridge` | `batonworks`, `batonworks-service`, `batonworks-bridge` |
| `scripts/hubctl.ps1` | `scripts/batonctl.ps1` |
| Scheduled tasks `mcp-hub`, `mcp-hub-status` | `batonworks`, `batonworks-status` |
| `%LOCALAPPDATA%\mcp-hub\` | `%LOCALAPPDATA%\batonworks\` |
| `%APPDATA%\mcp-hub-status\`, `%LOCALAPPDATA%\mcp-hub-status\` | `…\batonworks-status\` |
| Environment variables `MCP_HUB_*` | `BATONWORKS_*` (no fallback to the old names) |
| MCP server name `mcp-hub` | `batonworks` (tool prefix `hub__` unchanged) |
| Release asset `mcp-hub-status-setup-*` | `batonworks-status-setup-*` |
| Audit log `logs/mcp-hub.jsonl`, service error log `logs/mcp-hub-service.err` | `logs/batonworks.jsonl`, `logs/batonworks-service.err` (old files are left in place) |

## What did not change

- The tool names (`hub__*`, `jira__*`, `logs__*`, `pr__*`, `source__*`, `sql__*`) and the HTTP routes.
- The Inno Setup `AppId`, so the new status app upgrades the old one in place.
- The child MCP repositories and their configuration.

## How an installation moves

Setup runs the step "Move from mcp-hub" (`ops/migrate.py`). It copies the data folders (the old ones are renamed `<name>.migrated`, never deleted), re-registers the scheduled tasks, and edits each detected AI client configuration after writing `<file>.mcp-hub.bak`. Anything it cannot edit safely is reported as `manual` with the exact change. The GitHub rename and the folder rename are done by the user.
