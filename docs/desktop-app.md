# Desktop status app

A resizable frosted-glass window (Qt), installed on its own with `batonworks-status-setup-<version>.exe`. The app and its installer are GPL-3.0-only, because the app uses PySide6-Fluent-Widgets (GPL-3.0); the Hub stays MIT. See [src/batonworks/desktop/LICENSE](../src/batonworks/desktop/LICENSE) and [THIRD-PARTY-NOTICES.md](../THIRD-PARTY-NOTICES.md). It reads Hub state over HTTP and reads its own preferences and the sanitized update state file under user app data. Its Accounts page switches which AI agent account the VS Code extension and new terminals use; that is the only change it makes outside its own files and the Hub ([AI agent accounts](#ai-agent-accounts)). Its Chat page answers questions through the Hub with the AI agents already signed in on the PC ([Chat](#chat)). It shows whether the Hub and child MCPs are working, and, when enabled, which AI clients use them. Its Settings page holds the Hub's everyday options. It checks for updates on launch and every hour and offers **Check updates** and **Update** actions ([Updates](#updates), [versioning.md](versioning.md)). This file is the reference for the app. Any change to the app follows it, and a change to the app's behavior or design updates it.

## Purpose and scope

- **Status.** The window shows the Hub state, the Hub mode (fast or activity UI), one row per child MCP, and, with the activity UI, the live AI clients plus those active in the last 30 minutes. With the activity UI, a child in use gets a short line saying which AI client is using it now, or used it in the last 2 minutes, and each AI client row shows the children it uses (see [Child usage line](#child-usage-line)).
- **Main action.** **Start Hub** runs `batonctl start` in the background, without a window. The ⟳ button beside the Child MCPs count polls at once.
- **Mini bar (⤡).** **Mini bar** in the side rail (⤡ in the Hub card of a narrow window) shrinks the app to a one-line bar that stays above other windows: one dot per child (a filled blue dot while an AI client calls it), the connected count, and the AI-client count; while the Hub is not running, the Hub's dot and state word instead. Drag it anywhere; its last button brings the full window back, with the size, the maximized state and the page it had. When Claude Code profiles exist, a small `C: <profile>` button shows the one in use and opens a menu that switches it ([AI agent accounts](#ai-agent-accounts)). The app reopens in the mode, at the place and with the size it was left (see [Design keywords](#design-keywords)).
- **Chat (💬).** The **Chat** page (Ctrl+2, or Ctrl+Alt+B from any program) asks Claude Code, Codex or Antigravity one question at a time. The agent uses the Hub's tools only. See [Chat](#chat).
- **Accounts (👤).** The **AI accounts** page (Ctrl+3) shows the signed-in profiles of each AI agent (Claude Code, Codex), which profile the VS Code extension and new terminals use, and a **Switch** button. It works while the Hub is stopped. See [AI agent accounts](#ai-agent-accounts).
- **Settings (⚙).** The **Settings** page (Ctrl+4) has four tabs:
  - **Appearance:** theme (Light/Dark), language (EN/VI), frosted glass on or off, its style (Frosted/Clear), card opacity (0–100 %), and background tint (0–90 %). These are remembered in the app's own `%APPDATA%\batonworks-status\desktop.json`. **Reset to defaults** turns glass on in the Frosted style and restores the theme's tuned opacity and tint, keeping the theme and language. Without a saved choice, the app follows the Windows app theme and display language.
  - **Hub:**
    - Start, Restart, and Stop the Hub (`batonctl start`, `restart`, `stop`).
    - **Track AI clients**, the activity UI saved for every start (see [Hub settings](#hub-settings)).
    - **BitNet (local AI)**, plan requests and condense large results on this PC. While it is not installed the tab shows **Install BitNet**; see [BitNet install](#bitnet-install).
    - **Start Hub at sign-in** (the Hub's task, changed through the Hub's API) and **Open this app at sign-in** (the app's own entry in the user's Run key; only in the installed app).
  - **MCPs:** each child MCP on or off; the arrow of a row opens what that child may do, per environment (see [Access switches](#access-switches)).
  - **Config:** `projects.json` and `agents.json`, then each child MCP's required settings and the state of its requirements file (see [Child config files](#child-config-files)). The edit button of each row opens its private file in the user's editor; the app never reads its values.

  The Hub keeps these settings, so the Hub and MCPs tabs show them only while it runs (otherwise `desktop.settings.needsHub`); the Config tab keeps its file rows while the Hub is stopped (see [Child config files](#child-config-files)). Changes are saved by the Hub to `config/private/hub.json`: toggling a child MCP (`servers.<id>.enabled`) live-reloads that child via `HubRuntime.reload_server`, an access switch applies from the next call, while tracking and BitNet extension changes apply at the next Hub start (the card shows **Restart Hub**).
- **Update card.** The card reports updates for the Hub and enabled child MCPs, and stays compact: the title, one status sentence, one summary line (`done/total done`, then only the components that are not finished, with their state or error; the tooltip lists every component), and a rolling log of the newest progress line per component (three rows, newest on top, each older row fainter, fixed height). One main button shows at a time: **Update**, or **Retry** for failed components; a ⟳ button checks now, and **What's new** sits under the buttons when a newer version is offered. The status sentence is red only when installing the app itself failed. The app installer runs last when a newer release exists (see [Updates](#updates)).
- **Waiting for you (approval gates).** A pipeline such as `ticket-to-pr` stops at two gates, **plan** and **diff**, that only the user may approve, here or with the `baton` CLI. While runs wait, a **Waiting for you** card appears on the Overview (hidden when none wait), the Overview entry shows how many wait, and the card lists each run: pipeline, which gate, and a one-line summary. The list is read on the same 5-second poll as the status (`GET /dashboard/api/runs?state=awaiting_gate`; an older Hub without that route shows nothing). **Review** opens a dialog, because a card is too narrow for a diff:
  - The plan or diff shows one page at a time (`GET /dashboard/api/runs/{run_id}/gates/{gate}?offset=…&limit=4000`), read on a worker thread so the window never freezes; **Next page** follows `next_offset` until it is empty. A diff uses a fixed-width font without wrapping. Text from the Hub is shown as plain text, never as markup.
  - **Reject** is available after the first page. **Approve** is available only after the last page, because a decision on text the user did not read is unsafe.
  - Either button first shows what will happen, in plain words, and sends nothing until the user clicks the confirmation: approving a plan means the Writer starts changing code in an isolated copy of the repository; approving a diff means the branch is pushed and a pull request link is shown; rejecting means nothing more is written. Enter never presses a button.
  - The decision (`POST /dashboard/api/runs/{run_id}/gates/{gate}` with `{"action", "digest"}` and the header `X-Batonworks-Channel: status-app`) carries the digest that came with the pages the user read. If the digest changes between pages, the dialog clears the text, says so, and reads again from the first page instead of deciding.
  - An error from the Hub (already decided, expired; HTTP 400, 404, 409 with `{"error": "<sentence>"}`) shows as that plain sentence, the dialog accepts no further decision, and the list is read again. Without a sentence the dialog says `desktop.gates.error.page` or `desktop.gates.error.decision`.
- **Not in scope.** Full job timelines, logs, tool allowlists, cache times, and every secret stay outside the desktop app. There is no browser interface for job review. The app never shows tool arguments, results, tokens, or file paths, except on the Chat page: the answers there, the count of LLM tokens used, and the arguments of a write that waits for the user. The Chat page edits no file, runs no command, takes no attachment, and holds one chat at a time.

## Install, run, disable

| Action | How |
|---|---|
| Get or refresh the app | Double-click `Setup.cmd` in the batonworks checkout, or run `.\scripts\batonctl.ps1 app -Install`. Both use the latest stable GitHub Release and verify the installer SHA-256. Setup installs the app if missing and refreshes it when the Release is newer; if it is open, Setup closes and reopens it while preserving its sign-in choice. An existing app is kept if the check, download, checksum, or installer fails. For a first install only, `batonctl app -Install` may fall back to a build in `dist/` (which may be older), then to running from source. A private repository's release needs a signed-in download. |
| Install the app | Run `batonworks-status-setup-<version>.exe` (per user, no admin). Choose a desktop icon and **Open at sign-in**. |
| Open the app | Start Menu or desktop → **batonworks Status**, or `.\scripts\batonctl.ps1 app` |
| Run it from source (development) | `uv run python -m batonworks.desktop` |
| Turn opening at sign-in off / on | Settings → Hub → **Open this app at sign-in** (installed app only) |
| Turn the Hub's start at sign-in off / on | Settings → Hub → **Start Hub at sign-in**, or `.\scripts\batonctl.ps1 autostart -Target hub -State off` / `on` |
| Update | Use **Check updates** or **Update** in the installed app. It updates enabled child MCPs, the Hub, and the app release when available. How versions and upgrades work: [versioning.md](versioning.md). |
| Run the downloaded installer again (same or older version) | It does not downgrade or reinstall the app; use `Setup.cmd` to refresh to a newer stable Release. |
| Uninstall | Run the setup again and choose **Uninstall**, or Windows Settings → Apps → **batonworks Status**. It removes the app, its shortcuts, its sign-in entry, its remembered look, and its saved chats; the Hub and its MCPs are not touched. |
| Save review screenshots of every state | `uv run python -m batonworks.desktop --screenshot <folder>` (see [Screenshot review](#screenshot-review)) |

- The installer puts the app in `%LOCALAPPDATA%\Programs\batonworks Status` and writes `HKCU\Software\batonworks-status\InstallPath`, which `batonctl app` uses. Without an installed app, `batonctl app` runs the source copy with the venv's `pythonw.exe`.
- The Hub registers no task for the app: the app's installer owns its sign-in entry.
- Only one copy runs. A second start finds the `Local\batonworks-status` mutex taken and exits; the installer and uninstaller use the same mutex to ask the user to close the app.
- Closing the window exits the app. It comes back at the next sign-in (when that is on) or from the Start Menu.
- The window can be resized (at least 400 x 420), maximized, and shown in full screen (F11; Esc leaves it). See [Window and pages](#window-and-pages).
- The installed app never uses `.venv`, so `batonctl` never stops it. A copy run from source keeps Qt libraries in `.venv` open, so `batonctl` stops that copy before an environment sync (`Stop-StatusApp`) and reopens it afterwards (`Restore-StatusApp`).
- At sign-in the app can open before the Hub has started. It shows **Not running**, then **Running** at the next poll.

### Build the installer

```powershell
winget install JRSoftware.InnoSetup                  # once per build machine
uv run --isolated --group build python scripts/build_desktop.py # -> dist\batonworks-status-setup-<version>.exe
```

`scripts/build_desktop.py` draws the icon with Qt, bundles the app with PyInstaller (`packaging/desktop/batonworks-status.spec`, one folder, no console), checks that the bundle carries the Microsoft Visual C++ runtime (`BUNDLED_RUNTIME`) and package metadata version, starts the bundled exe once in `--screenshot` mode as a self-check (a failure that happens only in the frozen app stops the build), and compiles `packaging/desktop/installer.iss` with Inno Setup. `--isolated` builds in a temporary environment, so it never syncs the shared `.venv`, whose entry-point exes the running Hub and AI-client bridges keep locked. The version is the one in `pyproject.toml`. Everything goes to `build/` and `dist/`, which git ignores; never commit them. The `build` dependency group holds PyInstaller and is synced only on request.

Before anything is installed, the setup:

- **Looks for an installed copy.** For an older version it asks to update in place, keeping the app's folder and preferences. For the same or a newer version it does not install again and offers to uninstall.
- **Shows a System check page.**
  - **Windows:** 10 version 1809 or later, 64-bit (`MinVersion`), which ships the Universal C runtime.
  - **Libraries:** Python, Qt and the Visual C++ runtime ship inside the app, so nothing else is installed.
  - **Disk space:** at least 300 MB free, or setup stops.
  - **The Hub:** whether its connection file exists. A missing file is only a warning; setup checks existence only and never reads the token.

The installer is not code-signed, so Windows SmartScreen may show "Unknown publisher" the first time (More info → Run anyway); antivirus software or an AppLocker policy can also warn or block an unsigned installer or app. This is a known limitation. Setup runs the installer silently (`/SILENT /SUPPRESSMSGBOXES /NORESTART /LOG=...`), waits for its exit code, and does not wait for the app; if the installer fails, Setup warns and continues, and its log is `logs/status-app-installer.log`. The installer's output and a heartbeat are shown while it runs, with a line before and after it. The app from source (no installer) runs with the `desktop` dependency group: `batonctl app` uses `uv run --locked --inexact --no-default-groups --group desktop pythonw -m batonworks.desktop`, started with no console window of its own (Windows Terminal ignores a hidden `Start-Process` for a console program such as `uv.exe`) and without waiting for it; `batonctl` stops that copy before an environment sync and reopens it afterwards. `batonctl install`, `start` and `restart` sync the Hub environment with `uv sync --locked --no-default-groups --inexact`, so a development checkout keeps the `ruff`, `coverage` and Qt it already has (run a plain `uv sync` to refresh the `dev` group after `uv.lock` changes).

## Updates

How releases, numbering, and upgrades of the other parts work is in [versioning.md](versioning.md); this section is what the app does.

- **Check.** On a worker thread at app launch and every hour while open; the user can check manually. It checks the latest stable Release and asks the local Hub to check its checkout and enabled installed child repositories. An app run from source never offers installation.
- **Version.** The app reports the `batonworks` version it was built from (`importlib.metadata`; the spec bundles the metadata, and `build_desktop.py` checks the bundled metadata against `pyproject.toml`). `python -m batonworks.desktop --version` prints it. When more than one `batonworks` metadata folder is found, the highest version wins; the installer also deletes the previous `_internal` folder before copying, so an upgrade leaves no stale metadata.
- **Install.** The updater starts the Hub's scheduled task when needed. It stops the Hub, updates the enabled child checkouts and the Hub checkout concurrently, prepares dependencies, restarts and smoke-checks. Local edits, local-only commits, diverged branches, and branches without an upstream are skipped safely. The app installer runs last after SHA-256 verification, and only after a run the user started with **Update** or **Retry**; a startup, hourly, or manual check never installs the app or closes it.
- **Progress and retry.** A bounded sanitized status file under `%LOCALAPPDATA%\batonworks-status\update.json` lets the app show progress while the Hub restarts and after app restart. It contains component IDs, phases, timestamps, and error categories, never raw process output or credentials. Retry reruns failed components and dependent preparation/checks.
- **Trust.** The SHA-256 comes from the same Release, so it catches damage, not a changed Release; the installer is not code-signed (see [versioning.md](versioning.md#what-update-does)).

## Hub settings

The Hub and MCPs tabs call the Hub's settings API (`hub/admin/settings_api.py`, see [Architecture](#architecture)). The Hub then changes `config/private/hub.json` through `src/batonworks/hub/hub_settings.py`, the only writer of these values:

- **`servers.<id>.enabled`.** The MCPs tab lists the children found next to the Hub (`../<id>`) or listed in `hub.json`. It never offers a missing repository, which would stop the Hub from starting. A child whose private config still holds `<SET_BY_USER>` shows "needs credentials". Toggling a child saves `hub.json` and live-reloads that child (`HubRuntime.reload_server`, returning `reloaded` in the API response).
- **`servers.<id>.access`.** What the child may do: [Access switches](#access-switches).
- **Top-level `extensions`.** `["activity-ui"]` and/or `["bitnet"]` keep those extensions on for every start, logon starts included, until turned off. The service starts the union of this list and the one-shot `launch.json` that `batonctl ... -Ui` writes. `load_config` ignores the key.

Writes are atomic and keep every other key as it is. Only booleans, access group and environment names, and the extension list are written, so `hub.json` stays free of secrets. With `BATONWORKS_CONFIG` set, the file belongs to the user: the API refuses changes (409) and the Hub, MCPs, and Config tabs show the values read-only.

Restart and Stop disconnect AI clients for a moment, so they need a second click within `CONFIRM_MS` (4 s); the armed button turns `red` and reads `desktop.settings.confirm`.

### Access switches

Each row of the MCPs tab opens a panel with one line per access group of that child: Read, Read schema, Read data, Sync cache, Export files, Execute. The child declares its groups ([child-protocol.md → Access groups](child-protocol.md#access-groups)), so the app and the Hub hold no list per child, and a new child shows the right switches by itself.

- **Environments.** A group whose tools take an environment has a switch for DEV, STG and PROD; another group has one switch. A group the child lists as `unsupported` shows `desktop.settings.access.unsupported` and no switch.
- **Saved at once.** A click sends `POST /dashboard/api/settings/servers/{server_id}/access`. The Hub writes the value to `hub.json` and uses it from the next call, without a restart. When it cannot save, nothing changes: the switch goes back and the footer shows `desktop.error.settings`.
- **Defaults.** A switch the user never clicked is not in the file: every group is on, except Execute, which is off everywhere.

  ```json
  "mcp-sqlserver": { "enabled": true, "access": { "data": { "prod": false } } }
  ```

- **By hand.** An edit of `access` in the file is read at the next Hub start; a value of the wrong type is a config error, never "on".
- **Not connected.** The Hub knows the groups only from a connected child; until then the panel says `desktop.settings.access.notConnected`.
- **What it stops.** Every call that goes through the Hub: direct, in a batch, in a workflow, and by the agents of a run ([usage-policy.md → Access switches](usage-policy.md#access-switches)). It does not stop a client that connects to a child without the Hub, or a program on this PC that edits `hub.json`.

## Child config files

A child MCP can declare the settings it needs in `hub-requirements.json` in its own repository (format in [child-mcp-compatibility.md](child-mcp-compatibility.md#declaring-required-settings)). The app shows the result in two places:

- **Child MCPs card.** A child that started with a gap shows the warning tone and **Config incomplete**, unless the child's own `baton_health` reports the group as set from another source, such as its local files ([Reporting configuration sources](child-mcp-compatibility.md#reporting-configuration-sources)); then the row looks like any connected child. It still runs; its tools work from its own local files. Clicking that row opens Settings on the Config tab with the child's edit button focused.
- **Settings → Config.** Two rows for `projects.json` and `agents.json` (always shown), then one row per child with its state: **Ready** (also when the child reports a group as set from its own files), **Missing: <key paths>** (names only), **Ready. Restart the Hub to apply.** (the file is complete but the running Hub started with the gap), **No requirements declared**, or **Requirements file is invalid**, or **Cannot be checked here** (an enabled child with gaps in its Hub file that never reports through `config_status`: it keeps its values in its own files, which the Hub cannot read; while the Hub is stopped every child row says this). The tab notes that a value in a child's own files takes priority over its Hub file.

The edit button asks the Hub to create the child's private file from its template when it is missing (`POST /dashboard/api/settings/servers/{id}/config-file`), then opens that file in the default editor. The Hub returns only the path. The app never reads the file and never shows its path or values. `projects.json` and `agents.json` use `POST /dashboard/api/settings/files/{name}` the same way. While the Hub is stopped the buttons still work for a file that already exists (Setup creates them): the app takes the checkout folder from the `root` in the connection file and opens `config/private/<file>` itself; a file that does not exist yet says to start the Hub once, or run Setup. Child rows appear only once the Hub has been read in this session, since the app cannot list children itself. With `BATONWORKS_CONFIG` set, a running Hub's child buttons are disabled and the tooltip says why. A press that fails shows the reason on that row.

### BitNet install

The app never builds or downloads anything itself: it asks the Hub (`POST /dashboard/api/bitnet/install`) and shows the `bitnet` block of `/dashboard/api/status` (owned by [bitnet.md](bitnet.md#install-from-the-desktop-app)). The Hub tab's BitNet line is a tone icon, a caption, and at most one action:

| Hub reports | Glyph | Caption | Action |
|---|---|---|---|
| not installed | off icon | `desktop.bitnet.state.not_installed` | **Install BitNet** |
| install running | turning arc (`Spinner`, `SPINNER_MS`) | `desktop.bitnet.step.{prepare,runtime,model,extract}` with the percent | none |
| install failed | the error icon | `desktop.bitnet.error.<code>` | **Try again** |
| installed, BitNet saved on, not running in this Hub | the waiting icon | `desktop.bitnet.restartToConnect` | **Restart Hub** (no second click) |
| installed and running | the sidecar's tone | `desktop.bitnet.state.<state>` | none |

The On/Off switch shows only once BitNet is installed. While the install runs or BitNet starts, the app reads the Hub every `BUSY_POLL_INTERVAL_MS` (1 s) instead of every 5 s, so the percent and the dot move. A Hub older than this feature sends no install block; the line then shows only the sidecar state, as before.

The sign-in switches run on a worker thread. **Start Hub at sign-in** calls `GET|POST /dashboard/api/settings/autostart`; the Hub runs `batonctl autostart`, which owns the scheduled task. **Open this app at sign-in** is the `batonworks-status` value under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, written by the app (`desktop/system.py`) and by the installer; running from source the switch is disabled with `desktop.settings.hub.autostartAppSource`.

## AI agent accounts

A developer with several Claude Code or Codex accounts keeps one folder per account in their home, each signed in on its own: `.claude`, `.claude-work`, `.codex`, `.codex-work`, and so on. Claude Code reads its folder from `CLAUDE_CONFIG_DIR`, Codex from `CODEX_HOME`. The Accounts page replaces editing that by hand (`desktop/accounts.py`, `accounts_page.py`, `accounts_controller.py`).

- **Agents.** `accounts.AGENTS` lists them:

  | Agent | Folder | Sign-in file | Variable | VS Code setting |
  |---|---|---|---|---|
  | Claude Code | `.claude` | `.credentials.json` | `CLAUDE_CONFIG_DIR` | `claudeCode.environmentVariables` |
  | Codex | `.codex` | `auth.json` | `CODEX_HOME` | none: the Codex extension takes the user environment when VS Code starts |

- **Profiles.** A folder directly in the user's home named after the agent's folder (`.claude`), alone or followed by `-`, `_` or `.` and a suffix, is a profile when it holds the agent's sign-in file. The app checks only that the file exists; it never opens, reads, or copies it. The bare folder is named `default`, the others by their suffix (`.claude-acc2` → `acc2`). The card shows names only, never a path. ⟳ finds the profiles again; opening the card does too.
- **Targets.** Two switches choose what **Switch** changes, remembered in `desktop.json` (`account_targets`, both on by default):
  - **VS Code extension** (Claude Code only): the `CLAUDE_CONFIG_DIR` entry of `claudeCode.environmentVariables` in the VS Code user `settings.json` (`%APPDATA%\Code\User\settings.json`). The app edits that one value in place, so comments, order, and every other byte stay. It adds the entry, or the setting, when it is missing, and creates the file when there is none. The old file is kept beside it as `settings.json.batonworks.bak`, and the new one replaces it atomically. A file that is not JSON with comments, or a setting of another shape, is left unchanged and the card says so.
  - **New terminals:** the agent's user environment variable (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`) under `HKCU\Environment`, set to the profile's folder, or removed for `default` (the agent then uses its built-in folder, as when the variable was never set). The app then broadcasts `WM_SETTINGCHANGE`, so terminals opened afterwards see it.
- **What the card shows.** For each agent with at least one profile, a list of its profiles with the one in use selected, **Switch**, and a caption such as `VS Code: acc2 · Terminal: default (different profiles)`. A value that points at a folder that is not a profile shows as *another folder*. After a switch the note says what to do next: for Claude Code, open a new Claude tab or run **Reload Window** in VS Code; for Codex, restart VS Code; new terminals use the profile in both cases. A Codex caption shows only the terminal. A target that could not be written is named in a red note; the other target is still written.
- **Mini bar.** The `C: <profile>` button switches the Claude Code profile from a menu, with the same targets.
- **Threads.** Reading and switching run on a worker thread (`accounts` and `account_switched` queue kinds); the store touches only the user's machine, so the card never waits for the Hub. `StatusWindow` takes the store as `accounts_store`; without one (tests) the card shows no profile, and the screenshot mode passes fixed sample profiles.

## Chat

The page starts the agent's own command-line program, which signs in by itself; the app never opens a sign-in file and drops API keys from the program's environment, so an answer uses the user's own plan.

| | Claude Code | Codex | Antigravity |
|---|---|---|---|
| Program | the newest VS Code extension, else `claude` on `PATH` | the newest VS Code extension, else `codex` on `PATH` | `agy` on `PATH` |
| Models and efforts | the aliases `sonnet`, `haiku`, `opus`, `fable` | `codex debug models` | `agy models` |
| Limits used | sent with each answer | `codex app-server`, after each answer | `agy usage --json`, after each answer |

- **Agent, model, effort.** The agent stands at the top of the page; every signed-in profile is a choice. A chat stays with its agent and profile, because the agent holds the session, so another choice in a started chat starts a new one. The model and effort stand in the composer and may change with each question. The first effort (the fastest) is the default. The last choice is remembered in `desktop.json`.
- **One turn, one process.** The question goes in on stdin, never on the command line, and the next turn resumes the agent's session. **Stop** ends the program and all it started. A program that prints nothing for `IDLE_SECONDS` (300 s) is ended.
- **Only the Hub's tools.** The program runs without its own shell, file, browser and web tools, and with one MCP server: `scripts/start.ps1 -Bridge -ClientName "batonworks Chat"`. The page needs a running Hub that is as new as the app.
- **Plans.** The composer's last choice. With **Auto plan** the Hub accepts the agent's plan; with **Confirm plans** the agent asks the user to confirm each one. The app tells the Hub before every turn.
- **A new chat** (the + button or Ctrl+N) shows what the page is for, its keys, and three example questions. An example fills the composer; the user sends it.
- **Writes wait for the user.** The Hub refuses any tool that may write until the user has seen its tool, child, environment and arguments and pressed **Approve** ([Writes from the Chat page](usage-policy.md#writes-from-the-chat-page)). When nothing waits any more, the app tells the agent what was approved, and it repeats the call. The next question, in any chat, ends every older request and approval.
- **Answers are text from outside.** Markdown is shown without HTML; no image or file is loaded, and no link opens (its tooltip says where it leads). **Copy** under an answer copies its Markdown. One line over it names the tools the agent used, each once.
- **Usage.** The line under the composer shows the limits the agent reports and the tokens of this chat; each answer has its own tokens and time. An agent that reports no limits is shown as such, never estimated.
- **History.** Each chat is one file, encrypted for the Windows user (DPAPI), in `%LOCALAPPDATA%\batonworks-status\chats`. The history menu opens a chat, or deletes the open one or all of them, after a confirmation. A wide window lists the chats in the side rail too; a click, or Enter, opens one, but not while the agent works. The agent's program keeps its own copy of a session in its own folder, which the app never deletes. What the agent reads goes to its provider, as in an IDE.
- **The key.** Ctrl+Alt+B opens the page with the cursor in the composer, from the mini bar too, while the app runs. When another program holds the key, the page says so.

## Architecture

The app is a client of the shared HTTP service. **It imports nothing from `batonworks` outside `batonworks.desktop`** (`tests/desktop/test_desktop_client.py` checks every import), so the installed bundle holds only the app and Qt, and the app cannot reach a Hub module or file. Core modules never import it. The view uses Qt (`PySide6-Essentials`: QtCore, QtGui, QtWidgets only).

What the app may touch:

| Thing | How |
|---|---|
| Where the Hub listens | The connection file the Hub writes at every start (below). Read only. |
| Status, activity, settings, restart, stop | The Hub's HTTP API on `127.0.0.1`, with the admin token from the connection file. |
| Start Hub | `Start-ScheduledTask batonworks` (`system.start_hub`): the Hub's own task, exactly as at sign-in. A stopping Hub closes its port at once but its task runs on while it drains, and the task ignores a new run until then; so the start first waits up to `DRAIN_WAIT_SECONDS` for that instance to end. |
| Its sign-in entry, its remembered look | The user's Run key value `batonworks-status`, and `%APPDATA%\batonworks-status\desktop.json`. |
| AI agent accounts | The names of the agent profile folders in the user's home and the presence of their sign-in file (never its content); the `CLAUDE_CONFIG_DIR` entry in the VS Code user `settings.json` (plus its one backup); the `CLAUDE_CONFIG_DIR` and `CODEX_HOME` values under `HKCU\Environment`. See [AI agent accounts](#ai-agent-accounts). |
| The AI agents of the Chat page | Their own programs, started by `chat_runner.py` with the question on stdin; the working folder `chat-work` and the encrypted `chats` folder under `%LOCALAPPDATA%\batonworks-status`. See [Chat](#chat). |
| A newer version of itself | Only the installed app, only `https://api.github.com` and this repository's Releases on `https://github.com`, with a connection of its own that never carries the Hub's token (`update.py`, see [Updates](#updates)). The installer is kept in `%TEMP%\batonworks-status-update` until it has run. |

The **connection file** is `%LOCALAPPDATA%\batonworks\connection.json`: `{"version": 1, "url": "http://127.0.0.1:8765", "token": …, "root": …}`. The service writes it at every start (`service_config.write_connection_file`). Its `token` is the Hub's **admin token**, new at every start and stored nowhere else; the AI clients' token in `service.json` cannot reach the desktop API (see [security-and-logging.md](security-and-logging.md)). The file lives in the user's private app-data folder and is restricted to the user and SYSTEM. `BATONWORKS_CONNECTION_FILE` overrides the path; with `BATONWORKS_PRIVATE_DIR` set (tests) it is `connection.json` in that folder, so tests never replace the real one. Never open, print, or copy it.

| Module | Role |
|---|---|
| `desktop/processing.py` | Logic, no Qt. Validates the content-free processing SSE contract, opens the authenticated loopback stream, reconnects with bounded backoff, and forwards typed snapshots/events to the Qt queue. `ProcessingBoard` deduplicates by Hub stream ID and sequence and keeps three newest records in memory. |
| `desktop/usage.py` | Logic, no Qt. `stream_usage` (a worker thread) reads `GET /dashboard/api/activity/stream` with the bearer and forwards its snapshot and call events. It reconnects with a backoff from 1 to `STREAM_RETRY_MAX_SECONDS` (30 s). `UsageBoard` keeps the running calls and the last finished call per child; `usage()` gives a child's line and `client_usage()` the children each client uses. |
| `desktop/connection.py` | Reads the connection file: `hub_root` returns the checkout folder the Hub recorded (`system.local_private_file` uses it while the Hub is stopped; the Hub writes the root into the connection file at every start, so a stopped-Hub **Open** works only after the Hub has started once); `load_connection` accepts only a `127.0.0.1` URL and a token of at least 32 characters, and raises `ConnectionMissing` (shown as **Not installed**) otherwise. The token is never in an error or `repr`. |
| `desktop/hub_api.py` | `HubClient`: the Hub's settings API (`read_settings`, `set_activity_ui`, `set_bitnet`, `install_bitnet`, `set_server_enabled`, `set_access`, `prepare_child_config`, `prepare_private_file`, `read_hub_autostart`, `set_hub_autostart`), the update calls (`read_update`, `check_updates`, `start_update`, `retry_update`), and `control` (restart or stop). It holds the app's own `HubSettings` and `ServerSwitch` dataclasses. It also reads and decides approval gates (`read_gate_runs`, `read_gate_page`, `decide_gate`); the Hub's refusal arrives as a `GateError` with its plain sentence. Failures are `OSError` or `ValueError`. |
| `desktop/gates.py` | Logic, no Qt. The shape of the gate answers (`runs_from`, `page_from`), the request paths and body, `error_sentence`, and `GateReview`: the pages read so far, the digest rule, and the rule that approving needs the whole text. |
| `desktop/gate_dialog.py` | `GateDialog`, the review dialog: the text a page at a time, Approve and Reject with a confirmation step. It reaches the Hub only through two callbacks. |
| `desktop/gates_controller.py` | `GatesMixin`: the **Waiting for you** card, its read on the status poll (`refresh_gates`), the worker calls of the dialog, and the answers back on the Qt thread (`gate_*` queue kinds). |
| `desktop/system.py` | What the app does on Windows itself: `start_hub` (the Hub's scheduled task, no window), `local_private_file` (the path of an existing `config/private` file, for opening it while the Hub is stopped), and its own Run-key entry (`app_autostart`, `set_app_autostart`, only when frozen). |
| `desktop/status.py` | Logic, no Qt. It reads the URL and admin token from the connection file. It calls `GET /health`, then `GET /dashboard/api/status` with the bearer, and builds a `HubSnapshot`. Requests go only to the `127.0.0.1` URL in the connection file, bypass any configured proxy, and time out after 3 s. |
| `desktop/i18n.py` | `Translator`: text from the `desktop.*` keys (plus the shared `connection.*` and `clients.empty` keys) in `desktop/locales/<lang>.json`; `system_language` reads the Windows display language. |
| `desktop/theme.py` | Every design token: the `LIGHT` and `DARK` palettes, the `GLASS` values per theme, tone tokens, spacing, sizes, fonts, timings. `stylesheet(theme, glass)` builds the Qt stylesheet of the window and its frosted cards; `apply_fluent(look, accent)` themes the Fluent controls; `backdrop_tint(theme)` gives the acrylic tint. |
| `desktop/widgets.py` | `Card` (the frosted panel, styled by `QFrame#card`), `Row` (tone icon, name, detail), `Page` (a Settings tab, with segmented, switch, and slider rows; `switch_row`), `segments`, `PageSlider` (reports only the user's choices; the wheel scrolls the page), `set_switch` (a switch's value and enabled state), `ElidedLabel` and `show_elided` (one line cut to its width), `ConfirmButton` (two-step confirm), `button` (Fluent push button), `icon_button` (Fluent icon-only button, or a toggle), `label` (plain label with a role), `tone_pixmap` and `arc_pixmap` (the tone icons and the busy arc), `set_props` (dynamic properties), `borderless` (a Fluent text widget without the look of an input), and `dot_icon` (a dot, or the square of **Stop**). |
| `desktop/shell.py` | The frame of the window: `NavCard` (the side rail, with `RecentChats` on the Chat page), `ScrollPage` and `OverviewPage`, `fit_rect` (where the window opens, no screen needed), and `ShellMixin` (`show_page`, the breakpoints, what a narrow Chat page hides, full screen, shortcuts, the remembered place). |
| `desktop/mini.py` | `MiniBar`, the pinned one-line bar of compact mode: dots updated in place, drag to move (`startSystemMove`), and the `C: <profile>` account button with its menu. |
| `desktop/accounts.py` | Logic, no Qt. `Agent` (the agent table, `AGENTS`), `discover` (profiles by sign-in file presence), `name_for`, the in-place edit of JSON with comments (`parse_settings`, `write_vscode`, `read_vscode`), the user environment (`read_terminal`, `write_terminal`), and `AccountStore` (`read_states`, `switch`). |
| `desktop/accounts_page.py` | `AccountsPage`, the content of the AI accounts card: the two target switches, ⟳, one `AgentSection` per agent, and the note. `active_text` and `active_profile` build the caption and the profile in use. |
| `desktop/accounts_controller.py` | `AccountsMixin`: the worker read and switch, the remembered targets, and the mini bar button. |
| `desktop/chat_agents.py` | Logic, no Qt. `available` (each installed agent, once per signed-in profile), `read_models` (models and efforts), `other_servers` (what Antigravity must not use), `read_limits`, and the environment an agent runs in. |
| `desktop/chat_runner.py` | Logic, no Qt. The command line, stdin and working folder of each agent, `PARSERS` (each agent's JSON lines as `Event`s; an unknown line gives none), and `TurnProcess` (run, stop, idle limit). |
| `desktop/chat_store.py` | Logic, no Qt. `Conversation`, `Message`, and `ChatStore`, the encrypted history. |
| `desktop/chat_view.py` | Logic, no Qt. `ChatView` (what the page shows but the messages), `ChatActions` (what the user can do on it), and the texts of the limits and counts. |
| `desktop/chat_page.py` | `ChatPage`: the header (agent, new chat, history), the transcript, `ApprovalPanel`, the composer, and the usage line. It shows a `ChatView` and reports through `ChatActions`. |
| `desktop/chat_transcript.py` | `Transcript`: the messages as one document, so a selection can span them, and a streaming answer replaces only itself. It gives Markdown the app's look, draws the panels under questions and code, and runs the page's own links (**Copy**, the examples). |
| `desktop/chat_composer.py` | `Composer`, the page's one input: `QuestionBox` (grows with its text), the model, effort and plan choices (`Picker`, a flat drop-down), **Send** and **Stop**. |
| `desktop/chat_controller.py` | `ChatMixin`: the chat's state, the worker calls (`chat_*` queue kinds), and `ChatService`, the parts of the machine that tests replace. |
| `desktop/hotkey.py` | `Hotkey`: Ctrl+Alt+B through `win32.register_chat_hotkey` and a Qt native event filter. |
| `desktop/settings.py` | `SettingsPanel`, the Settings card (title, tab row, one visible page, restart notice), and `AppearancePage`. Pages report choices through callbacks and show the current ones through `sync`; `StatusWindow` applies and saves them. |
| `desktop/hub_page.py` | `HubPage` (Hub control, Track AI clients, BitNet switch, the two sign-in switches) and `ChildrenPage` (one On/Off row per child, which opens its `AccessPanel`). Both show `desktop.settings.needsHub` while the Hub is not running. |
| `desktop/access_panel.py` | `AccessPanel`: the access switches of one child, rebuilt only when its groups change. |
| `desktop/config_page.py` | `ConfigPage`, the Config tab: one row per child with its requirements state and the edit button. `config_status` maps a child's settings to a tone and a locale key. |
| `desktop/update.py` | Logic, no Qt. `check_latest` (one request to the latest Release; any failure is `None`), `download_verified` (the SHA-256 is compared before anything runs), `launch_update` (the hidden PowerShell that waits, installs silently, and reopens the app), `install`, and the `Updater` the window takes (a fake in tests). |
| `desktop/update_card.py` | `UpdateCard`: the update card on the Overview page, with its note line (version in use, progress, or the one fixed failure sentence). |
| `desktop/win32.py` | Windows integration, each with a harmless fallback: the window style (title bar theme, rounded corners, acrylic accent), the single-instance mutex, the AppUserModelID shared with the installed shortcut (`set_app_id`), the Windows app theme, screen capture, and the environment broadcast (`broadcast_environment_change`). |
| `desktop/prefs.py` | Load and save the remembered choices in `%APPDATA%\batonworks-status\desktop.json`: `theme`, `language`, `glass` (bool), `glass_style` (`frosted` or `clear`), `card_opacity` (0–100), `tint` (0–90), `compact` (bool), `compact_pos` (two ints), `window_rect` (x, y, width, height of the full window without its frame), `maximized` (bool), `account_targets` (a list drawn from `vscode` and `terminal`), and `chat` (the Chat page's last `agent`, `model`, `effort` and `mode`). One rule per key; unknown keys and invalid or out-of-range values are dropped. |
| `desktop/screenshot.py` | The `--screenshot` review mode: sample snapshots and capture (the composed screen on Windows, `QWidget.grab` elsewhere). |
| `desktop/app.py` | `StatusWindow(QWidget)`, the window: it assembles the mixins below, the layout, the Hub control buttons (`start_hub`, `restart_hub`, `stop_hub`), and the module helpers (`HUB`, `control_hub`, `autostart_state`, `set_autostart`) that tests patch. `application()` creates the `QApplication`. |
| `desktop/appearance.py` | `AppearanceMixin`: theme, accent, language, and the flush of saved preferences. |
| `desktop/actions.py` | `ActionsMixin`: the Settings and configuration actions (tracking, BitNet, child switches, the child's config file), each run off the Qt thread. |
| `desktop/polling.py` | `PollingMixin`: the poll timer, the results queue, and the pace of polls. |
| `desktop/live_feeds.py` | `LiveFeedsMixin`: starts and stops the usage and processing streams with the window. |
| `desktop/render.py` | `RenderMixin`: the render pipeline. A section draws only when its data changed (`NOT_DRAWN` marks a section never drawn). |
| `desktop/update_controller.py` | `UpdateMixin`: the update flow (check, download, install, retry, release notes). |
| `desktop/stream.py` | `StreamController`: the one reconnect loop with backoff for the usage and processing streams, plus `parse_sse`. |
| `desktop/constants.py` | Names shared with the installer and the build (`APP_NAME`, `EXE_NAME`, ...), and the view constants `NOT_DRAWN`, `CAPTURE_POSITION`, `START_TIMEOUT_KEY`, `STICKY_ERROR_KEYS`. |
| `desktop/cli.py` | The command line: `parse_args`, `run_screenshots` (the `--screenshot` mode), `appearance_from`, and `main`. The package entry points (`python -m batonworks.desktop` and `packaging/desktop/entry.py`) start it. |
| Hub side: `hub/admin/settings_api.py`, `hub/admin/api.py`, `hub/admin/update_api.py` | Admin-bearer local routes (see [reference.md](reference.md#http-routes)): settings (`GET /dashboard/api/settings`, `POST …/settings/tracking`, `POST …/settings/bitnet`, `POST …/settings/servers/{id}` with live reload, `POST …/settings/servers/{id}/access`, `POST …/settings/servers/{id}/config-file`, `POST …/settings/files/{name}`, `GET|POST …/settings/autostart`), security pins (`POST …/security/pins/accept`), and update coordination (`GET …/update`, `POST …/update/{check,retry}`, `POST …/update`). File and `batonctl` work runs in `asyncio.to_thread`. |

Data flow: every `POLL_INTERVAL_MS` (5 s), a `QTimer` starts a daemon thread that runs `fetch_snapshot`. That function never raises: each failure maps to a Hub state. The thread puts the result on a queue. A second `QTimer` drains the queue on the Qt thread every `QUEUE_CHECK_MS` (200 ms) and renders. The settings calls and sign-in switches also run on daemon threads (`StatusWindow.run_worker`) and report back through the same queue. So do Start, Restart, and Stop: the window shows the expected state at once, and a failed call (`control_failed`) drops it, shows `desktop.error.controlUnavailable`, and polls again. A start or restart that has not brought the Hub up within `START_GRACE_SECONDS` shows `desktop.error.startTimeout`. Both errors (`STICKY_ERROR_KEYS`) stay in the footer while the Hub is stopped, until it runs or another command is sent. When the Hub starts running while a settings tab is open, the tab loads its settings. Each poll that finds the Hub running also starts one more worker read of the approval gates (`refresh_gates`), answered as a `gate_runs` queue entry; a store without gate support, an old Hub, or a failed read shows no gates.

While the Hub runs with the activity UI, one more daemon thread listens to the activity stream (Server-Sent Events).
- It puts each message on the same queue, tagged with a generation number.
- When the Hub stops, the mode turns fast, or the window closes, the app sets the thread's stop event and bumps the generation, so messages already queued are dropped.
- The stream sends a keep-alive every 15 s, so the thread notices a stop request within that time. A read timeout of `STREAM_READ_TIMEOUT_SECONDS` (40 s) detects a dead connection.

The BitNet processing reader is a separate daemon thread, started whenever the running Hub reports BitNet enabled, including when Track AI clients is off. It reads `GET /dashboard/api/bitnet/processing/stream` using the admin bearer and the existing loopback-only opener. A snapshot (also used for resync) replaces the board; event messages append in sequence order. Unknown or malformed records are ignored. Reconnect waits grow from 1 to `STREAM_RETRY_MAX_SECONDS`; HTTP 401/404 quietly clears the log once per unavailable stretch and retries with the same bounded backoff, so a restarted or upgraded Hub can recover without a footer error.

The processing reader sends typed records through the existing queue. Only its current generation may update the board on the Qt thread. Disabling BitNet, removing its status row, stopping/restarting the Hub, and closing the app cancel the generation and clear the board. A new Hub stream ID resets the sequence. No processing history is written to disk, Activity UI, or the footer.

### Incremental rendering

`render()` splits the window into sections: texts, Hub row, children, gates, usage, clients, client usage, update, actions, mini bar, settings, accounts, the three Chat sections, and icon. The children and clients sections rebuild rows only when the child states or the client list change; the usage and client usage sections only set text on the existing rows. Each section has a key built from the data it shows, and a section is redrawn only when its key changed. A poll that reports the same state therefore changes only the footer time. Never rebuild rows or reset the icon on every poll: that made the first version flicker.

Only the mini bar uses `QLayout.SetFixedSize`; the full window keeps the size the user gave it. A resize cuts long text again and moves cards only when it crosses a breakpoint. A theme switch applies one new stylesheet, and the Fluent theme when it changes, then redraws each section once (tone icons, taskbar icon); it never rebuilds widgets.

### Glass

On Windows, `win32.style_window` styles the native window in three steps:
1. a dark or light title bar (`DWMWA_USE_IMMERSIVE_DARK_MODE`);
2. rounded corners (`DWMWA_WINDOW_CORNER_PREFERENCE`);
3. the acrylic accent (`SetWindowCompositionAttribute`, `ACCENT_ENABLE_ACRYLICBLURBEHIND`), tinted with the theme's `canvas` color at `GLASS[theme]["tint_alpha"]`.

The window has `WA_TranslucentBackground`, and with glass the stylesheet leaves the window background transparent. Cards are the theme's `surface` at `card_alpha`, with a light edge (`GLASS[theme]["border"]`). The blurred desktop shows through every card, and Qt draws text with correct alpha, so text stays crisp.

Two things keep the window readable while the glass is off. `WA_TranslucentBackground` also turns on `WA_NoSystemBackground`, so the window turns that one off again: otherwise nobody paints its `canvas`, and it is black. And a page (`ScrollPage`) makes only itself transparent: a rule for every `QWidget` in it, as in qfluentwidgets' `enableTransparentBackground`, would take the fill of its cards, with and without glass.

**Contrast.** Every caption must reach 4.5:1 on the card over the worst-case desktop, white or black, in both themes, so the defaults are tuned for it. The light `muted` color is `#3e454e` (it was `#6b7788`). The dark card default alpha is 0.82 (it was 0.45). Measured on the default card and tint, light `muted` gives 9.60:1 on white and 4.51:1 on black, dark `muted` gives 4.61:1 on white and 6.48:1 on black, and `ink` passes everywhere.

**Why not the documented backdrop.** A spike compared it with the accent above. `DWMWA_SYSTEMBACKDROP_TYPE` (acrylic) looked right only while the window was active: once another window took focus, Windows replaced the blur with a flat gray fallback. A status window spends most of its time inactive. The accent policy stays blurred in both states, so the app uses it, although the API is undocumented. If a Windows update breaks it, `set_acrylic` returns False and the app falls back to the opaque design below.

**Two glass styles.** Settings → Appearance → Glass style:
- **Frosted** (`frosted`, the default) uses `ACCENT_ENABLE_ACRYLICBLURBEHIND` (4). Windows adds a luminosity and noise layer, so text reads well over any background.
- **Clear** (`clear`) uses `ACCENT_ENABLE_BLURBEHIND` (3): a light blur without that layer, so the desktop shows through much more. With Card opacity at 0 % the cards are only their edge.

  Text stays fully opaque, but over a busy, bright background it is harder to read. That is the user's trade-off, and Frosted remains the default.

The tint slider applies to both styles.

**Without glass.** While the user has it off, or where the acrylic accent is unavailable (it failed, other systems, the offscreen test platform), `glass` is False: the window background is the opaque `canvas` color, and cards are opaque `surface` with a `line` edge.

The title bar stays native (theme-colored, not blurred), for moving the window, the taskbar, and Alt+Tab.

## Window and pages

One page shows at a time, at every size; the Hub state and the navigation always show, and so does the footer, except on a narrow Chat page.

| Window width | Layout |
|---|---|
| below `WIDE_WIDTH` (640 px) | One column. The Hub card has icon buttons for the pages and the mini bar. |
| from 640 px | A side rail (`RAIL_WIDTH` 208 px) with the Hub card, the named pages, the recent chats (on the Chat page, from `RECENT_CHATS_HEIGHT` 480 px of height), **Mini bar**, **Full screen**, and the footer; the page beside it. |
| from `TWO_COLUMN_WIDTH` (1008 px) | The same, with the Overview in two columns. |

- **Pages.** Overview (Child MCPs, Waiting for you, AI clients, Updates), Chat, AI accounts, Settings. Ctrl+1 to Ctrl+4 open them. Each scrolls on its own and keeps its place; Chat fills the page, and only its messages scroll. Accounts and Settings are forms of at most `FORM_WIDTH` (640 px).
- **Narrow Chat page.** Its messages need the height, so in one column the page hides the footer card and the Hub's mode while the Hub runs and nothing went wrong. Both are back as soon as the Hub is not running or an action failed (`ShellMixin._fit_frame`).
- **Size.** The smallest window is 400 x 420; a first start opens 1040 x 680 in the middle of the screen, or less on a smaller one. The place, the size and the maximized state are remembered; full screen is not. A place on a screen that is gone opens on one that exists (`shell.fit_rect`).
- **Keyboard.** Every action works from the keyboard. A row that opens something (a child with an incomplete config) is reached with Tab, runs with Enter or Space, and shows a focus ring.
- **Wheel.** Over a slider the wheel scrolls the page; it never changes the value.

## Design keywords

These are the rules for every UI change in the app. A change that breaks one updates this section first.

- **Calm, glanceable.** The state is readable in one second. Color signals state only and is never decoration. A connected child shows no state word (the green dot and the count say it); every other child state keeps its word.
- **Four status tones.** Every state maps to exactly one tone. Do not add a tone without updating this list, `status.TONES`, `theme.TONE_TOKENS`, and `widgets.TONE_ICONS` (or `tone_pixmap` for `off`).

  | Tone | Color token | Icon | Meaning |
  |---|---|---|---|
  | `ok` | `green` | Fluent success (`InfoBarIcon.SUCCESS`) | Working |
  | `wait` | `amber` | Fluent warning (`InfoBarIcon.WARNING`), or a turning arc while busy | In progress, or checking |
  | `off` | `muted` | Outlined ring, painted in the muted color | Turned off or not set up, not a failure |
  | `error` | `red` | Fluent error (`InfoBarIcon.ERROR`) | Needs attention |

- **Shape + color + text.** A tone always comes with its icon and a state word, so it stays readable without color vision; each tone has its own shape. Icons sit in a fixed-width column (`GLYPH_COLUMN_WIDTH`, 16 px), so names line up whatever the icon. Each status icon has an accessible name equal to its state word (`Row.show_state` sets it), so a screen reader names it.
- **Status icon.** The window and taskbar icon is a dot in the Hub's tone, so the state is visible while the window is in the background. It changes only when the tone changes.
- **Frosted glass.** The window holds rounded cards (`CARD_RADIUS` 8). Cards are translucent `surface` (`GLASS[theme]["card_alpha"]`) with a light 1 px edge, over the blur of whatever is behind the window (Frosted or Clear style). Text and icons are always fully opaque. The glass stays at every size, maximized and full screen included. The native title bar stays.
- **Cards carry all content.** Every label, button, and note sits inside a card; the space between cards is pure glass. Every card title uses the section role, and a list card's heading has a count on the right: `2/4` connected children, or the number of live clients.
- **Two themes, one token set.** `LIGHT` and `DARK` use the same token names, with dark surfaces and brighter tone colors. Each theme has its own `GLASS` defaults: the light theme uses a lighter tint and a white edge, the dark theme a deeper tint, a faint edge, and a card default of 0.82 alpha (see [Glass](#glass)). The user's opacity and tint (`theme.Appearance`) override them; `None` means the theme default, so switching themes keeps each theme's tuning until the user moves a slider. Colors reach widgets only through `theme.stylesheet` (the `role` and `tone` properties) and the Fluent theme (`theme.apply_fluent`); code never sets a color on a widget, except the painted tone icons, which take the palette of the current theme.
- **Spacing scale.** 4 / 8 / 12 / 16 px (`SPACE_XS` … `SPACE_L`), in Qt device-independent pixels (Qt scales them with the screen). Cards are separated by `SPACE_M` (12 px). No other spacing values.
- **Typography.** `Segoe UI Variable Text` (then `Segoe UI`) on Windows, the Qt default elsewhere, in four styles set by the stylesheet roles: headline 12 semibold (the Hub state), section heading 9 bold (every card title uses it), body 10, caption 9 in `muted`. Labels stay plain `QLabel`s: Fluent's label classes restyle on every role change, which made the window several times slower. Fluent's own type is used by its controls only.
- **Accent.** Primary buttons and switches use the Windows accent (the Qt palette's accent) when white text on it reads at 3:1 or better; otherwise `blue`, so a pale accent never makes a button label unreadable.
- **One primary action.** The main view shows **Start Hub** as its primary button while the Hub is stopped. While the Hub runs, **Update** becomes primary only when an update is offered and ready; otherwise there is no main action. The Settings card's **Restart Hub** and the other buttons are plain Fluent `PushButton`s. A button that cannot act is disabled, not hidden, unless another button takes its place (**Retry** for **Update**, and **Start Hub** goes while the Hub runs). Icon-only buttons are Fluent tool buttons, each with a tooltip and the same accessible name in the current language.
- **Responsive controls.** Fluent controls have hover, pressed, and disabled states, and a pointing-hand cursor. A Fluent button is as wide as its label needs, so a row of buttons must leave room for the longest label in both languages (a test checks the update card).
- **Elided text.** A line that may be long is cut with "…" to the room its row or card has (`widgets.show_elided`). `Row` cuts the state word and the detail to the width they share (`Row.room`), and `ElidedLabel` fills its line. Both cut again on every resize, so a wider window shows the whole text; the tooltip holds the full text while it is cut.
- **Accounts page.** A page of its own, not a fifth Settings tab: five tabs do not fit the tab row of a narrow window. Its profile list is a Fluent `ComboBox` beside a plain **Switch** button; the targets are `Page.switch_row` switches.
- **Chat page.** It looks and works like the chat of a code editor, and exactly one thing on it looks like an input.
  - The card is solid `canvas` (`QFrame#card[solid="true"]`) whatever the glass is, because it is read, not glanced at. On it, a question stands on `line`; code, the composer, and a write that waits stand on `surface`. Text and links reach 4.5:1 on what they stand on, in both themes.
  - The composer is the only widget with an edge: `muted` at `INPUT_EDGE_ALPHA` (3:1), and `blue` while the question has the focus. The conversation and the arguments of a write have none (`widgets.borderless`); a drop-down shows a fill under the mouse and an edge with Tab.
  - The page is one centered column of at most `READING_WIDTH` (720 px). A question starts `QUESTION_INDENT` (48 px) further right, the answer is plain text under it, and no label names the speaker.
  - What is secondary is a caption: the tools over an answer, its tokens and time under it, and the limits.
  - **Send** is the page's primary button, and **Approve** that of a write that waits. **Send** is disabled without a question, and **Stop** takes its place while the agent works.
- **Settings page.** One card on a page of its own, never a second window; the overview is hidden while it shows.
  - The title is on the first line and the tab row (Appearance | Hub | MCPs | Config) on the second, from the left edge, because four tabs do not fit beside the title in a narrow window. One tab shows at a time, so the card stays short.
  - Each row is a caption on the left and a control on the right. Theme, language, glass, glass style, and the tabs are a Fluent `SegmentedWidget` (one segment per value; its route key is `str(value)`; the selected one has Fluent's indicator). The four on/off choices (Track AI clients, BitNet, Start Hub at sign-in, Open this app at sign-in) and each child MCP's on/off row are Fluent `SwitchButton`s made by `Page.switch_row`, with the On/Off text from `desktop.settings.on` and `off`; `widgets.set_switch` shows the value, and an unknown value (the Hub is not running) shows off and disabled. Amounts are Fluent sliders with their value in percent.
  - A control that cannot act is disabled: the sliders while glass is off, glass where it is unavailable (with a caption), values still loading (with `desktop.settings.loading`), and every Hub setting with `BATONWORKS_CONFIG` set.
  - Appearance changes apply live; a save follows `PREFS_SAVE_DELAY_MS` after the last change, or on close. Hub settings are saved at once. A child switch and an access switch also apply at once; tracking and BitNet apply at the next Hub start. The card offers a restart only for a change the running Hub did not apply.
- **Confirm before disconnecting clients.** Restart and Stop need a second click within `CONFIRM_MS`; the armed button is `red`. BitNet's **Restart Hub** and **Update** also restart the Hub, without a second click.
- **Bilingual by data.** Every visible string, tooltip included, comes from a locale key. The only text glyph is the usage arrow (`↳`) in `theme.py`; every other symbol is an icon. The language codes (`EN`, `VI`) are text.
- **Never block, never leak.** Network work runs off the Qt thread. The app shows only state names and client names; never the token, private paths, or raw error text. A failed action shows one fixed sentence in the footer.
- **Mini bar.** Compact mode is one rounded card with no title bar, always on top, and dragged by its body.
  - While the Hub runs, left to right: one dot per child in its tone (a filled `blue` dot while an AI client calls it), the `ok/total` count, `desktop.mini.clients` with the activity UI, the account button, and the button that opens the full window (an icon of its own, not the full screen one). There is no separate Hub dot, so the number of dots always matches the count.
  - While the Hub is not running, the bar shows the Hub's tone dot and its state word (e.g. the `wait` icon and `Starting…`) instead of child dots.
  - Names and details are in tooltips (`desktop.mini.dot`), never on the bar.
  - Dots are updated in place and rebuilt only when the children change.
  - Switching modes recreates the native window, so the style is applied again.
- **Child usage line.** A short, caption-size line under the child's name, `↳ {clients} · {when}`, indented past the icon column. It exists only while there is usage: an idle child is a single row, so the list keeps an even rhythm.
  - It is `blue` (`role="live"`) with `desktop.usage.now` while calls run, then `muted` with "just now" / "N min ago" for `RECENT_SECONDS` (2 min). Whole minutes keep the text from changing more than once a minute.
  - Several clients merge as `Codex ×2, Antigravity`.
  - The tool name is not on the line; the tooltip (`desktop.usage.detail`) carries it when all running calls use one tool.
  - The line stays 2 minutes after the last call, so the window grows once per burst of calls and shrinks once after it, not on every call.
- **Client usage detail.** An AI client row's right-hand detail names the children that client uses: `blue` while it calls them, `muted` for 2 minutes after, then back to its usual detail. One board feeds both cards, so they always agree.
- **Update card.** One card on the Overview, always there so the user can check for updates (the mini bar never shows it). The card title is UPDATES (`desktop.update.title`; its Vietnamese value is in `desktop/locales/vi.json`) in the section role. The version line below it is body text and names the version; a caption says which one is in use. **Update** becomes the primary when the Hub is running and the update is ready (see One primary action above). **Update** is disabled while a check, a download or an update runs; a failing child does not block it. **Retry** takes its place while a component is failed. A run that ends with failed components says that some items need attention, in the caption style. A failed install of the app shows one fixed sentence in `red` and enables the button again. No version string, path, or error text from GitHub is shown.
- **Steady.** A refresh that finds nothing new must not move, resize, or redraw anything except the footer time (see [Incremental rendering](#incremental-rendering)). Only new usage or processing rows may change a card's height.

## States

| `hub` | Tone | Text key | What the user does |
|---|---|---|---|
| `running` | `ok` | `desktop.hub.running`; the mode caption (`desktop.mode.fast` or `desktop.mode.activityUi`) is a line of its own | Nothing. |
| `starting` | `wait` | `desktop.hub.starting` | Wait. Shown for up to `START_GRACE_SECONDS` (120 s) after Start Hub while `/health` does not answer yet. |
| `stopped` | `error` | `desktop.hub.stopped` | Press Start Hub, or run `batonctl status`. |
| `not_installed` | `off` | `desktop.hub.notInstalled` | There is no valid connection file: the Hub never started for this user. Run `batonctl install`. |
| `unauthorized` | `error` | `desktop.hub.unauthorized` | The Hub refused the token (HTTP 401): run `batonctl restart`. |

Before the first poll the Hub row shows `desktop.checking` in the `wait` tone. While the Hub runs, the mode (`desktop.mode.*`) is a `muted` caption on its own line under the state word; the Hub row shows only the state word.

| Child state (from `runtime.child_states()`) | Tone | Text key |
|---|---|---|
| `connected` | `ok` | `connection.connected` |
| `connecting`, `reconnecting` | `wait` | `connection.connecting`, `connection.reconnecting` |
| `disabled` | `off` | `connection.disabled` |
| `credentials required`, `unavailable`, any other reason | `error` | `connection.credentialsRequired`, `connection.unavailable`, or the reason as reported |
| `connected`, but started with a required setting empty (`config_incomplete`) | `wait` | `connection.configIncomplete`, in place of the state word; the whole row is a button that opens the Config tab for that child |

Under the children, one **BitNet** row has its own dot and is not counted in `ok/total`. It is green only when llama-server answers `/health`; a Hub too old to report BitNet shows no row.

| BitNet state (`status.bitnet.state`) | Tone | Detail |
|---|---|---|
| `ready` | `ok` | none |
| `installing` | `wait`, turning | the download percent, else `desktop.bitnet.state.installing` |
| `starting`, `restarting` | `wait` | `desktop.bitnet.state.<state>` |
| `unavailable` | `error` | `desktop.bitnet.state.unavailable` |
| `not_installed`, `off`, `stopped`, or installed but switched off | `off` | `desktop.bitnet.state.<state>` or `desktop.bitnet.state.off` |

### BitNet processing log

Directly beneath the BitNet status row, `ProcessingLog` shows at most three newest-first rows. Each line derives its operation, outcome, and optional source from locale keys, with optional configured server/tool IDs. It never displays prompts, arguments, results, model output, client labels, or exception text. Long lines elide and retain the safe localized line in a tooltip.

Native `QPropertyAnimation` moves retained rows downward within the panel over `SPINNER_MS`. Native `QGraphicsOpacityEffect` renders the newest row at full opacity and the next two at 65% and 40%. Row heights follow the current font, spacing follows the existing theme tokens, and each theme supplies its caption color. Empty history occupies no space. A burst redraws only this panel, preserving child usage rows, the BitNet ready dot, and mini-bar state. Language changes re-render the stored event codes; compact mode hides the panel with its containing card.

### Child usage line

| Board state for the child | Line | Role |
|---|---|---|
| Calls running | `↳ Codex · using now`, or `↳ Codex ×2, Antigravity · using now`; tooltip `Codex · query_logs · using now` | `live` (`blue`) |
| Last call finished less than 2 min ago | `↳ Codex · just now` / `↳ Codex · 1 min ago` | `caption` (`muted`) |
| Otherwise, or fast mode | no line, no space | |

The AI CLIENT card reads the same board (`client_usage`): a client with running calls shows those children in `blue`; otherwise children it used in the last 2 minutes show in `muted`. Without either, the row keeps its usual detail (empty for a live client, `clients.recent` for a recent one).

The board comes from the stream:
- The first message is a snapshot: running calls with their client (`active_call_details[].client`), and the last call (`last_client`, `last_tool`, `last_at`).
- Then each `started` event adds a call, and each `succeeded` / `failed` / `interrupted` event ends it.
- A resync snapshot rebuilds the board.

Only server IDs, tool names, client labels, and times are used; never arguments or results.

AI clients: live clients come first, one row each in the `ok` tone, with `×N` for several connections of one client. Clients active in the last 30 minutes without a live connection follow in the `off` tone with `clients.recent`. The count is the number of live clients. In fast mode the card shows `desktop.clients.hint`, which points to Settings → Hub → Track AI clients. With the activity UI and no clients it shows `clients.empty`. While the Hub is not running, both list cards show `desktop.waitingForHub`.

## Locale keys

The app's own keys:
- `desktop.settings.{open,title,theme,themeLight,themeDark,language,glass,glassStyle,frosted,clear,on,off,cardOpacity,tint,reset,glassUnavailable}`
- `desktop.nav.{overview,waiting,chat,accounts,miniBar}`, `desktop.fullScreen.{on,off}`
- `desktop.compact.{on,off}`, `desktop.mini.{clients,dot,account,accountTip}`
- `desktop.section.accounts`, `desktop.accounts.{intro,open,refresh,switch,other,unreadable,unavailable,mismatch,empty,noTargets,failed}`, `desktop.accounts.target.{vscode,terminal}`, `desktop.accounts.active.{vscode,terminal}`, `desktop.accounts.switched.{claude,codex}`, `desktop.accounts.error.{read,switch}`
- `desktop.chat.{open,conversation,recent,ask,send,stop,new,history,delete,clear,agentTip,model,effort,mode,working,note,used,copy,copied,stopped,timedOut,failed,approved,noAgents,agentMissing,hubStopped,hotkeyTaken}`
- `desktop.chat.welcome`, `desktop.chat.welcome.{tools,keys}`, `desktop.chat.example.{data,code,ticket}`, `desktop.chat.mode.{auto,plan}`
- `desktop.chat.history.empty`, `desktop.chat.delete.{text,yes,no}`, `desktop.chat.limits.{used,none,noneTip,reset}`, `desktop.chat.approval.title`, `desktop.chat.error.{hub,start,save,delete,agents,models,approvals,decided}`
- `desktop.settings.{confirm,pending,restartNow,loading,needsHub}`, `desktop.settings.tab.{appearance,hub,mcps,config}`
- `desktop.settings.config.{ready,readyRestart,missing,none,invalid,open,opened,note,cannotCheck,stopped,childPriority,projectsFile,agentsFile}`, `desktop.settings.config.disabled.readOnly`
- `desktop.error.configOpen.{hub,editor,stopped}`, `connection.configIncomplete`
- `desktop.settings.hub.{control,start,restart,stop,tracking,trackingHint,autostartHub,autostartApp,autostartAppSource}`
- `desktop.settings.mcps.{empty,readOnly,credentials}`
- `desktop.section.{children,clients}`
- `desktop.approvals.{approve,reject}`
- `desktop.section.gates`, `desktop.gates.{review,line,next,loading,more,end,back,changed,done,close}`
- `desktop.gates.name.{plan,diff}`, `desktop.gates.confirm.{approve,reject}`, `desktop.gates.consequence.{approvePlan,approveDiff,reject}`, `desktop.gates.error.{page,decision}`
- `desktop.checking`, `desktop.refresh`
- `desktop.hub.{running,starting,stopped,notInstalled,unauthorized}`
- `desktop.mode.{fast,activityUi}`
- `desktop.waitingForHub`, `desktop.children.empty`, `desktop.clients.hint`
- `desktop.button.startHub`
- `desktop.updated`
- `desktop.update.{title,available,current,hubOnly,check,checking,running,hubNotRunning,retry,button,whatsNew,downloading,installing,failed,needsAttention,summary}`
- `desktop.update.state.{checking,available,updating,complete,skipped,failed}`
- `desktop.update.phase.{check,fetch,pull,stopHub,restart,smoke,current}`
- `desktop.update.error.{gitUnavailable,gitFailed,repoMissing,worktreeDirty,upstreamMissing,branchAheadOrDiverged,hubStopFailed,hubStartFailed,hubUpdateFailed,healthCheckFailed,processStartFailed,configUnavailable,timeout,unknown}`
- `desktop.error.{controlUnavailable,startTimeout,settings,autostart}`
- `desktop.settings.hub.{bitnet,bitnetHint}`
- `desktop.bitnet.{name,install,retry,restart,restartToConnect}`
- `desktop.bitnet.step.{prepare,runtime,model,extract}`
- `desktop.bitnet.error.{platform,cpu,disk,network,release,checksum,extract,cancelled,unexpected,request}`
- `desktop.bitnet.state.{not_installed,off,installing,starting,ready,restarting,unavailable,stopped}`
- `desktop.settings.access.{read,schema,data,sync,export,execute,unsupported,notConnected,show,hide}`
- `desktop.usage.{line,detail,now,justNow,minutesAgo}`
- `desktop.processing.{line,sourceLine}`
- `desktop.processing.operation.{plan,child_call,condense}`
- `desktop.processing.state.{started,succeeded,failed,fallback}`
- `desktop.processing.source.{bitnet,rules,child,cache,fallback,local}`

It also uses the desktop locale's `connection.*`, `clients.empty`, and `clients.recent`.

Rules:
- Add a key to `en.json` and `vi.json` in the same change, and remove keys the app no longer uses.
- The language segment shows codes (`EN`, `VI`) rather than language names, so `en.json` never needs Vietnamese text.
- Text in code, tests, and this doc stays English. The only Vietnamese in the repository is the values in `vi.json`.

## Screenshot review

```powershell
uv run python -m batonworks.desktop --screenshot <folder> [--states running,ui,starting,stopped,not_installed,unauthorized,update,settings,settings-hub,settings-mcps,settings-config,accounts,chat,chat-busy,chat-approval,chat-new,compact] [--lang en,vi] [--theme light,dark] [--size narrow,medium,wide]
```

The command opens the window on top of other windows and renders fixed sample data for each listed state, language, theme, and size (`screenshot.SIZES`: one per layout). The `settings`, `settings-hub`, `settings-mcps`, and `settings-config` states are the running sample with that Settings tab open, filled with sample Hub settings. The `update` state is the running sample with a newer version offered. The update sample offers `screenshot.SAMPLE_RELEASE` (0.5.1) over `SAMPLE_CURRENT` (0.5.0), so it is a real newer version. The `accounts` state is the running sample with the AI accounts page open on sample profiles (`screenshot.SampleAccounts`, which never reads or writes the machine). The `chat` states show sample chats (`screenshot.SampleChat`, which starts no program): an answer, the agent at work (`chat-busy`), a write that waits (`chat-approval`), and a new chat (`chat-new`). The `compact` state is the `ui` sample as the mini bar, with the sample `C: acc2` button. It saves `<state>-<language>-<theme>-<size>.png` for each combination, prints the paths, and exits.

- It never reads or changes the live Hub, `hub.json`, the sign-in tasks, or the agent accounts, so a review never restarts or switches anything.
- Every list defaults to all values.
- If `uv run` fails with `os error 32` on `batonworks-service.exe`, the environment needs a sync while the Hub runs. Run `batonctl install` once (it stops the Hub, syncs, and restarts it), or add `--no-sync` to `uv run`.
- On Windows the capture reads the screen as DWM composes it, so the images include the real blur. Elsewhere the window renders itself, without a backdrop.
- Keep the screenshot folder outside the repository, or in an ignored folder.
- The single-instance rule does not apply to this mode.

## Testing and review checklist

`tests/desktop/test_desktop.py` covers the logic, without Qt and with a mocked opener, browser, launcher, DWM, and `kernel32`:

- **Snapshot mapping:** every Hub state, the child tones, client merging, and malformed status fields.
- **Theme:**
  - `theme.LIGHT` and `theme.DARK` share identical token names and contrast targets;
  - the stylesheet is frosted only with glass;
  - the tint and `rgba` helpers.
- **Language:** the default choice, placeholders, and that every key the app uses exists in both locales.
- **Remembered choices:** the round trip of every key, invalid or out-of-range values and unknown keys dropped, broken or unwritable files ignored.
- **Appearance:** the user's opacity and tint in the stylesheet and the backdrop tint, the theme defaults, glass off giving the opaque stylesheet, and glass off sending `ACCENT_DISABLED`.
- **Windows integration:** the mutex; the title bar, corner, and acrylic calls and their fallback; the app theme; a real screen capture (Windows only).
- **`control`** (Hub side): the `launch_batonctl` and `run_batonctl` arguments, failures and timeouts as `OSError`, and the autostart JSON (the Hub's task only).

`tests/desktop/test_desktop_accounts.py` covers the account logic offline, with a temporary home, a temporary `settings.json`, a fake registry, and a fake broadcast: profile names and discovery, the scanner, every in-place edit and refusal, the backup, the BOM, the user variable set and removed, and a switch where one target fails. `tests/desktop/test_desktop_accounts_page.py` covers the page, its button, the remembered targets, compact mode, and the mini bar menu.

`tests/desktop/test_desktop_chat.py` covers the chat logic without Qt (agents, commands, each agent's stream, stop and time limit, encrypted history), and `test_desktop_chat_page.py` the page with a fake agent and Hub: asking, stopping, every failure, approvals, history and the recent chats, the composer, the look of an answer, the Tab order, what a narrow page hides, and the key.

`tests/desktop/test_desktop_window_status.py`, `test_desktop_settings_panel.py`, `test_desktop_update_window.py`, `test_desktop_screenshot.py`, and `test_desktop_cli.py` cover the window (their shared Qt setup is in `tests/helpers/window.py`) on Qt's `offscreen` platform (`QT_QPA_PLATFORM=offscreen`), so no window opens and the tests run on every OS, CI included:

- rows and counts, tone properties, and the primary buttons;
- starting/stopped transitions and footer errors;
- the buttons, the Settings page, and its controls:
  - the theme and language segments;
  - the glass switch, and the colors that are drawn on every page with and without glass;
  - the sliders: a live restyle, and one save after a delay or on close;
  - controls disabled when glass is unavailable;
  - reset;
  - compact mode (flags, the mini bar dots and counts, live dots, tooltips, saving, restoring on a visible screen, dragging), the Clear glass style, and the hidden word for connected children;
  - the tabs, the Hub tab (tracking, the confirmed restart and stop, sign-in switches, no app switch from source), the MCPs tab, the read-only state, settings hidden while the Hub is stopped and loaded once it runs, a failed start, and errors in the footer;
  - the default actions: Start through the task, Restart and Stop through the API, and the combined sign-in state;
- a theme switch that restyles without rebuilding;
- the glass stylesheet and the icon;
- polling on a worker thread with bounded waits, and that an unchanged poll redraws nothing;
- screenshot mode, the command line, and `main`.

`tests/desktop/test_desktop_shell.py` covers the pages, the breakpoints, the shortcuts, full screen, and the remembered place, on any screen layout (`fit_rect`).

The tests skip with a reason only if Qt cannot load; the CI Linux job installs the system libraries Qt needs.

`tests/desktop/test_desktop_usage.py` covers the SSE parser, the usage board (running and recent calls, merging, expiry, minute steps, snapshots, bad events), opening the stream with the bearer without showing it, and the worker's forwarding, backoff, and stop. `tests/desktop/test_desktop_window_status.py` also covers the usage lines and the client details: live updates without rebuilding rows, a hidden line giving its space back, the stream following the mode, stale messages dropped, and closing.

`tests/desktop/test_desktop_processing.py` covers typed snapshot/event/resync parsing, malformed and unknown records, content-bearing field projection, stream/sequence deduplication, restart, stop, authenticated loopback opening, bounded reconnect, and quiet older-Hub behavior. Window tests cover placement, newest-three order and opacity, locale changes, compact mode, unchanged child rows, tracking independence, generation cancellation, disable/restart/close, and clearing a missing route without a footer error.

`tests/desktop/test_desktop_client.py` covers the client side: bad connection files (never showing the token), `HubClient` calls with the bearer and their failures, `start_hub`, the Run-key entry, `set_app_id`, and **the import boundary** (no `batonworks` module outside `desktop`).

`tests/hub/test_settings_api.py` covers the Hub's settings API: the payload, the bearer requirement, changes, bad bodies, unknown children, a custom config, unreadable settings, and the Hub's sign-in task. `tests/hub/test_service_config.py` covers the connection file: written once, read back by the app, its path overrides, and the service logging only the error type.

`tests/hub/test_hub_settings.py` covers the `hub.json` writes: kept keys, a missing file, refused children, the saved mode, credentials, the read-only explicit config, and failed writes.

`tests/desktop/test_desktop_access.py` covers the access switches in the window, and `tests/hub/test_access_runtime.py` the Hub's gate behind them.

`tests/repo/test_bootstrap_scripts.py` covers:
- that `batonctl install` registers no task for the app, and `batonctl app` opens the installed exe or else runs from source;
- `batonctl autostart`, which switches only the Hub's logon trigger and is kept by `batonctl install`;
- that an environment sync stops a copy run from this checkout first and reopens it afterwards;
- the packaging: the spec's relative paths and locales, the per-user installer and its sign-in cleanup, the build script's commands and icon, and that `build/` and `dist/` are ignored.

Before you finish a change to the app:

1. Run `uv run python scripts/package_qc.py`. It covers English-only text, functions of at most 50 lines, and a test for every module.
2. Make sure the code uses no color, size, or spacing literal outside `theme.py`, and no visible string outside the locales.
3. Run the screenshot review for every state, both languages, both themes, and the three sizes. Check each image for alignment, clipping, contrast, and exactly one primary button. Put a colorful window behind the capture spot to judge the glass.
4. Run the real app (`uv run python -m batonworks.desktop`) for a minute against the running Hub. Check that it stays still between polls, and that it stays frosted while another window has focus.
5. When the change touches the app's files, its imports, or `packaging/desktop/`, build and install the installer (see [Build the installer](#build-the-installer)) and open the installed app once.
6. Update this doc when you add a state, key, tone, token, or action.
