# Feature Specification: Switch AI agent accounts from batonworks Status

**Feature Branch**: `feat/017-agent-account-switch` (spec folder `017-agent-account-switch`)
**Created**: `2026-12-22`
**Status**: `Implemented`
**Author**: Claude (agent), for the batonworks maintainer
**Input**: Maintainer request of 2026-12-22: "I have several Claude Code accounts, and to switch the account used by the Claude Code extension in VS Code I edit its config by hand. I want a tab dedicated to AI agent accounts, Claude first and Codex next, so that I switch with one action in the UI." The maintainer chose: profiles found automatically, switching for the VS Code extension and for terminals, and a quick switch in the mini bar.

## 1. Executive Summary & Problem Statement

A developer who owns several Claude Code (or Codex) accounts keeps one configuration folder per account in their home folder (for example `.claude` and `.claude-acc2`), each signed in to a different account. Claude Code picks its folder from `CLAUDE_CONFIG_DIR` (Codex from `CODEX_HOME`). To change account today the developer opens the VS Code user `settings.json`, edits the `CLAUDE_CONFIG_DIR` entry of `claudeCode.environmentVariables` by hand, and does the same in their shell environment for the terminal. It is slow, error-prone (a broken JSON file), and easy to leave the extension and the terminal on different accounts.

This feature adds an **AI accounts** card to the batonworks Status app, opened by its own 👤 button. It lists the account profiles it finds, shows which one the VS Code extension and new terminals use, and switches both with one click. The mini bar shows the active Claude profile and switches it from a menu. Claude Code is supported first; Codex uses the same model.

## Clarifications

### Session 2026-12-22

The maintainer asked for an autonomous run without stops, so open questions were answered with the recommended option and recorded here.

- Q: How are profiles found? → A: A folder directly in the user's home whose name starts with the agent's folder name (`.claude`, `.codex`) and that holds the agent's sign-in file (`.credentials.json`, `auth.json`) is a profile. The app checks that the file exists and never opens it.
- Q: What is a profile's display name? → A: The folder name without the agent prefix and its separator: `.claude` → `default`, `.claude-acc2` → `acc2`.
- Q: Which targets does a switch change? → A: Two, each chosen by a checkbox in the tab and remembered: **VS Code** (the user `settings.json` of VS Code stable) and **Terminal** (the Windows user environment variable, read by terminals opened afterwards).
- Q: What does the terminal target do for the `default` profile? → A: It removes the variable, so the agent falls back to its built-in default, which is how a terminal behaves when it was never set.
- Q: Codex in VS Code? → A: The Codex extension has no setting for environment variables, so Codex supports only the Terminal target; the tab says that VS Code must be restarted to pick the new value up.
- Q: Does a switch need the Hub? → A: No. The switch is local to the user's machine and works while the Hub is stopped.
- Q: Does the app restart VS Code or running agents? → A: No. It tells the user to open a new Claude tab or run Reload Window, and that new terminals use the new account.
- Q (found by the screenshot review in P2): a fifth Settings tab does not fit the 320 px tab row in English or Vietnamese. Where does the account UI go? → A: A dedicated **AI accounts** card, opened by a 👤 button in the Hub card beside ⚙. It is still a place dedicated to accounts, one click away, and it does not need the Settings card. "The tab" in the requirements below means this card.

## 2. User Scenarios & Workflows

### User Story 1 - Switch the Claude account for VS Code and terminals (Priority: P1)

The developer clicks 👤 in the Hub card, sees `default` marked as active, picks `acc2`, and clicks **Switch**. The app updates both targets and says to open a new Claude tab (or Reload Window) and new terminals.

**Acceptance Scenarios**:

1. **Given** profiles `default` and `acc2` and VS Code on `default`, **When** the user switches to `acc2` with both targets on, **Then** VS Code `settings.json` names the `acc2` folder in its `CLAUDE_CONFIG_DIR` entry, the user variable `CLAUDE_CONFIG_DIR` names it, and the tab marks `acc2` active.
2. **Given** a `settings.json` with comments and other settings, **When** a switch writes it, **Then** only the `CLAUDE_CONFIG_DIR` value changes, the rest of the file stays byte for byte, and a backup of the previous file exists.
3. **Given** a `settings.json` without `claudeCode.environmentVariables`, **When** the user switches, **Then** the setting is added with one `CLAUDE_CONFIG_DIR` entry.
4. **Given** a switch back to `default`, **When** the Terminal target is on, **Then** the user variable is removed.

### User Story 2 - Quick switch from the mini bar (Priority: P2)

With the app shrunk to the mini bar, the developer sees `C: acc2`, clicks it, picks `default` from the menu, and the switch happens with the targets chosen in the tab.

**Acceptance Scenarios**:

1. **Given** the mini bar and two profiles, **When** the user picks another profile in the menu, **Then** the same switch as in the tab runs and the label shows the new profile.
2. **Given** no profile found, **Then** the mini bar shows no account label.

### User Story 3 - Codex accounts (Priority: P3)

The developer keeps `.codex` and `.codex-work`. The Accounts tab shows a Codex section; switching sets or removes the user variable `CODEX_HOME`.

