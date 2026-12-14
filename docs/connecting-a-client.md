# Connecting an AI client to batonworks

> **You are an AI agent, and the user wants their client (Antigravity, Claude Code, Cursor, Copilot, Codex, …) to use batonworks.** Follow this file from top to bottom. For the client-specific parts (steps 6–8), use your client's file in [clients/](clients/) (§4). Ask the user only where a step says *Ask*. This task changes **the client's** config. It does not change anything in this repository.

---

## 0. For the human: the prompts

Paste one of these into any agent. Replace `<BATONWORKS_PATH>` with this repo's absolute path (forward slashes). The agent will ask before it writes global config or removes entries.

**A. Full setup (connect, rule, `/batonworks` command).** Use this the first time on each client:

```text
Read <BATONWORKS_PATH>/docs/connecting-a-client.md and follow every step to connect yourself to batonworks,
using the file for this client in <BATONWORKS_PATH>/docs/clients/: register one MCP server named batonworks,
use the shared Windows Hub over authenticated HTTP when this client supports the documented local header helper,
or use its stdio bridge; replace any old entries for its child MCPs, install the always-on rule and the /batonworks command.
Ask me before writing global config or removing entries, and report what you changed at the end.
```

The user may write these prompts in any language. Agents: follow this file the same way regardless.

**B. Instructions only, no changes:**

```text
Read <BATONWORKS_PATH>/docs/connecting-a-client.md and the file for this client in <BATONWORKS_PATH>/docs/clients/,
and tell me exactly what to change in this client to use batonworks, including the rule and the /batonworks
command. Do not edit any file.
```

In this mode the agent does steps 1 and 2. In step 3 it only checks, and reports the launcher command instead of asking the user to run it. Step 5 becomes a list: it names the old entries and removes none. It gives the entry, the rule file, and the commands for steps 4, 6, 7 and 8 instead of running them.

**C. Already connected; only install or refresh the rule and command** (e.g. after `client-rules.md` or the templates changed):

```text
Following sections 2 and 3 of the file for this client in <BATONWORKS_PATH>/docs/clients/, install or
refresh the batonworks always-on rule and the /batonworks command. Replace old copies if there are any.
```

**D. Daily use:** `/batonworks <request in your own words>` (a request ID, a service, a Jira ticket, a pull request, an open question: it goes to the playbook or the flow the routing table in [client-rules.md](client-rules.md) names), or `/batonworks <server-id> <task>`, e.g. `/batonworks mcp-server-logs show the prod logs for service orders-api` or `/batonworks mcp-jira-sync check connection`. For cross-system issue work use `/batonworks investigate <project-alias> <task>` (Codex: `$batonworks investigate …`). Without the command, type `batonworks:<server-id> <task>` or ask a plain-language investigation request. Each client's file lists its exact forms. The rules are in [client-rules.md](client-rules.md).

---

## 1. Rules for the agent

- **Do not edit this repository.** Do not edit `config/`, `scripts/`, or the docs, and never read `config/private/mcps/`, `.local/`, or `.env*`. Adding or changing a child MCP is a different task: [adding-a-child-mcp.md](adding-a-child-mcp.md).
- **Absolute paths go only into the client's config file**, never into a file tracked in this repo. Use forward slashes in JSON: `<BATONWORKS_PATH>/scripts/start.ps1`. Do not use `~`, `%USERPROFILE%`, or `$HOME` inside `args`.
- **Merge, don't overwrite.** Client configs usually hold other servers. Back the file up as `<file>.batonworks.bak` (never overwrite an existing `.bak`), add or replace only the entries named here, and keep the file valid JSON/TOML/YAML.
- **"Project" config means the user's own workspace**, never this repo.
- **Ask** before writing a global/user config, and before removing an existing entry.
- Never print, copy, or ask for provider or child credentials. Client entries use the local HTTP header helper or bridge; each child MCP keeps its own account settings.

---

## 2. The server entry (every client maps to this)

| Field | Windows | macOS / Linux |
|---|---|---|
| name | `batonworks` | `batonworks` |
| transport | stdio (legacy) | stdio (legacy) |
| command | `powershell` | `bash` |
| args | `["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "<BATONWORKS_PATH>/scripts/start.ps1"]` | `["<BATONWORKS_PATH>/scripts/start.sh"]` |
| env | none | none |

