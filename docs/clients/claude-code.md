# Claude Code (CLI, VS Code and JetBrains extensions)

Do the general procedure in [../connecting-a-client.md](../connecting-a-client.md), and use this file for steps 6–8. `<P>` = the batonworks repo's absolute path, with forward slashes. Facts were checked against the official docs on 2026-10-28.

## 1. MCP entry
- **Shared Windows service (HTTP):** after `scripts/batonctl.ps1 install`, add a user-scope HTTP entry in `~/.claude.json` (or use `claude mcp add-json`). Claude Code's `headersHelper` runs locally and reads the private service token at connection time:
  ```json
  {
    "type": "http",
    "url": "http://127.0.0.1:8765/mcp",
    "headersHelper": "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"<P>/scripts/http_headers.ps1\""
  }
  ```
  If the installed Claude Code version does not support `headersHelper`, use the stdio bridge.
- **Shared stdio bridge:** use the existing command with `-Bridge -ClientName "Claude Code"` appended: `powershell -NoProfile -ExecutionPolicy Bypass -File "<P>/scripts/start.ps1" -Bridge -ClientName "Claude Code"`.
- **Legacy per-client stdio:** the existing command below stays available for development or isolated use.
- **Command (user scope, all projects):**
  ```bash
  claude mcp add --transport stdio --scope user batonworks -- powershell -NoProfile -ExecutionPolicy Bypass -File "<P>/scripts/start.ps1"
  ```
  macOS/Linux: `… batonworks -- bash "<P>/scripts/start.sh"`.
- Everything after `--` is passed to the server unchanged. Keep the name before `--`; a name placed right after `--env` would be read as `KEY=value`.
- **Storage:** user and local scope live in `~/.claude.json`. Project scope is `.mcp.json` in the user's workspace; it needs a one-time approval there.
- **Startup timeout:** set the env var `MCP_TIMEOUT` (ms), or add `"timeout": 120000` to the entry.

## 2. Always-on rule
- Claude Code loads MCP server instructions at session start, cut to 4,096 characters. The Hub puts its essentials first, but install the full rule as well.
- **File:** add one import line to `~/.claude/CLAUDE.md`. Escape spaces with `\`, because quoted paths are not imported:
  ```text
  @<P>/docs/client-rules.md
  ```
  For example, a repo under `…/My Repos/batonworks` becomes `@…/My\ Repos/batonworks/docs/client-rules.md`. Imports in user-level files load without an approval prompt. The import always reads the current file, so it never goes stale.

## 3. The `/batonworks` command
- **Install:** copy `<P>/docs/clients/templates/batonworks/SKILL.md` to `~/.claude/skills/batonworks/SKILL.md`. That gives `/batonworks <server-id> <task>`, with the input substituted into `$ARGUMENTS`.
- Claude Code also shows the Hub's MCP prompts natively as `/batonworks:<server-id> (MCP)`, e.g. `/batonworks:mcp-server-logs`. Prompt arguments are split on spaces, though, so a multi-word task gets cut. Prefer the skill.

## 4. Reload and verify
1. Check with `claude mcp list` and `claude mcp get batonworks`. In a session, use `/mcp` → Reconnect, or `/mcp reconnect all`.
2. Start a new session if `/batonworks` is not in the `/` menu yet.
3. `/batonworks mcp-server-logs list the services in dev` uses only `logs__*` tools, with `env: "dev"`.

## 5. Daily use
- Call `hub__status` to see the automatically detected sibling MCPs and readiness before choosing a child.
- `/batonworks <server-id> <task>` (skill).
- `/batonworks:<server-id> <one-word-task>` (native MCP prompt).
- `batonworks:<server-id> <task>` (plain text).
- Built-in execution profile: `claude-code` (`Task` with `opus`/`sonnet`/`haiku`). Customize models in `config/private/client_profiles.json` and verify with `uv run python scripts/private_config.py client-status`.

## 6. Logs and quirks
- `claude --debug=mcp` writes server stderr to `~/.claude/debug/<session-id>.txt`.
- Characters outside `A-Za-z0-9_-` in server names become `_` in prompt commands.

Sources: [MCP](https://code.claude.com/docs/en/mcp), [Memory / CLAUDE.md](https://code.claude.com/docs/en/memory), [Skills](https://code.claude.com/docs/en/skills), [Debug your config](https://code.claude.com/docs/en/debug-your-config).
