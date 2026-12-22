# Implementation Plan: Switch AI agent accounts from batonworks Status

**Spec**: [spec.md](spec.md) · **Branch**: `feat/017-agent-account-switch`

## Summary

A new pure module `desktop/accounts.py` finds agent profiles in the user's home, reads which profile the VS Code user settings and the Windows user environment name, and switches them. A JSON-with-comments scanner edits only the one string value in `settings.json` (or inserts the setting), so every other byte stays. A new **AI accounts** card opened by a 👤 button in the Hub card (`desktop/accounts_page.py`; a fifth Settings tab did not fit, see the spec's clarifications) and a mini bar button use it through `StatusWindow`, with the file and registry work on worker threads. Claude Code ships first (P1 logic, P2 UI); Codex is one more `Agent` entry with the Terminal target only (P3).

## Technical context

- Python 3.12, PySide6 + PySide6-Fluent-Widgets (already the app's stack), `winreg` and `ctypes` (stdlib, Windows only).
- No new dependency. No Hub, child or HTTP API change.
- Tests offline: a temporary home and `settings.json`, a fake registry object, a fake broadcast.

## Plan check (AGENTS.md)

| Rule | How this plan keeps it |
|---|---|
| Module boundaries | Everything lives in `src/batonworks/desktop/`; `accounts.py` imports only the standard library and `desktop.win32`. |
| Functions ≤ 50 lines | The scanner, the edit finder, the inserters and the registry calls are separate small functions. |
| English only, locales | Every UI string is a key in `locales/en.json` and `locales/vi.json`, added together. |
| Unit tests | `tests/desktop/test_desktop_accounts.py` (logic) and `tests/desktop/test_desktop_accounts_page.py` (tab, mini bar, window wiring) cover success and failure paths. |
| No blocking on the UI thread | Reads and switches go through `ActionsMixin._run` (worker thread, results through the queue). |
| Tunables | None: the agent table is static data, the chosen targets are a user preference in `desktop.json`. |
| Privacy | The sign-in file is only `is_file()`-checked; the UI shows profile names, never paths; nothing is logged. |
| Docs with code | `docs/desktop-app.md` (tab, mini bar, files written), `docs/manual-setup.md` (tab count), `AGENTS.md` (private files table). |

## Design

### Data (P1) — `desktop/accounts.py`

```python
@dataclass(frozen=True)
class Agent:
    id: str               # "claude" | "codex"
    title: str            # "Claude Code" | "Codex" (product names, not translated)
    folder: str           # ".claude" | ".codex"
    marker: str           # ".credentials.json" | "auth.json"
    env_var: str          # "CLAUDE_CONFIG_DIR" | "CODEX_HOME"
    vscode_key: str | None  # "claudeCode.environmentVariables" | None

@dataclass(frozen=True)
class Profile:
    name: str             # "default" | suffix
    path: Path

@dataclass(frozen=True)
class AgentState:
    agent: Agent
    profiles: tuple[Profile, ...]
    vscode: str | None    # profile name, "other", or None when the target does not apply or cannot be read
    terminal: str | None  # profile name, "other", or None off Windows
    vscode_error: bool
```

- `profile_name(agent, folder_name)` returns `default` for the bare folder and the suffix for `<folder>[-_.]<suffix>`, else None.
- `discover(agent, home)` returns the sorted profiles whose folder holds the marker (`is_file()` only).
- `name_for(profiles, value)` turns a path value into a profile name: unset → `default`, a known path (compared with `os.path.normcase(os.path.normpath)`) → its name, anything else → `other`.

### VS Code target (P1)

- `vscode_settings_path()` returns `%APPDATA%/Code/User/settings.json`.
- `_scan(text)` tokenizes JSON with comments into `(kind, start, end)` tokens (`{ } [ ] : ,`, `s` string, `v` other literal), skipping whitespace and `//` and `/* */` comments. An unterminated string or comment raises `ValueError`.
- `_strict(text, tokens)` rebuilds strict JSON from the tokens without trailing commas, and is used to validate and to read.
- `_locate(tokens, key, env_var)` finds the root object, the setting's array, and the entry whose `name` is the variable. It returns the span of its `value` string, or an insertion point for a missing entry or setting. An unexpected shape (root not an object, setting not an array of flat objects, an entry without a string `value`) raises `ValueError`.
- `write_vscode(agent, path, target)`:
  1. Read the bytes and keep any UTF-8 BOM.
  2. Replace the value span with `json.dumps(str(target))`, or insert `{ "name": ..., "value": ... }` into the array, or insert the whole setting into the root object, handling trailing commas and empty containers.
  3. A missing or empty file becomes a new object holding the setting.
  4. Check that the result parses, copy the old file to `settings.json.batonworks.bak`, and write a temp file then `os.replace`.

### Terminal target (P1)

- `read_terminal(agent, registry)` reads `HKCU\Environment\<env_var>`. A missing value means unset.
- `write_terminal(agent, value, registry, broadcast)` sets the value as `REG_SZ`, or deletes it when `value` is None (the `default` profile), then calls `broadcast()`.
- `win32.broadcast_environment_change(user32=None)` sends `SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment", SMTO_ABORTIFHUNG, 5000)` and returns False when it is not available.
- Off Windows the registry import fails, reads return None, and a write raises `OSError`.

### Store (P1)

`AccountStore(home=None, settings_path=None, registry=None, broadcast=None, agents=AGENTS)`:

- `read_states() -> tuple[AgentState, ...]` covers only agents with at least one profile.
- `switch(agent_id, profile_name, targets) -> SwitchResult(states, failed)`. `failed` lists the targets that could not be written (`vscode`, `terminal`). Targets an agent does not support are skipped. A target that fails does not stop the other one.

### UI (P2)

- A 👤 `icon_button` in the Hub card toggles `accounts_card` (a `Card` with the section title and the page), like ⚙ toggles Settings. Compact mode hides it and the full window restores it. The screenshot states gain `accounts`.
- `accounts_page.AccountsPage(on_switch, on_targets, on_refresh)`:
  - Two switch rows (**VS Code**, **Terminal**) and a refresh icon button.
  - One section per agent, rebuilt only when the set of agents changes. Each section has a title, a `ComboBox` of profiles, a **Switch** button, and a caption: `VS Code: acc2 · Terminal: default`, plus a mismatch note when the two differ.
  - A note at the bottom shows the next step or a failure.
  - `sync(states, targets, busy, feedback)` draws without reporting changes back.
- `accounts_controller.AccountsMixin` on `StatusWindow`:
  - Holds the state: `account_states`, `account_targets` (from prefs), `account_busy`, `account_feedback`.
  - `load_accounts()` runs at `start()`, when the tab opens, and on refresh.
  - `switch_account(agent_id, name)` runs the switch on a worker.
  - `set_account_targets(...)` saves the targets through `flush_prefs`.
  - Two queue kinds: `accounts` and `account_switched`.
  - A render section `accounts` syncs the page and the mini bar.
- `prefs._RULES` gains `account_targets`, a list drawn from `("vscode", "terminal")`. The default is both.
- `MiniBar` gains a `TransparentPushButton` that shows `C: <name>` for Claude when a profile exists. It opens a `RoundMenu` of profiles, and the chosen profile calls `switch_account`.
- `StatusWindow(..., accounts_store=AccountStore())` is injectable. The screenshot mode passes a sample store that never touches the machine.

### Codex (P3)

- `CODEX = Agent("codex", "Codex", ".codex", "auth.json", "CODEX_HOME", None)` is added to `AGENTS`.
- The page shows the VS Code part of the caption only when `vscode_key` is set. The Codex next-step note says to restart VS Code.

## Phases

| Phase | Scope | Commit |
|---|---|---|
| P0 | Spec Kit files | `docs(specs): P0 agent account switch spec, plan and tasks` |
| P1 | `accounts.py`, `win32.broadcast_environment_change`, tests | `feat(desktop): find and switch Claude Code profiles` |
| P2 | Accounts tab, mini bar, prefs, screenshot state, locales, docs | `feat(desktop): Accounts tab and mini bar account switch` |
| P3 | Codex agent, tests, docs | `feat(desktop): switch Codex profiles` |

Each code phase ends with these gates:

- G1: changed tests;
- G1b: `scripts/health_check.py`;
- G2: `/ponytail-review`;
- G3: `package_qc.py` and `smoke.py`, then the commit.

## Risks

- **VS Code rewrites `settings.json` while the app writes it.** The atomic replace keeps the file whole. The last writer wins, as with a hand edit.
- **The Claude extension may keep the old environment in an open session.** The note tells the user to open a new Claude tab or run Reload Window.
- **A fifth tab may not fit the 320 px row in Vietnamese.** The screenshot review confirmed that it did not fit in either language, so the UI became a card with its own button.