```json
{
  "mcpServers": {
    "batonworks": {
      "command": "powershell",
      "args": ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "<BATONWORKS_PATH>/scripts/start.ps1"]
    }
  }
}
```

The launcher finds `uv` (on `PATH` or in the repo's `.tools/`), installs it locally if needed, prepares the Python version from `.python-version`, and starts the Hub with dependencies locked by `uv.lock`. It does not prompt when a client starts it. Bootstrap diagnostics go to stderr, while stdout is reserved for MCP traffic. This entry has been tested end to end as a stdio server, including non-ASCII tool output.

### Shared Windows service options

After the user installs the service with `scripts/batonctl.ps1 install`, configure one of these entries instead of the legacy launcher above:

- **Streamable HTTP:** `http://127.0.0.1:8765/mcp`, with an `Authorization: Bearer …` header. The local header helper `scripts/http_headers.ps1` reads the private service token on demand and returns it only to the client. Use this only when the client supports a dynamic local header helper; the Codex and Claude Code guides show working formats.
- **Stdio bridge:** use the same `scripts/start.ps1` launcher with `-Bridge -ClientName "<AI_CLIENT>"`. The bridge forwards to the shared service, reads the token locally, and labels calls with the client name for activity tracking. Use it when the client cannot safely provide an HTTP header.
- **Attribution:** Streamable HTTP clients are labeled from their MCP `clientInfo`; bridge clients use `-ClientName`. Calls from clients that provide neither appear as `unknown`.
- **Legacy stdio:** keep the launcher without `-Bridge` only for development or if the user intentionally wants an isolated per-client Hub process.

The shared modes expose the same direct child tools plus the shared issue-job tools. Service setup, configuration, approvals, retention, and recovery are documented in [the operator runbook](operations/shared-agent-hub.md). This repo task does not modify the user's client settings; the connecting agent must ask before changing them.

**Fallback** if the client cannot run PowerShell/bash: `command` = the absolute path of `uv` (`where uv` / `which uv`, or `<BATONWORKS_PATH>/.tools/uv.exe`), `args` = `["--directory", "<BATONWORKS_PATH>", "run", "--locked", "batonworks"]`.

---

## 3. Steps

Each step ends with **Done when**. If a step cannot be done, stop and tell the user.

### Step 1: Identify the client and OS
Find out which client you are running in (your system prompt or product name usually says). If unsure, *ask*. Detect the OS and shell. Open the client's file from §4, and read it fully before step 6.
**Done when** you have the client's file open (or [clients/other.md](clients/other.md)).

### Step 2: Find the repo
`<BATONWORKS_PATH>` is the folder that contains `scripts/start.ps1` and this file. Record it as an absolute path with forward slashes.
**Done when** `<BATONWORKS_PATH>/scripts/start.ps1` exists.

### Step 3: Prerequisites and service mode
The launcher installs `uv` into the repo's ignored `.tools/` directory when it is missing, and installs Python from `.python-version` through `uv` when needed. No manual prerequisite step is required. The first launch requires internet access and local write access; if bootstrap cannot complete, it exits with an error on stderr before the Hub starts. For shared Windows mode, follow [the runbook](operations/shared-agent-hub.md) and install its scheduled task only after the user agrees; otherwise use the stdio command below for a one-time setup check:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "<BATONWORKS_PATH>/scripts/start.ps1"
```

On macOS/Linux: `bash "<BATONWORKS_PATH>/scripts/start.sh"`.

When it then sits silently, the legacy stdio Hub is running: press Ctrl+C. In shared mode, `batonctl status` confirms the service; do not leave this second instance running.
**Done when** prerequisites are installed and either the shared service or one-time stdio check starts without a Hub config error.

### Step 4: Check the Hub and its children
In `<BATONWORKS_PATH>`, run (use the `.tools` uv path if `uv` is not on `PATH`):

```powershell
uv run python scripts/smoke.py
```

The Hub automatically detects its supported sibling repositories; do not copy or enable Hub config for a fresh clone. Smoke prints one line per configured child. A missing credential may make a child's upstream check fail while the Hub and other children remain usable. Report that child as unavailable and continue connecting the client. Stop only if the launcher or Hub itself cannot start. This run also finishes any first-time install or build, so the client won't time out on its first start.
**Done when** the Hub starts; report each child's smoke result and later confirm the discovered count with `hub__status`.

### Step 5: Find old direct entries (migration)
The Hub replaces direct connections to its children. Each child is described in `contracts/<server-id>/` (`setup.md` holds its `Repository:` line, which names the child repo (e.g. `../mcp-server-logs`, `../mcp-jira-sync`). In the client's config, find entries that either:
- have `command`/`args` pointing into one of those repos (e.g. `…/mcp-server-logs/start.mjs`, `…/mcp-jira-sync/server.py`, or its old name `…/jira_sync_ticket/server.py`), or
- are named after an old name of a child (`mcp-logs`, `log-hub*`, `mcp-server-log-hub`).

Never remove an entry just because its name mentions a product (e.g. another Jira or Atlassian server). It must point into a child repo or carry one of the old names above.

*Ask* the user, then remove them. Keeping both exposes every tool twice under different names.

If a removed entry set `env` values (e.g. `OPENOBSERVE_ENV`), tell the user. The Hub entry carries no env, so that setting now belongs in the child's Hub config. Setting it is a separate task in [adding-a-child-mcp.md](adding-a-child-mcp.md), e.g. `uv run python scripts/private_config.py set mcp-server-logs env.OPENOBSERVE_ENV '"prod"'`.

Also list user skills, commands, or rules that target an old server name or old tool names (e.g. a `log-hub` skill, or rules that call `query_logs`). They may steer the agent away from the Hub. *Ask* whether to update or remove each one; never delete one without a yes.

If the client has the config in two places (e.g. Antigravity's current and older-build paths), apply the same change to every file that exists. Leftover per-server cache folders from the old entries can be left alone.
**Done when** no entry other than `batonworks` points at a child repo.

### Step 6: Register `batonworks`
Follow §1 of the client's file. Prefer the client's CLI command when it has one. Raise the startup timeout to 60–120 s where the client allows it, because the Hub starts every child before it answers.
**Done when** the entry is saved and the file still parses.

### Step 7: Install the rule and the `/batonworks` command
Follow §2 and §3 of the client's file. *Ask* before writing; use user/global level so they work in every workspace.
- **Rule:** [client-rules.md](client-rules.md) tells the agent how to use the Hub (call forms, `env`, writing tools). The Hub also sends it as server instructions, but not every client shows those to the model.
- **Command:** a skill or custom command built from [clients/templates/](clients/templates/). It gives `/batonworks <server-id> <task>`. In most clients, `/` commands come only from skills or commands, never from the MCP server's name.

A copied rule does not update itself; when `client-rules.md` or a template changes, copy it again (prompt C in §0). Imports (e.g. Claude Code's `@…/docs/client-rules.md` line) and the Hub's server instructions are always current. A copied rule shows its `Version:` line, so a stale copy is easy to spot.
**Done when** the rule and the command are in place, or the user declined.

### Step 8: Reload and verify
1. Reload and verify as §4 of the client's file says. If the user must restart the app, tell them exactly what to do and continue after they confirm.
2. Call `hub__status` and report the detected, connected, disabled, and credentials-required children. Available child tools are named `<prefix>__<tool>` (e.g. `jira__check_connection`, `logs__query_logs`).
3. For each connected child, call its read-only check tool from the `CHECKS` table in `scripts/smoke.py` (today `jira__check_connection`, `pr__check_bitbucket_connection`, `source__check_connection`, `sql__check_connection`, and `logs__list_openobserve_organizations`). Report missing credentials as child readiness work.
4. If logs is connected and its dev account is ready, test the command: `/batonworks mcp-server-logs list the services in dev` (or the client's form from §5 of its file). The agent should use only `logs__*` tools, with `env: "dev"`.
5. Report to the user: the config file you changed, the entries you removed, where the rule and command were installed, and the tool calls that worked.

**Done when** `hub__status` works and every connected child's check result has been reported; credentials can be configured later.

---

## 4. Client files

| Client | File |
|---|---|
| Google Antigravity (App, IDE, `agy` CLI) | [clients/antigravity.md](clients/antigravity.md) |
| Claude Code (CLI, VS Code, JetBrains) | [clients/claude-code.md](clients/claude-code.md) |
| OpenAI Codex (CLI, IDE, app) | [clients/codex.md](clients/codex.md) |
| Cursor (editor, `agent` CLI) | [clients/cursor.md](clients/cursor.md) |
| GitHub Copilot in VS Code | [clients/vscode-copilot.md](clients/vscode-copilot.md) |
| Gemini CLI | [clients/gemini-cli.md](clients/gemini-cli.md) |
| Anything else (Claude Desktop, Copilot CLI, Cline, Roo, Continue, Zed, JetBrains AI, Kiro, OpenCode, Goose, …) | [clients/other.md](clients/other.md) |

Every client file has the same sections: 1 MCP entry, 2 always-on rule, 3 `/batonworks` command, 4 reload and verify, 5 daily use, 6 logs and quirks. Shared templates are in [clients/templates/](clients/templates/).

---

## Moving from mcp-hub

The Hub was named `mcp-hub` before 2026-12-05. On Windows, Setup moves every client it finds (step 1, `batonctl migrate`; see [Moving from mcp-hub](manual-setup.md#moving-from-mcp-hub)), once the repository folder is named `batonworks`; it never edits a workspace `.mcp.json`. Do the same by hand, or for a client Setup does not know:

- Rename the server entry `mcp-hub` to `batonworks`, and replace the old folder name in its paths (`<root>/mcp-hub/scripts/start.ps1` becomes `<root>/batonworks/scripts/start.ps1`). Rename `MCP_HUB_*` variables to `BATONWORKS_*`.
- Replace the skill or command `mcp-hub` with the `batonworks` one (§3 of the client's file), and the always-on rule import or copy (§2).
- Rename allow-list entries such as `mcp__mcp-hub__hub__plan` to `mcp__batonworks__hub__plan`.
- Rename the GitHub repository to `batonworks` (Settings → General → Repository name, and update the About description), then run `git remote set-url origin https://github.com/<owner>/batonworks.git`.

---

## 5. After connecting

- **Tool names change.** Hub tools are `<prefix>__<child tool>`. The mapping for each child is in `contracts/<server-id>/skills.md`. Rules or prompts in other repos that use the old names (e.g. `query_logs`, `jira_check_connection`) should be updated to `logs__query_logs`, `jira__check_connection`.
- **Prompts:** each child has a Hub prompt named after its server ID (e.g. `mcp-server-logs`). It lists that child's tools and its usage rules. Start there when working with one child.
- **Child prompts are not forwarded**, e.g. `investigate_api_bug` from mcp-server-logs. Use the Hub prompt instead.
- **Discovery runs at startup.** Supported child repos must be siblings of `batonworks`; Hub config keeps paths relative to its repo. Restart `batonworks` after adding/removing a sibling or changing private config. The client entry itself never changes.

---

## 6. Troubleshooting

| Symptom | Fix |
|---|---|
| `batonworks` fails to start / no tools | Run `uv run python scripts/smoke.py` in `<P>`. Its FAIL line names the cause. Details are in `<P>/logs/batonworks.jsonl`. |
| `Bootstrap failed: …` in the client log | The launcher could not download/install `uv`, Python, or locked dependencies. Check network access and write permissions, then retry. If `uv` works in a terminal but not in the client, use the §2 fallback with the absolute `uv` path. |
| `spawn powershell ENOENT` | Use `pwsh`, or the absolute path printed by `where powershell`, or the §2 fallback. |
| Timeout on start | Run step 4 first (it finishes builds), then raise the client's startup timeout (§1 of its file). |
| A child's tools are missing | Call `hub__status` first. A missing credential or disabled child has no tools; `smoke.py` and the Hub log diagnose connected children and startup failures. |
| Every tool appears twice | An old direct entry is still configured. Redo step 5. |
| `/batonworks` → "No matching results" (or similar) | The skill or command isn't installed, or the client wasn't reloaded. Redo step 7 with §3 of the client's file. Until then, type `batonworks:<server-id> <task>` without the leading `/`. |
| Server not listed | Wrong file or top key (§1 of the client's file), invalid JSON, or client not reloaded. Restore the `.bak` if needed. |
