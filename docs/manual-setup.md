# Manual setup and details

`Setup.cmd` does all of this for you on Windows (see the [README](../README.md#get-started)). When rerun, it also installs or refreshes the desktop Status app from the latest stable Release after checking its SHA-256. Use **Update** in the app to update the Hub and enabled child MCPs. This page is for running the Hub by hand, on macOS or Linux, or understanding what each part does.

## What Setup prints

`Setup.cmd` prints its log path first, then six steps. Each step lists its sub-steps with their usual duration (`-> Install Python and the Hub libraries (usually 1-5 minutes)`), shows the output of the tools it runs (uv, winget, git, the child preparation, the smoke check) as it arrives, and prints `... still working: <what> (2m 40s). Do not close this window.` when a tool is quiet for 20 seconds. That covers every long program: `git clone`, `winget`, `batonctl` (whose own sub-steps print their lines as they happen), the status app installer and the smoke check (run unbuffered). Each log line is `<time> <LEVEL> [<step>/<sub-step>] <text>`; `batonctl` started by Setup writes the same file. A finished sub-step ends with `OK`, `WARN`, or `FAILED` and its time. A failure prints `Why:` and `Next:` in plain words (no stack trace); a failure that Setup does not know prints the last ten output lines and the log path.

The run ends with a summary table (status and time per step), a numbered "What to do now" list, and the log path, then waits for a key. A step that failed because the Hub could not be installed makes the steps that need the Hub `SKIPPED`. A sub-step that reports `FAILED` always explains itself with `Why:` and `Next:` (from the output of the program that failed, or its last lines and the log path), and so does a step that stops with an error: it still reaches the summary and the list. In step 6, "What to do now" lists the private config files to fill, one per line, taken from the output of `private_config.py init` (see [Private files](#private-files)); there is no fixed table of accounts. Every command Setup prints, including the smoke check, uses absolute paths and `powershell -ExecutionPolicy Bypass -File "<batonctl.ps1>" <command>`, so it runs from a fresh PowerShell window in any folder. A copy of the repository without a `.git` folder (a ZIP download) works, but Setup warns that Hub updates need a Git clone.

**Before step 1, Setup checks this PC** and prints one line for each finding: less than 3 GB free on the drive of the folder (WARN; under 1 GB Setup stops before it changes anything), a folder path with accents or other non-English characters, a path longer than 80 characters, or a folder inside OneDrive (WARN: each can make Node.js tools or file locks fail later), and `github.com` not answering within 8 seconds (WARN: every download will fail until the connection or proxy works).

**Nothing waits for ever.** Every program Setup starts has a time limit: 5 minutes for a `git clone`, 15 for a `winget` install, 10 for the status app and for the check, and 25 for `batonctl install`; downloads give up after 2 minutes. When the limit passes, Setup stops the program and everything it started, prints `Timed out after ...`, and the step reports `Why:` (look for a Windows permission window hidden behind other windows) and `Next:`. After a minute without output the `still working` line also names the programs that the step started, so you can see what it waits for.

**Step 4 separates a failed install from an unreachable service.** When the Hub and every child are connected and list their tools, but a child's own service does not answer (a wrong or expired token, a VPN that is off), step 4 is a **WARN** that names the children and says to check their account in `config\private\mcps\<child>.json`. A child that is not connected, lists no tools, or a Hub that does not answer still makes step 4 **FAILED**. An empty folder left by a cancelled `git clone` counts as a missing child and is downloaded again.

- **Log:** `logs/setup-<yyyyMMdd-HHmmss>.log`, the five newest are kept; the status app installer writes `logs/status-app-installer.log`. The format and the privacy rules are in [Security and logging](security-and-logging.md#diagnostic-files). You read these files; agents never open them.
- **Exit code:** `0` when every step is `OK` or `WARN`, `1` when any step is `FAILED`. `Setup.cmd` returns it after the key press, so a script that starts it can tell.
- **Status app installer:** Setup runs it silently (`/SILENT /SUPPRESSMSGBOXES /NORESTART`) and waits for its exit code, so it never waits for the app to be closed. The Hub install opens the status app.

## Run

Python 3.12 is the project runtime (`.python-version`, `requires-python >=3.12`). The launcher prepares the local prerequisites before starting.

**Support matrix.** The per-client stdio Hub works on Windows, macOS, and Linux. The shared Task Scheduler service and preflight's winget runtime install are Windows-only; investigation job blobs use Windows DPAPI on Windows and fall back to a user-only `0600` Fernet key (`job_store.key`) on macOS/Linux. Details: [Packaging and QC → Support matrix](packaging-and-qc.md#support-matrix).

Run directly, including when an AI client starts the Hub over stdio:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

On Linux or macOS:

```sh
bash scripts/start.sh
```

### Shared Windows service

After preparing this repository and the desired child MCPs, follow [the shared Agent Hub runbook](operations/shared-agent-hub.md). The service starts at sign-in through Task Scheduler, listens only on loopback, and shares child connections and investigation jobs across local AI clients.

Windows blocks unsigned scripts by default on a client edition. If PowerShell refuses `.\scripts\batonctl.ps1`, run it as `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\batonctl.ps1 <command>` (Setup prints its commands this way). `uv` is installed into the repository's `.tools\` folder when it is not on your PATH, so a plain `uv run` may not be found: use `.\.tools\uv.exe run ...` there.

```powershell
.\scripts\batonctl.ps1 install    # first time: register the task, then start
.\scripts\batonctl.ps1 start      # check and install prerequisites, then start
.\scripts\batonctl.ps1 status
.\scripts\batonctl.ps1 app       # open the desktop status app (the installed one, else from source)
.\scripts\batonctl.ps1 app -Install # install or refresh the app from the latest stable release after checking its SHA-256
.\scripts\batonctl.ps1 autostart # show or change the Hub's sign-in task: -Target hub -State on|off
.\scripts\batonctl.ps1 uninstall -WhatIf # list what uninstall would remove; remove nothing
.\scripts\batonctl.ps1 uninstall # remove what Setup installed (asks you to type YES; -Yes skips the question)
```

**Uninstall.** `batonctl uninstall` undoes what Setup installed so that you can install again from scratch (`Setup.cmd`). It stops the Hub, removes its sign-in task, uninstalls the desktop status app with its sign-in entry, stops the Python and uv processes that run from this folder, and deletes the `.venv`, `.tools`, `.uv-cache` and `logs` folders (a junction or symlink inside them is removed as a link, never followed). It keeps everything you or other tools put there: `config\private` (your accounts), the child repositories next to batonworks, the data under `%LOCALAPPDATA%\batonworks` and `%APPDATA%\batonworks-status`, `vendor\` (BitNet), the settings of your AI clients, and the Python, Node.js and Git that winget installed. It refuses to run in a folder that is not the batonworks repository and never removes a path outside it. Run it again at any time: what is already gone is skipped.

**Desktop status app.** A separate product with its own installer, `batonworks-status-setup-<version>.exe`, published with its SHA-256 on the repository's Releases page by CI when a raised version reaches `master` (or build it yourself with `uv run --isolated --group build python scripts/build_desktop.py`; see [docs/desktop-app.md](desktop-app.md#build-the-installer)). Install it per user, then open **batonworks Status** from the Start Menu; it can also open at every sign-in. It is a viewer: it finds the Hub through the connection file the Hub writes and uses only the Hub's HTTP API, never a Hub or child file. It shows:
- whether the Hub is running, and in which mode;
- whether each child MCP is connected;
- with the activity UI, the connected AI clients.

The window has a **Start Hub** button when the Hub is stopped. Its **Settings** page has four tabs:
- **Appearance:** theme, language, glass on or off and its style (Frosted or Clear), card opacity, and background tint.
- **Hub:** start, restart, or stop the Hub; **Track AI clients** (the activity UI, kept on for every start); **BitNet (local AI)** (install and toggle); and whether the Hub and the app start at sign-in.
- **MCPs:** each child MCP on or off, and its access switches (live-reloaded without restarting the Hub).
- **Config:** `projects.json`, `agents.json`, and each child MCP's required settings (`hub-requirements.json`), each with a button to open its private file in your editor.

Its **AI accounts** page (👤) lists them: pick one of your signed-in Claude Code or Codex profiles (folders such as `.claude`, `.claude-work` or `.codex-work` in your home) and **Switch**, and the VS Code extension (Claude Code) and new terminals use it. It works while the Hub is stopped; see [AI agent accounts](desktop-app.md#ai-agent-accounts).

The Hub saves those changes to `config/private/hub.json` (child on/off toggles hot-reload live; tracking and BitNet changes apply at the next Hub start), so the Hub and MCPs tabs need a running Hub (the Config tab can still open files that exist); Restart and Stop ask for a second click. Secrets never appear in the app. Design rules, states, and keys are in [docs/desktop-app.md](desktop-app.md).

Every start first syncs the locked Python environment and runs the pre-start checks: each enabled child's runtime (Node.js or .NET SDK is installed or upgraded with winget when needed) and its dependency step. When the BitNet extension is on, preflight reports whether BitNet is installed without downloading it (BitNet installs from the desktop app under Settings → Hub). `batonctl preflight` only reports them. See [Pre-start checks](operations/shared-agent-hub.md#pre-start-checks).

Clients with a safe dynamic-header helper can connect over HTTP using `scripts/http_headers.ps1`. Other clients use the stdio bridge by passing `-Bridge -ClientName "<AI_CLIENT>"` to `scripts/start.ps1`. The existing stdio launcher remains available for development and per-client compatibility.

The Hub starts in fast mode by default: tool calls are not tracked beyond the audit log. Turn on **Track AI clients** in the desktop app to keep activity tracking on for every start, or add `-Ui` to `start`, `restart`, or `install` to run it until the next start (see [Fast mode and activity tracking](operations/shared-agent-hub.md#fast-mode-and-activity-tracking)). The desktop app and `batonctl status` show connected AI clients when tracking is on. HTTP clients are labeled from MCP `clientInfo`; bridge entries can pass `-ClientName <AI_CLIENT>`.

If `uv` is missing (on Windows, also when the one on `PATH` is older than the pinned version), the launcher installs a pinned uv release under the ignored `.tools/` directory without changing the global `PATH`, after checking the installer's SHA-256 ([details](packaging-and-qc.md#pinned-uv-installer)). It then installs Python from `.python-version` when needed and runs `uv run --locked --no-default-groups`, which creates or synchronizes the project environment from `uv.lock` without the `dev`, `build` and `desktop` groups; the environment preparation (`start.ps1 -Prepare`, run by `batonctl` and by the sign-in launcher) is `uv sync --locked --no-default-groups --inexact`, so a developer's `ruff`, `coverage` and Qt stay installed. The first run needs internet access and write access to the repository and uv-managed data/cache directories. If download or installation fails, the launcher exits with a diagnostic on stderr before starting the Hub. Stdout stays reserved for MCP protocol traffic.

To connect an AI client, give it prompt A of [docs/connecting-a-client.md §0](connecting-a-client.md#0-for-the-human-the-prompts); the same section has the instructions-only, rule-refresh and daily-use prompts.
Daily use after that: `/batonworks <server-id> <task>` (Codex: `$batonworks …`), e.g. `/batonworks mcp-server-logs show the prod logs for service orders-api`. For a cross-system issue, use `/batonworks investigate <project-alias> <task>`; the Hub routes a bounded asynchronous job (shared service only, see [docs/operations/shared-agent-hub.md](operations/shared-agent-hub.md)). Without the command installed, type `batonworks:<server-id> <task>` or ask for the investigation in plain language.

The Hub discovers the supported child repositories (the servers in `config/hub.example.json`) next to this repo at startup. Paths in Hub configuration are relative to this repo, such as `../mcp-server-logs`; they are resolved only in memory. Optional `config/private/hub.json` and per-child private configs override defaults. `BATONWORKS_CONFIG` still selects an explicit private manifest.

## Default setup

The supported children and exposed tools are mapped in [config/hub.example.json](../config/hub.example.json) and [config/mcps/](../config/mcps/). Clone the repos you want into one parent folder, keeping these folder names:

```text
<parent>/
  batonworks/
  mcp-server-logs/
  mcp-jira-sync/
  mcp-pr-companion/
  mcp-read-source/
  mcp-sqlserver/
```

```powershell
cd <parent>
foreach ($repo in "batonworks", "mcp-server-logs", "mcp-jira-sync", "mcp-pr-companion", "mcp-read-source", "mcp-sqlserver") { git clone "<GIT_BASE>/$repo.git" }
```

Connect your client to `batonworks` using [the client guide](connecting-a-client.md). No Hub config copy or enable step is needed for a fresh clone. Call `hub__status` to see how many child repos were detected and which are connected, disabled, or need credentials. A child without credentials may remain unavailable while the others work; the Hub does not expose a child's tools until it supplies their schemas. The client still needs a path to the Hub launcher because it can start from any working directory.

| Server ID | Repo | Exposed tools | Where the user fills credentials | Contract |
|---|---|---|---|---|
| `mcp-server-logs` | `../mcp-server-logs` | `logs__*` | The child's `config/openobserve.<env>.env` and `config/seq.env`, else `openobserve` / `seq` in `config/private/mcps/mcp-server-logs.json` | [contracts/mcp-server-logs/](../contracts/mcp-server-logs/setup.md) |
| `mcp-jira-sync` | `../mcp-jira-sync` | `jira__*` | The child's `.env`, else `jira` in `config/private/mcps/mcp-jira-sync.json` | [contracts/mcp-jira-sync/](../contracts/mcp-jira-sync/setup.md) |
| `mcp-pr-companion` | `../mcp-pr-companion` | `pr__*` | The child's `.env`, else `bitbucket` in `config/private/mcps/mcp-pr-companion.json` | [contracts/mcp-pr-companion/](../contracts/mcp-pr-companion/setup.md) |
| `mcp-read-source` | `../mcp-read-source` | `source__*` | Project roots by alias in the child's `config/private/projects.json` | [contracts/mcp-read-source/](../contracts/mcp-read-source/setup.md) |
| `mcp-sqlserver` | `../mcp-sqlserver` | `sql__*` | The child's `dbconfig.json`, else `mssql` in `config/private/mcps/mcp-sqlserver.json` | [contracts/mcp-sqlserver/](../contracts/mcp-sqlserver/setup.md) |

For logs/Jira/PR/SQL Server credentials, each value is taken from the first place that has it: the child config's `env`, then the child's own files, then the Hub section (copy the template to `config/private/mcps/<id>.json` and fill it by hand; it applies only where the child's own files leave a value unset). Every child's check tool reports which one it used; see [Configuration sources](child-mcp-compatibility.md#configuration-sources). Source roots are registered separately by alias and have no upstream credentials. A value left in the child's own files wins over the same value in the Hub file.

Prepare each child once:

- `mcp-server-logs`: `node start.mjs --preflight` in the child repo (Node 22+; installs, builds, creates the account files).
- `mcp-jira-sync`: nothing to install there; it runs on this repo's venv, so `uv sync` here covers its dependencies. Do not `pip install` into another Python.
- `mcp-pr-companion`: `node bin/cli.js prepare` in the child repo (Node 20.12+).
- `mcp-read-source`: no upstream account or build step; register local roots by alias in its private config as described in its contract.
- `mcp-sqlserver`: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/prepare.ps1` in the child repo (.NET 10 SDK; publishes `publish/McpSqlServer.exe` when it is missing or older than `src/`).

Then fill each child's credentials and run `uv run python scripts/smoke.py`. `batonctl install` creates every private file from its template with `private_config.py init` (after it prepared the environment, before it starts the Hub), and Setup step 6 runs `init` again to list the files to fill (see [Private files](#private-files)); an `init` failure only warns; a child's own files still win over the Hub file, so a child that already has its account in its own files needs nothing here, and Jira falls back to those files while its Hub file is empty. In automatic mode, the Hub selects this repo's `.venv` Python for Jira on each platform. To disable a detected child, create a minimal `config/private/hub.json` such as `{"version":1,"servers":{"mcp-jira-sync":{"enabled":false}},"features":{}}`. Private fields override defaults; `enabled: false` wins over discovery. `servers` and `features` may be left out, and a missing or `null` key then means none, so the same file can be `{"version":1,"servers":{"mcp-jira-sync":{"enabled":false}}}`; `version` is still required. The only account files created automatically are the template copies that `init` makes (empty values, never overwritten); `hub.json` is created only by the desktop app or by hand.

## Private files

`uv run python scripts/private_config.py init [--server <id>]` creates each missing private file from its tracked template and never opens, reads, merges into or overwrites a file that exists. It prints `created <file>`, `exists  <file>` or `no template for <id>` per file, then the ordered list of files to fill with one hint each. Run it again any time: it is safe. `keys` and `set` run `init --server <id>` first when the child's file is missing.

| Template | Private file | Fill it with |
|---|---|---|
| `config/mcps/<id>.example.json` for each default child | `config/private/mcps/<id>.json` | the child's account values (only where its own files do not hold them) |
| `config/projects.example.json` | `config/private/projects.json` | project aliases and log targets |
| `config/agents.example.json` | `config/private/agents.json` | provider, model and API key per investigation role |
| `../mcp-read-source/config/projects.example.json` (when the child folder exists) | `../mcp-read-source/config/private/projects.json` | your local project folders |

`init` never creates a child's own `.env` or `dbconfig.json`; the user fills those in the child repository.

To see every key with a realistic value, open the matching `*.full.example.json` next to each template ([config/README.md](../config/README.md#starter-files-and-full-samples)). Those samples are never copied or read.

## Fill in each child's accounts

Each child MCP manages its own credentials locally:

### 1. `mcp-jira-sync`
- **Location:** `../mcp-jira-sync/`
- **Configuration:** Run the child's interactive setup:
  ```powershell
  cd ../mcp-jira-sync
  uv run python cli.py
  ```
  Follow the prompts to enter your Jira URL, user email, and API token.
- See [contracts/mcp-jira-sync/](../contracts/mcp-jira-sync/setup.md).

### 2. `mcp-pr-companion`
- **Location:** `../mcp-pr-companion/`
- **Configuration:** Copy `.env.example` to `.env` in the child and fill in `BITBUCKET_EMAIL`, `BITBUCKET_API_TOKEN`, and `BITBUCKET_REPOSITORY` (comma-separated repositories; `BITBUCKET_WORKSPACE` is the optional default workspace). The Hub file `config/private/mcps/mcp-pr-companion.json` uses the same names in lower case under `bitbucket` (`workspace`, `repository`). The child starts without them; until they are set, its tools answer `No Bitbucket credentials` and the smoke check shows `WARN`.
- See [contracts/mcp-pr-companion/](../contracts/mcp-pr-companion/setup.md).

### 3. `mcp-server-logs`
- **Location:** `../mcp-server-logs/`
- **Configuration:**
  - For **OpenObserve**: Edit `config/openobserve.dev.env` (and optionally `stg`, `prod`) to set `OPENOBSERVE_URL`, `OPENOBSERVE_EMAIL`, and `OPENOBSERVE_TOKEN`.
  - For **Seq**: Run `node start.mjs --cli` to configure the server URL and API key.
- See [contracts/mcp-server-logs/](../contracts/mcp-server-logs/setup.md).

### 4. `mcp-read-source`
- **Location:** `../mcp-read-source/`
- **Configuration:** Add allowed source project folders to `config/private/projects.json`:
  ```json
  {
    "version": 1,
    "projects": {
      "orders-api": "<path/to/orders-api>"
    }
  }
  ```
- See [contracts/mcp-read-source/](../contracts/mcp-read-source/setup.md).

### 5. `mcp-sqlserver`
- **Location:** `../mcp-sqlserver/`
- **Configuration:** Copy `dbconfig.example.json` to `dbconfig.json` in the child and fill in `server`, `username`, and `password` (optionally `allowed_databases`). A read-only login is recommended: the child's `docs/readonly-login.sql`. The child starts without them; until they are set, its tools answer `not configured` and the smoke check shows `WARN`.
- See [contracts/mcp-sqlserver/](../contracts/mcp-sqlserver/setup.md).

## Check connections

```powershell
uv run python scripts/smoke.py
```

It starts the Hub as an MCP host would and prints one line per enabled child MCP, in turn (a failing child does not stop the next), then one for the Hub itself. `hub__status` also lists detected children that are disabled or need credentials:

```text
mcp-jira-sync     PASS  8 tools, jira__check_connection ok (4.9 s)
mcp-server-logs   PASS  15 tools, logs__list_openobserve_organizations dev=ok stg=ok prod=ok (1.7 s)
mcp-read-source   WARN  14 tools, source__check_connection unset (0.6 s)
batonworks           PASS  hub__status ok, 3/3 children connected
```

`WARN` means that child's account or project folders are not filled in yet, or that a source project has no branch for an environment its Hub project allows; fill them in (see [each child's accounts](#fill-in-each-childs-accounts)), restart the Hub, and run it again. It does not fail the run. A `FAIL` line names the cause:

| Output | Meaning |
|---|---|
| `not connected: <event> (<error_type>)` | The child didn't start or didn't answer within its `connectTimeoutSeconds` (`TimeoutError`); check `cwd`/`command`. The user can read the child's own output in `logs/children/<server-id>.log`. |
| `not connected (no Hub events; see logs)` | No events from this run (rare, e.g. log rotation); rerun. |
| `no exposed tools: <tools>` / `tool not found: <tools>` | Wrong tool names in `hub.json`. |
| `check tool not exposed: <tool>` | The `CHECKS` tool in `scripts/smoke.py` is not allowlisted. |
| `<tool> <env>=failed` | The child is up but can't reach that upstream environment; check its local account file. |
| `smoke=FAIL (<type>: Hub config is invalid …)` | `hub.json` or a child config is invalid; see `config.load.failed` in the log. |
| `WARN client copy ~/<path> is older than this repo` | An installed client rule, skill or command (`CLIENT_COPIES` in `scripts/smoke.py`) differs from this repo, so the agent reads rules that conflict with the Hub's. Copy it again with prompt C of [connecting-a-client.md](connecting-a-client.md). Only a warning. |

A child without a `CHECKS` entry, and without a declared check tool that needs no arguments, gets `PASS  N tools, connected (no read-only check in CHECKS)`. With no enabled children, smoke exits successfully and the Hub still exposes `hub__status`; enabled children that fail to connect or fail their check, or a Hub that does not answer `hub__status`, make it exit 1. Exit code 0 means nothing failed (warnings are allowed); a failed upstream check means that child is not ready, not that sibling discovery failed. Tool responses and error texts are never printed. Full details are in `logs/batonworks.jsonl`.
