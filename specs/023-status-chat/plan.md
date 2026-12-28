# Implementation Plan: Chat page in batonworks Status

**Spec**: [spec.md](spec.md) · **Branch**: `feat/023-status-chat`

## Design

```
Chat page (Qt) -- stdin / JSON lines --> claude | codex | agy -- MCP bridge, client "batonworks Chat" --> Hub
      `-- admin HTTP: plan mode, write approvals ----------------------------------------------------------^
```

- `hub/planning/write_approvals.py`, `hub/admin/chat_api.py` (new): the waiting writes and their admin routes. The gate runs after the plan check, so the user is never asked about a call the plan refuses. A tool of a provider (`flow__start`) waits too.
- `desktop/chat_agents.py` (new, no Qt): finds the CLIs, their profiles, models, efforts and limits.
- `desktop/chat_runner.py` (new, no Qt): the command of each CLI and one event type for their three streams.
- `desktop/chat_store.py` (new, no Qt): one DPAPI-encrypted file per conversation.
- `desktop/chat_page.py`, `desktop/chat_controller.py` (new): the page and its mixin, over the existing results queue.
- `desktop/win32.py`: DPAPI and the hotkey.

## Findings (measured 2026-12-28)

| | Claude Code 2.1.358 | Codex 0.180 | Antigravity `agy` 1.6.4 |
|---|---|---|---|
| Own tools off | `--tools ""`: no other tool left | `--sandbox read-only`, `shell_tool` and other features off, `--web-search disabled`: a file write and a command were both refused | deny rules in `--settings`: a file write and a command were both refused |
| Only the Hub's bridge | `--strict-mcp-config --mcp-config` | `--ignore-user-config` plus `-c mcp_servers.batonworks...` | server `batonworks-chat` in the working folder's `.agents/mcp_config.json`, and a deny rule for the user's own `batonworks` entry |
| Limits | `rate_limit_event` in the stream: five-hour and seven-day use | `codex app-server`, `account/rateLimits/read` | `agy usage --json` |
| Continue | `--resume` | `exec resume` | `--conversation` |

- Codex needs `code_mode_host` on, or no MCP tool runs. Its `turn.completed` token counts are totals of the thread, not of the turn.
- Codex is not on PATH; the CLI ships in the VS Code extension folder, as does a newer Claude Code than the one on PATH.

## Plan check (AGENTS.md)

`desktop` imports no other part, so it has its own process and DPAPI helpers. UI text only in the locale files. The approval wait is a setting. Docs change with the code. No new dependency.
