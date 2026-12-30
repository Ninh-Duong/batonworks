# Gemini CLI

Do the general procedure in [../connecting-a-client.md](../connecting-a-client.md), and use this file for steps 6–8. `<P>` = the batonworks repo's absolute path, with forward slashes. Facts were checked against the official docs on 2026-10-19. Since 2026-06-18, Gemini CLI has been replaced by the Antigravity CLI for unpaid-tier and Google One users; if that applies to the user, use [antigravity.md](antigravity.md).

## 1. MCP entry
- **File:** `~/.gemini/settings.json` (global) or `.gemini/settings.json` in the user's workspace. The top-level key is `mcpServers`, with no `type`; a `command` key means stdio:
  ```json
  { "mcpServers": { "batonworks": {
      "command": "powershell",
      "args": ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "<P>/scripts/start.ps1", "-Bridge", "-ClientName", "Gemini CLI"] } } }
  ```
  macOS/Linux: `"command": "bash", "args": ["<P>/scripts/start.sh"]`.
- `gemini mcp add -s user batonworks <command> [args...]` also works. Editing the file is safer when the args start with `-`.
- `timeout` there is a per-request timeout (default 600000 ms), not a startup timeout.

## 2. Always-on rule
- Gemini CLI appends MCP server instructions to its system instructions, but the Hub's instructions hold only the start of the rules (4,096 characters), so install the full rule as well.
- **File:** copy the content of `<P>/docs/client-rules.md` to `~/.gemini/BATONWORKS.md`, and name that file in `~/.gemini/settings.json`; keep the names the user already has there:
  ```json
  { "context": { "fileName": ["GEMINI.md", "BATONWORKS.md"] } }
  ```
- Do not add the rule to `~/.gemini/GEMINI.md`. Antigravity also reads that file, so the rules would be duplicated there.

## 3. The `/batonworks` command
- **Install:** copy `<P>/docs/clients/templates/batonworks.toml` to `~/.gemini/commands/batonworks.toml`. That gives `/batonworks <server-id> <task>`, with the input substituted into `{{args}}`.
- Gemini CLI also shows the Hub's MCP prompts natively as `/<server-id>`, e.g. `/mcp-server-logs --task="list services in dev"`.
- Skills (`~/.agents/skills`) are triggered by the model here, not by `/`. The TOML command is what gives you `/batonworks`.

## 4. Reload and verify
1. `/mcp reload`, then `/commands reload`. Check with `gemini mcp list` or `/mcp list`.
2. `/batonworks mcp-server-logs list the services in dev` uses only `logs__*` tools, with `env: "dev"`.

## 5. Daily use
- Call `hub__status` to see the automatically detected sibling MCPs and readiness before choosing a child.
- `/batonworks <server-id> <task>`, `/<server-id> --task="…"`, or `batonworks:<server-id> <task>` as plain text.
- Built-in execution profile: `gemini-cli` (`inline`, `single_agent`, with `inherit`/`gemini-2.5-pro`/`gemini-2.5-flash`). Customize models in `config/private/client_profiles.json` and verify with `uv run python scripts/private_config.py client-status`.

## 6. Logs and quirks
- Run `gemini --debug`, or press F12 for the debug console; it captures server stderr. `/mcp list` shows connection errors.
- Stdio servers connect only in trusted folders.

Sources: [MCP servers](https://geminicli.com/docs/tools/mcp-server/), [Commands](https://geminicli.com/docs/reference/commands), [GEMINI.md](https://geminicli.com/docs/cli/gemini-md/), [Configuration](https://geminicli.com/docs/reference/configuration/), [Custom commands](https://geminicli.com/docs/cli/custom-commands/), [Skills](https://geminicli.com/docs/cli/skills/).
