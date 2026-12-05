# GitHub Copilot in VS Code (agent mode)

Do the general procedure in [../connecting-a-client.md](../connecting-a-client.md), and use this file for steps 6–8. `<P>` = the batonworks repo's absolute path, with forward slashes. Facts were checked against the official docs on 2026-10-28.

## 1. MCP entry
- For the shared Windows service, this guide uses the **stdio bridge** because the Copilot harness's HTTP config has no built-in helper that can read the Hub token from private storage. Keep the local command and append `-Bridge` to its args:
  ```json
  { "servers": { "batonworks": { "type": "stdio",
      "command": "powershell",
      "args": ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "<P>/scripts/start.ps1", "-Bridge", "-ClientName", "GitHub Copilot"] } } }
  ```
  The existing entry without `-Bridge` below starts an isolated per-client Hub.
- **File:** the user-profile `mcp.json` (Command Palette → **MCP: Open User Configuration**). A workspace-only alternative is `.vscode/mcp.json` in the user's workspace.
- **Shape:** the top-level key is **`servers`** (not `mcpServers`), with `"type": "stdio"`:
  ```json
  { "servers": { "batonworks": { "type": "stdio",
      "command": "powershell",
      "args": ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "<P>/scripts/start.ps1"] } } }
  ```
  macOS/Linux: `"command": "bash", "args": ["<P>/scripts/start.sh"]`.
- Do not also add it to `~/.copilot/mcp-config.json`, or the server appears twice.

## 2. Always-on rule
- VS Code includes MCP server instructions in its base prompt (since 1.104). Install the rule as well, for consistency.
- **File:** append the content of `<P>/docs/client-rules.md` to `~/.copilot/copilot-instructions.md`, the personal always-on instructions. This needs the setting `github.copilot.chat.codeGeneration.useInstructionFiles` to be on.

## 3. The `/batonworks` command
- **Install:** copy `<P>/docs/clients/templates/batonworks/SKILL.md` to `~/.agents/skills/batonworks/SKILL.md`. That gives `/batonworks` in Copilot Chat.
- VS Code also shows the Hub's MCP prompts natively, as `/batonworks.<server-id>` (older builds: `/mcp.batonworks.<server-id>`), and asks for `task` in a dialog.

## 4. Reload and verify
1. Command Palette → **MCP: List Servers** → `batonworks` → Start (or Restart). Accept the trust prompt. Use Chat in **Agent** mode.
2. `/batonworks mcp-server-logs list the services in dev` uses only `logs__*` tools, with `env: "dev"`.

## 5. Daily use
- Call `hub__status` to see the automatically detected sibling MCPs and readiness before choosing a child.
- `/batonworks <server-id> <task>`, `/batonworks.<server-id>`, or `batonworks:<server-id> <task>` as plain text.
- Built-in execution profile: `github-copilot` (`runSubagent`, default `single_agent`, with `inherit`/`claude-sonnet`/`gpt-5`/`gemini-pro` and `gpt-5-mini`/`claude-haiku`/`gemini-flash`). Customize models in `config/private/client_profiles.json` and verify with `uv run python scripts/private_config.py client-status`.

## 6. Logs and quirks
- **MCP: List Servers** → `batonworks` → **Show Output**. For more detail, run **Developer: Set Log Level** → Trace. The Chat Debug view shows what the model received.
- The limit is 128 tools per request. Check the currently allowlisted Hub tools if the child set changes.

Sources: [MCP servers](https://code.visualstudio.com/docs/copilot/customization/mcp-servers), [MCP config reference](https://code.visualstudio.com/skills/reference/mcp-configuration), [Custom instructions](https://code.visualstudio.com/docs/copilot/customization/custom-instructions), [Agent skills](https://code.visualstudio.com/docs/copilot/customization/agent-skills), [Release 1.104](https://code.visualstudio.com/updates/v1_104), [Troubleshooting](https://code.visualstudio.com/skills/agent-troubleshooting/troubleshooting).
