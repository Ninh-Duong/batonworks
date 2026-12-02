# Quickstart: Verify Setup Reliability & Runtime Hardening

**Date**: `2026-12-02` | **Spec**: [spec.md](spec.md)

## 1. Automated gates (every phase)

```powershell
uv run python scripts/package_qc.py
uv run python scripts/smoke.py
```

While the shared service runs, use `uv run --no-sync ...` instead of stopping it.

Desktop installer (phases touching packaging or dependency groups):

```powershell
uv run --isolated --group build python scripts/build_desktop.py
```

## 2. Clean-machine run (US1, US2, US3)

1. Enable Windows Sandbox (or use a new local Windows account without Git, uv or Python).
2. Copy a ZIP of the repository into the sandbox and extract it to a folder whose path has a space and a non-ASCII character (for example a Vietnamese folder name with diacritics, plus `\mcp hub`, under the sandbox user's profile).
3. Double-click `Setup.cmd`.
4. Check:
   - The first line prints the log path.
   - Step 2 finishes without closing the status app.
   - During step 3, a new line or a `... still working` line appears at least every 20 seconds.
   - The summary table and "What to do now" list appear; the window waits for a key.
   - `config\private\mcps\*.json`, `config\private\projects.json`, `config\private\agents.json` exist with every template key.
   - `.venv` has no `pytest`, `ruff`, `coverage` or `PySide6` folders under `Lib\site-packages`.
5. Put a dummy value into `config\private\projects.json`, run `Setup.cmd` again, and confirm the file is unchanged (compare `Get-FileHash` before and after from your own terminal).

## 3. Failure scenarios (US1, US3)

| Scenario | How | Expected |
|---|---|---|
| No network | Disconnect the sandbox network before step 3 | `FAILED`, `Why: No internet connection…`, `Next:`, log path; no stack trace |
| Missing winget | Run in an image without App Installer | Step 1 stops with the `no_winget` message |
| Old uv on PATH | Put an old `uv.exe` first on PATH | Log shows the pinned uv being downloaded and used |
| Files locked | Start an AI client using the Hub, run `hubctl install` | `files_locked` `Why`/`Next` |
| Non-admin | Standard account, deny UAC | Children needing Node/.NET listed as skipped with reason; Hub starts |

## 4. Runtime checks (US4–US6)

- `hub__status` tool list does not contain `hub__approve_job`.
- `hubctl approvals` lists a pending write from a test job; `-Action reject` ends the job and keeps the rejection summary.
- Responsiveness: store a large result, call `hub__get_full_result` with `regex` `(a+)+$` and, in parallel, `hub__status`; `hub__status` returns within 1 second.

## 5. Docs

```powershell
git grep -n "hub__approve_job" -- docs src specs ':!docs/history'
git grep -n "approval.code_issued"
```

Both return nothing outside history and this spec folder.