**Acceptance Scenarios**:

1. **Given** two Codex profiles, **When** the user switches to `work`, **Then** the user variable `CODEX_HOME` names the `.codex-work` folder and the tab notes that VS Code must be restarted.
2. **Given** no Codex profile, **Then** the tab shows no Codex section.

### Edge cases

- `settings.json` is missing: a VS Code switch creates it with the one setting.
- `settings.json` is not valid JSON with comments, or the setting has an unexpected shape: the switch writes nothing to that file, reports `VS Code settings could not be read`, and still applies the other target.
- VS Code and the terminal use different profiles: the tab shows both and marks the mismatch.
- The active folder is not one of the found profiles (deleted, or set by hand elsewhere): the tab shows `other`.
- A write fails (file locked, no permission): the tab reports which target failed; nothing is half-written.

## 3. Functional Requirements

- **FR-01:** The app MUST find the profiles of each supported agent as the folders directly in the user's home whose name is the agent folder name, or that name followed by `-`, `_` or `.` and a suffix, and that contain the agent's sign-in file. It MUST NOT open, read or copy that file.
- **FR-02:** The app MUST name a profile by its folder suffix, and the bare agent folder `default`.
- **FR-03:** The app MUST show, for each agent with at least one profile, the profiles, the profile used by VS Code (Claude only) and the profile used by new terminals, and mark a mismatch.
- **FR-04:** A switch MUST change only the targets the user turned on. The choice of targets MUST be remembered in the app's preferences.
- **FR-05:** The VS Code target MUST set the agent's variable entry in `claudeCode.environmentVariables` of the VS Code user `settings.json`, keep every other byte of the file, add the setting or the entry when missing, write atomically, and keep one backup of the previous file beside it.
- **FR-06:** When the VS Code file cannot be understood, the switch MUST NOT write it and MUST report the failure.
- **FR-07:** The Terminal target MUST set the agent's variable in the Windows user environment to the profile folder, or remove it for `default`, and notify running programs that the environment changed.
- **FR-08:** After a switch the app MUST say what the user does next: a new agent tab or Reload Window in VS Code (Claude), a restart of VS Code (Codex), and new terminals.
- **FR-09:** The mini bar MUST show the active Claude profile and switch it from a menu with the remembered targets.
- **FR-10:** The tab MUST offer a refresh that finds the profiles again.
- **FR-11:** Switches and file work MUST run off the UI thread.
- **FR-12:** Every UI string MUST come from the locale files, in English and Vietnamese.

## 4. Non-Functional Requirements & Constraints

- **Security & Privacy:** The app never opens a sign-in file, never shows a full path or the username (only profile names), and never logs a path or a value. The only files it writes are the VS Code user `settings.json` (and its one backup) and its own preferences; the only registry value it writes is the agent's variable under `HKCU\Environment`.
- **Architecture:** The feature lives in `src/batonworks/desktop/`, imports nothing from `batonworks` outside `desktop`, and does not need the Hub.
- **Performance:** Finding profiles lists one folder (the home) and checks one file per candidate; it takes well under 100 ms and runs on a worker thread.
- **Compatibility:** Windows 10 1809 or later (the app's own bound), VS Code stable user settings. Off Windows the Terminal target is reported unavailable.
- **Code standards:** functions at most 50 lines, English only, offline tests for success and failure paths, docs updated in the same change.

## 5. Non-Goals (Out of Scope)

- Signing in, signing out, or creating a profile folder; the user does that with the agent itself.
- VS Code Insiders, VSCodium, workspace or VS Code profile settings.
- Restarting VS Code, a running agent, or an open terminal.
- Agents other than Claude Code and Codex.
- Any Hub, child MCP or HTTP API change.

## 6. Acceptance Criteria

- [x] AC-1: Profiles are found by folder name and sign-in file presence; a folder without the file and a plain file are ignored; no test or code path opens the sign-in file (FR-01, FR-02).
- [x] AC-2: A VS Code switch changes only the variable's value in a file with comments and trailing commas, adds the setting or entry when missing, creates a missing file, keeps a backup, and refuses an unexpected shape without writing (FR-05, FR-06).
- [x] AC-3: A Terminal switch sets the user variable, removes it for `default`, and broadcasts the change; off Windows it reports unavailable (FR-07).
- [x] AC-4: The AI accounts card (👤) shows profiles, active profile per target and a mismatch, switches with the chosen targets, remembers them, refreshes, and shows the next-step note (FR-03, FR-04, FR-08, FR-10).
- [x] AC-5: The mini bar shows `C: <profile>` and switches from its menu (FR-09).
- [x] AC-6: Codex profiles appear in their own section and switch through `CODEX_HOME` with the Terminal target only (User Story 3).
- [x] AC-7: `package_qc.py` and `smoke.py` pass; `docs/desktop-app.md` and `AGENTS.md` describe the tab and the files it writes; locale files hold every new string in EN and VI. (`smoke.py`: every child passes except `mcp-sqlserver` stg and prod, whose upstream connection times out on this machine; that is the environment, not this feature.)
