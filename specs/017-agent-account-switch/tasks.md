# Tasks: Switch AI agent accounts from batonworks Status

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md) · **Branch**: `feat/017-agent-account-switch`

`[T]` marks a test written first; it must fail before the code task that follows it. Every code phase ends with the same gate tasks:

- **G1**: `uv run python scripts/run_tests.py --changed` passes.
- **G1b**: `uv run python scripts/health_check.py` passes (no stall).
- **G2**: `/ponytail-review` of the phase diff, with valid findings fixed.
- **G3**: `uv run python scripts/package_qc.py` and `uv run python scripts/smoke.py` pass, then a local commit.

While the shared service runs, use `uv run --no-sync`.

## Phase P0 - Spec Kit files

- [x] T001 `specs/017-agent-account-switch/spec.md`, `plan.md`, `tasks.md`; `.specify/feature.json` points at the folder.
- [x] T002 Commit `docs(specs): P0 agent account switch spec, plan and tasks`.

## Phase P1 - Find and switch Claude Code profiles (AC-1, AC-2, AC-3)

- [x] T010 [T] `tests/desktop/test_desktop_accounts.py` (new). Cases:
  - `profile_name` and `discover`: a bare folder, a suffix, a folder without the marker, a plain file, sorting.
  - `name_for`: unset, a known path in a different letter case, an unknown path.
  - The scanner: comments, escapes, an unterminated string.
  - `write_vscode`: replace a value; keep comments and every other byte; trailing commas; a missing entry; a missing setting; an empty root; a missing file; a BOM; the backup; refusing an unexpected shape with the file left unchanged.
  - Terminal: set, delete for `default`, delete when already absent, broadcast called, off Windows.
  - `AccountStore.switch`: both targets; one target failing while the other is written; an unknown profile.
- [x] T011 `src/batonworks/desktop/accounts.py` (new): `Agent`, `Profile`, `AgentState`, `SwitchResult`, `CLAUDE`, `AGENTS`, discovery, the scanner, the VS Code edit, the terminal target, `AccountStore`.
- [x] T012 `src/batonworks/desktop/win32.py`: `broadcast_environment_change()`, plus its test in the same test file.
- [x] T013 G1 · T014 G1b · T015 G2 · T016 G3 commit `feat(desktop): find and switch Claude Code profiles`.
- [x] T017 (found at G3) `scripts/smoke.py` read `tool.inputSchema`, which the MCP SDK names `input_schema`, so every child showed as not connected; it also counted routes skipped during the BCP probe (`protocol pending`) as missing tools. Fixed with tests in `fix(smoke): read the SDK tool schema and ignore the BCP pending moment`; master then fixed the same in `5bc08cd` (both schema names, the skip ignored only once the child was accepted, and the Hub waits for startup probes), so the merge keeps master's version.

## Phase P2 - AI accounts card and mini bar (AC-4, AC-5, AC-7)

- [x] T020 [T] `tests/desktop/test_desktop_accounts_page.py` (new). Cases:
  - The page lists profiles, marks the active one, and shows a mismatch.
  - Switch, the target switches and refresh report through the callbacks; `sync` reports nothing back.
  - The empty state.
  - The window: opening the tab reads the store on a worker; a switch updates the states and the note; a failed target shows its message; the targets are saved in prefs.
  - The mini bar shows `C: <name>`, its menu switches, and it hides without profiles.
- [x] T021 `src/batonworks/desktop/prefs.py`: the `account_targets` rule; `appearance.flush_prefs` saves it; `cli.main` passes it to the window.
- [x] T022 `src/batonworks/desktop/accounts_page.py` (new), shown in its own AI accounts card behind a 👤 button (a fifth Settings tab did not fit, T028).
- [x] T023 `src/batonworks/desktop/accounts_controller.py` (new): `AccountsMixin`. Wire it in `app.py` (the `accounts_store` argument, the state, building the page, starting the read at `start`), `polling.py` (the queue kinds), `render.py` (the `accounts` section) and `actions.load_tab`.
- [x] T024 `src/batonworks/desktop/mini.py`: the account button and menu.
- [x] T025 `src/batonworks/desktop/screenshot.py`: `SampleAccounts` and the `accounts` state; update `test_desktop_screenshot.py`.
- [x] T026 `locales/en.json` and `locales/vi.json`: every new key in both.
- [x] T027 Docs: `docs/desktop-app.md` (the AI accounts card, the mini bar button, the files and registry value written, the scope sentence, the Accounts card design note), `docs/manual-setup.md` (the 👤 card), `AGENTS.md` (Private files rows for VS Code `settings.json` and the agent profile folders).
- [x] T028 Screenshot review: `uv run python -m batonworks.desktop --screenshot <scratch> --states accounts,compact` in EN/VI and light/dark. The fifth tab was cut in both languages, so the UI moved to a card.
- [x] T029 G1 · T030 G1b · T031 G2 · T032 G3 commit `feat(desktop): AI accounts card and mini bar account switch`.

## Phase P3 - Codex (AC-6)

- [x] T040 [T] Tests: Codex profiles are found by `auth.json`; a switch writes only the Terminal target even when VS Code is chosen; the page hides the VS Code part and shows the restart note.
- [x] T041 `accounts.py`: `CODEX` in `AGENTS`; `accounts_page.py`: the caption and note for an agent without a VS Code target.
- [x] T042 Docs: `docs/desktop-app.md` Codex lines.
- [x] T043 G1 · T044 G1b · T045 G2 · T046 G3 commit `feat(desktop): switch Codex profiles`.

## Phase P4 - Converge and ship

- [x] T050 `/speckit-converge`: every FR and AC is met; mark the ACs in `spec.md` and the tasks here.
- [ ] T051 Push `feat/017-agent-account-switch`, open a PR to `master`, wait for CI, then merge (the maintainer's instruction of 2026-12-22). Do not raise the version.

## Convergence (2026-12-22)

Every FR-01 to FR-12, every edge case, and AC-1 to AC-7 are met in code and covered by `tests/desktop/test_desktop_accounts.py` and `tests/desktop/test_desktop_accounts_page.py`. Drift recorded in the spec: the account UI is a card behind a 👤 button, not a fifth Settings tab (it did not fit). The only scope outside the spec was the `smoke.py` fix (T017), now replaced by master's own fix. `package_qc.py` passes (2593 tests, coverage 94 %, health 10/10). **Converged & Ready to Ship.**
