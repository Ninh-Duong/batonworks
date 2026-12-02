# Implementation Plan: Setup Reliability & Runtime Hardening

**Branch**: `010-setup-reliability-hardening` | **Date**: `2026-12-02` | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/010-setup-reliability-hardening/spec.md`

## Summary

Make first-time installation on a fresh Windows PC predictable and self-explanatory (streamed, timestamped Setup log with `Why`/`Next` failures; no wait on the status app installer; robust downloads and uv bootstrap; smaller end-user environment), provision every private configuration file from its template so the user fills values in one place, then fix the job approval races and dead code path, close redaction and plan-policy gaps, move large-result work off the event loop, delete dead code, and realign specs and docs. Work is delivered as independent user-story phases (US1–US8), each closed by a `/ponytail` review and `package_qc.py`.

## Technical Context

- **Language/Version**: Python 3.12 (locked by `uv.lock`); Windows PowerShell 5.1 for `Setup.cmd`, `scripts/setup.ps1`, `scripts/hubctl.ps1`, `scripts/start.ps1`; Inno Setup for `packaging/desktop/installer.iss`.
- **Primary Dependencies**: unchanged runtime set (`mcp`, `starlette`, `uvicorn`, `jsonschema`, `cryptography`, …). `PySide6-Essentials` and `pyside6-fluent-widgets` move from `[project].dependencies` to a new `desktop` dependency group. No new dependencies.
- **Storage**: `jobs.sqlite3` (no schema migration; new `CREATE INDEX IF NOT EXISTS` only), `config/private/*.json` (provisioned from templates), `logs/setup-*.log` (new, gitignored).
- **Testing**: offline `unittest` under `coverage` (gate 85%), `tests/test_bootstrap_scripts.py` for dot-sourced PowerShell functions, `ruff`, `check_leaks.py`, `check_code_standards.py`, `check_docs.py`, `compileall`, `scripts/smoke.py`; manual clean-machine run in Windows Sandbox ([quickstart.md](quickstart.md)).
- **Target Platform**: Windows 10/11 per-user install (primary); core Hub changes keep macOS/Linux parity.
- **Project Type**: local MCP gateway service + PowerShell installer scripts + PySide6 desktop app.
- **Performance Goals**: a concurrent `hub__status` answers in < 1 s while a large-result operation runs; Setup prints at least one line every 20 s.
- **Constraints**: AGENTS.md code standards (English-only, functions ≤ 50 lines, one-way dependencies, no blocking work on the tool-call path, tunables in `settings.py`, docs with code), privacy rules (never read private values), no version bump without asking.
- **Scale/Scope**: ~17k lines in `src/mcp_hub/`; ~45 findings across 8 user stories.

## System Architecture & Data Flow

### Setup chain (after this feature)

```text
Setup.cmd ──► scripts/setup.ps1  (Start-SetupLog → logs/setup-<ts>.log)
   step 1  Get-ChildRepositories ── Assert-Winget → git clone
   step 2  hubctl app -Install ──── Invoke-Download (TLS1.2, retry) → installer /SILENT (no -Wait on the app)
   step 3  private_config.py init ─ templates → config/private/** (create-only)
           hubctl install ────────── Invoke-Streamed: start.ps1 -Prepare (uv bootstrap, uv sync --no-default-groups)
                                     Invoke-Streamed: python -m mcp_hub.preflight --install (flushed progress)
                                     Register task → start service → health
   step 4  smoke.py (streamed)
   step 5  client prompt → clipboard
   step 6  "What to do now": files to fill (from provisioning manifest)
   end     Write-SetupSummary (OK/WARN/FAILED + durations) ; open status app
```

`Invoke-Streamed` (new, in `scripts/hubctl.ps1`, replaces `Invoke-Hidden`) starts the process with `CreateNoWindow`, redirects stdout and stderr, forwards each line through `Write-SetupLine` (console + log), polls `WaitForExit(1000)`, emits a heartbeat after 20 s without output, and returns `{ ExitCode, Tail }`. `Resolve-SetupFailure` maps known failure patterns to `Why`/`Next` text.

### Configuration provisioning

```text
config/hub.example.json (servers) ──► src/mcp_hub/private_templates.py  (leaf: manifest + copy_if_missing)
                                        ▲                         ▲
                       scripts/private_config.py init      hub_settings.open_private_config (existing "Open")
```

The manifest yields `(template, target)` pairs; `copy_if_missing` uses `os.open(..., O_CREAT | O_EXCL)` so an existing file is never opened for reading or truncated.

### Runtime fixes

- Approvals: `jobs/approvals.py` and `jobs/runner.py` lose the code path; `_approve_pending_call` checks for a live waiter; rejection cancels the job task; `_wait_without_slot` becomes a bounded wait that keeps the slot.
- Tool-call path: `server.call_tool` awaits `asyncio.to_thread(self._get_full_result, …)` after the shared plan check; `results/shape.redact_tool_result` also redacts structured and embedded content; large-result post-processing runs in one `to_thread` step; plan snapshots are written by one debounced background task.

## Data Models & Interface Contracts

See [data-model.md](data-model.md) and [contracts/README.md](contracts/README.md). Summary:

- `pending_calls.code_hash` keeps its column, written as `''`.
- New SQLite indexes: `jobs(state)`, `jobs(created_at)`, `jobs(expires_at)`.
- Removed MCP tool `hub__approve_job`; removed audit event `approval.code_issued`.
- New CLI `scripts/private_config.py init [--server <id>]`.
- Setup log line format: `<ISO-8601 local time> <LEVEL> <step>/<sub-step> <text>`.
- `pyproject.toml`: `[dependency-groups] desktop = [...]`, `dev = [{include-group = "desktop"}, ...]`, `build = [{include-group = "desktop"}, ...]`.

## Constitution Check (AGENTS.md)

| Rule | Status | Notes |
|---|---|---|
| English only | PASS | Setup text is plain English; no UI text in Python outside locales (desktop strings go to `locales/en.json` and `vi.json`). |
| Functions ≤ 50 lines | PASS (planned) | `Invoke-Streamed`, `Resolve-SetupFailure`, `Write-SetupSummary` split into helpers; Python helpers small. |
| Unit tests for core features | PASS (planned) | Each story lists failing-first tests in [tasks.md](tasks.md). |
| Architecture one-way | PASS | `private_templates.py` is a leaf (imports only stdlib); `desktop/` still reaches the Hub over HTTP and opens files with `os.startfile`. |
| Core never depends on extensions | PASS | No change. |
| No blocking work on the event loop | PASS | This feature removes blocking work. |
| Tunables in settings | PASS | Heartbeat interval and log retention are Setup script constants (not Hub settings); regex length bound goes to `settings.py` as `results.fullResultMaxRegexChars` with docs. |
| Docs change with code | PASS (planned) | US8 plus per-story doc tasks; `check_docs.py` gate. |
| One start path | PASS | All install steps remain in `hubctl.ps1 start|install` and `preflight --install`. |
| Privacy | PASS | Provisioning never reads targets; logs never contain values. |

## Project Structure

### Documentation (this feature)

```text
specs/010-setup-reliability-hardening/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/README.md
├── checklists/requirements.md
└── tasks.md
```

### Source Code (files touched)

```text
Setup.cmd
scripts/setup.ps1, scripts/hubctl.ps1, scripts/start.ps1, scripts/private_config.py, scripts/service_launcher.pyw
packaging/desktop/installer.iss
pyproject.toml, uv.lock
config/agents.example.json, config/mcps/mcp-sqlserver.example.json
src/mcp_hub/private_templates.py            (new leaf)
src/mcp_hub/hub_settings.py, preflight.py, update_runner.py, settings.py
src/mcp_hub/jobs/approvals.py, runner.py, store.py, tools.py, policy.py, timeutil.py (deleted), activity_store.py
src/mcp_hub/agents/specialists.py, jobs/investigation.py
src/mcp_hub/server.py, batch.py, child_lifecycle.py, audit.py, instructions.py
src/mcp_hub/results/shape.py, runtime.py, full_results.py, cache.py
src/mcp_hub/planning/policy.py, hub_plan.py, workflow_runtime.py, workflow_scope.py, merge.py
src/mcp_hub/bitnet/sidecar.py, installer.py, processing.py
src/mcp_hub/dashboard/settings_api.py, desktop/config_page.py, desktop/hub_api.py, desktop/theme.py, desktop/locales/*.json
src/mcp_hub/textnorm.py, child_requirements.py, audit_events.py
tests/ (matching test modules; see tasks.md)
docs/ (client-rules, reference, architecture, security-and-logging, settings, manual-setup,
       child-mcp-compatibility, adding-a-child-mcp, operations/shared-agent-hub, bitnet,
       packaging-and-qc, desktop-app, clients/templates/mcp-hub/SKILL.md)
specs/003-playbook-usecase-workflows/spec.md, specs/007-change-review/spec.md, specs/009-opencode-agent-provider/spec.md
```

**Structure Decision**: single project; one new leaf module for template provisioning so the script and the Hub share the copy logic.

## Phased Implementation Strategy

| Phase | Story | Milestone | Gate |
|---|---|---|---|
| 1 | – | Spec Kit artifacts (this folder) | review by user |
| 2 | Foundational (US1) | `Invoke-Streamed`, `Write-SetupLine`, setup log, heartbeat, `Resolve-SetupFailure` | `test_bootstrap_scripts.py`, `/ponytail`, `package_qc.py` |
| 3 | US1 | Setup steps/sub-steps, silent app installer, summary, preflight progress | same + Sandbox run |
| 4 | US2 | `private_templates.py`, `private_config.py init`, Setup/hubctl wiring, template keys, Config tab | same |
| 5 | US3 | winget check, uv hash/version, download helper, printed commands, ZIP default, dependency groups, updater PID, app close, ACL | same + `build_desktop.py` + Sandbox matrix |
| 6 | US4 | approval code removal, approve/reject races, slot, fail settle | same |
| 7 | US5 | redaction, full-result plan, policy reservation, string limit, batch errors, KeyError, maxEntries 0 | same |
| 8 | US6 | event-loop offloading, snapshot coalescing, subprocess tree kill, job store paging/indexes, sidecar | same + responsiveness test |
| 9 | US7 | ponytail deletions | same |
| 10 | US8 | docs/spec drift; ask user about version bump | `check_docs.py`, `smoke.py` |

Phases 2–5 come first because they address the failures the user sees today. Phases 6–8 are independent of each other and of 2–5.

## Risks & Mitigation

| Risk | Mitigation |
|---|---|
| Async output events in Windows PowerShell 5.1 (`Register-ObjectEvent`) are unreliable or drop lines | Use `BeginOutputReadLine`/`BeginErrorReadLine` with a `ConcurrentQueue` drained in the `WaitForExit(1000)` loop; test with a fake process that interleaves stdout/stderr. |
| `--no-default-groups` makes `uv run` on developer machines resync and remove dev tools | Only `start.ps1 -Prepare` (end-user path) uses it; `uv run` keeps default groups; the launcher's stamp check is updated to compare the same sync options. |
| Moving Qt out of runtime deps breaks the "app from source" fallback | Fallback runs `uv run --group desktop`; covered by a bootstrap script test. |
| Silent installer hides an Inno error | Check `ExitCode`; on non-zero, `Why`/`Next` points to the installer log (`/LOG=` into `logs/`). |
| Removing `hub__approve_job` breaks existing clients' rules | Bump `docs/client-rules.md` version line; the Hub instructions and skill template change together; refusal of an unknown tool is the existing allowlist behavior. |
| Offloading redaction changes ordering or result identity | Keep the same functions, only wrap them in `to_thread`; existing redaction and cache tests stay green. |
| Policy reservation leaves a reserved key after a crash | Reservation is in-memory per plan and released in `finally`. |
| Findings marked "needs verification" are wrong | Write the failing test first; drop the finding and note it in `tasks.md` if it does not reproduce. |

## Complexity Tracking

No constitution violations. The one new module (`private_templates.py`) replaces logic that would otherwise be duplicated between `scripts/private_config.py` and `hub_settings.py`.
