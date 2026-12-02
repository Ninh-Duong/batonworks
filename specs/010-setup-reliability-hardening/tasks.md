# Tasks: Setup Reliability & Runtime Hardening

**Input**: Design documents from `specs/010-setup-reliability-hardening/`
**Prerequisites**: `spec.md`, `plan.md`, `research.md`, `data-model.md`, `contracts/README.md`, `quickstart.md`

Format: `- [ ] T### [P] [US#] description — files — verify`. `[P]` = can run in parallel with other `[P]` tasks of the same phase (different files). Test-first: each fix task is preceded by a test task that must fail before the fix. A finding marked "Needs verification" in [research.md](research.md) that does not reproduce is dropped: tick its test task, strike the fix task, and note why.

Gate per phase: `/ponytail` review of the phase's files, then `uv run --no-sync python scripts/package_qc.py`.

---

## Phase 1: Setup (Spec Kit)

- [X] T001 Create `specs/010-setup-reliability-hardening/` (`spec.md`, `plan.md`, `research.md`, `data-model.md`, `contracts/README.md`, `quickstart.md`, `checklists/requirements.md`, `tasks.md`) and point `.specify/feature.json` at it
- [ ] T002 User reviews `spec.md` clarifications and scope before implementation (`/speckit-clarify` if anything changes)

---

## Phase 2: Foundational — streamed process output and Setup log (US1 base)

- [ ] T003 [US1] Test: dot-source `scripts/hubctl.ps1`; a fake process writing interleaved stdout/stderr lines and sleeping past a 1 s heartbeat (test override) yields every line in order, one heartbeat line, the exit code and a tail — `tests/test_bootstrap_scripts.py` — fails before T004
- [ ] T004 [US1] Implement `Invoke-Streamed` (CreateNoWindow, both streams via `BeginOutputReadLine`/`BeginErrorReadLine` into a queue, `WaitForExit(1000)` loop, heartbeat after 20 s silence, returns `{ExitCode, Tail}`) and replace every `Invoke-Hidden` use — `scripts/hubctl.ps1:79-110` — T003 passes
- [ ] T005 [US1] Test + implement `Start-SetupLog`/`Write-SetupLine` (timestamped `<time> <LEVEL> [<step>/<sub-step>] <text>`, keep 5 newest `logs/setup-*.log`, console + file) shared by `setup.ps1` and `hubctl.ps1` via an env var naming the active log — `scripts/hubctl.ps1`, `scripts/setup.ps1`, `tests/test_bootstrap_scripts.py`
- [ ] T006 [US1] Test + implement `Resolve-SetupFailure` mapping the classes in [data-model.md](data-model.md#known-failure-classes-resolve-setupfailure) to `Why`/`Next`; unknown → last 10 lines + log path — `scripts/hubctl.ps1`, `tests/test_bootstrap_scripts.py`
- [ ] T007 Gate: `/ponytail` on phase files; `package_qc.py`

---

## Phase 3: User Story 1 — Setup never looks frozen (P1)

- [ ] T008 [US1] Test: `Install-ReleasedStatusApp` / local installer path invoke the installer with `/SILENT /SUPPRESSMSGBOXES /NORESTART /LOG=` and `-Wait -PassThru`, and fail on non-zero `ExitCode` — `tests/test_bootstrap_scripts.py` — fails first
- [ ] T009 [US1] Fix S1: silent installer, exit-code check, open the status app at the end of Setup instead — `scripts/hubctl.ps1:480-546`, `scripts/setup.ps1:85-89,137-157`
- [ ] T010 [US1] Sub-steps with usual durations, `OK/WARN/FAILED (<duration>)`, per-step `try/catch` → `Resolve-SetupFailure` (no stack traces); `Write-SetupSummary` table + numbered "What to do now" — `scripts/setup.ps1` — tests for summary formatting and failure output in `tests/test_bootstrap_scripts.py`
- [ ] T011 [US1] `Setup.cmd` propagates the exit code after `pause` — `Setup.cmd`
- [ ] T012 [P] [US1] Test + implement flushed progress lines before/after each runtime install and child prepare, including the "Windows may ask for permission" notice and a skipped-children summary — `src/mcp_hub/preflight.py`, `tests/test_preflight.py`
- [ ] T013 [US1] Docs: Setup output, log location and exit codes — `docs/manual-setup.md`, `README.md` (setup section), `docs/security-and-logging.md` (log file listed, agents never open it), `AGENTS.md` private-files table row for `logs/setup-*.log`
- [ ] T014 Gate: `/ponytail`; `package_qc.py`; manual Sandbox run per [quickstart.md §2](quickstart.md#2-clean-machine-run-us1-us2-us3)

---

## Phase 4: User Story 2 — Configuration files always exist (P1)

- [ ] T015 [US2] Test: manifest from a temp `hub.example.json` lists Hub mcps, `projects.json`, `agents.json` and the source child's `projects.json`; `copy_if_missing` creates once, returns `exists` without opening an existing target (patch `open` to assert), handles missing template — `tests/test_private_templates.py` — fails first
- [ ] T016 [US2] Implement leaf `src/mcp_hub/private_templates.py` (`TemplateTarget`, `manifest()`, `copy_if_missing()` with `O_CREAT|O_EXCL`); add to `tests/test_module_boundaries.py` leaf list — T015 passes
- [ ] T017 [US2] Reuse it in the existing "Open" action — `src/mcp_hub/hub_settings.py:53-69`, `tests/test_hub_settings.py`
- [ ] T018 [US2] Test + implement `scripts/private_config.py init [--server]`; `keys|set` provision instead of failing — `scripts/private_config.py:70-90`, `tests/test_private_config.py`
- [ ] T019 [US2] Wire `init` into Setup (after step 1, before step 3, as a sub-step) and `hubctl install` (replacing the empty-folder creation at `scripts/hubctl.ps1:242-250`); Setup step 6 prints the "files to fill" list from `init` output instead of the hardcoded `$accountSteps` — `scripts/setup.ps1:15-21,109-116`, `scripts/hubctl.ps1`
- [ ] T020 [P] [US2] Complete templates: `mssql` keys (`connect_timeout`, `query_timeout`, `lock_timeout_ms`, `masked_column_patterns`, `context_directory`); agents `base_url` + provider list; pr-companion `workspace`/`repository` wording — `config/mcps/mcp-sqlserver.example.json`, `config/agents.example.json`, `docs/parent-child-architecture.md:70`; test that an empty `api_key` stays "unconfigured" — `tests/test_agent_config.py` (or existing agents config test)
- [ ] T021 [P] [US2] Test + implement `"state": "unchecked"` for children without `config_status` — `src/mcp_hub/dashboard/settings_api.py:40`, `tests/test_dashboard_api.py`
- [ ] T022 [US2] Config tab: rows for `projects.json` and `agents.json`, "Open" via local `os.startfile` when the Hub is stopped, "cannot be checked" state, child-file-priority note; locale keys in both locales — `src/mcp_hub/desktop/config_page.py`, `src/mcp_hub/desktop/locales/en.json`, `src/mcp_hub/desktop/locales/vi.json`, `tests/test_desktop_*.py`
- [ ] T023 [US2] Docs: `private_config.py init`, provisioning list, priority note; fix contradictions — `docs/manual-setup.md:99,109`, `docs/child-mcp-compatibility.md:58`, `docs/adding-a-child-mcp.md:21`, `docs/reference.md`, `config/README.md`
- [ ] T024 Gate: `/ponytail`; `package_qc.py`

---

## Phase 5: User Story 3 — Smaller, sturdier install (P1)

- [ ] T025 [P] [US3] Test + fix S2: `Assert-Winget` before `winget install`, `no_winget` failure class — `scripts/setup.ps1:62-68`, `tests/test_bootstrap_scripts.py`
- [ ] T026 [P] [US3] Test + fix S3/S4: .NET SHA-256 helper instead of `Get-FileHash`; use pinned uv when PATH uv is older — `scripts/start.ps1:28-31,74`, `tests/test_bootstrap_scripts.py`
- [ ] T027 [US3] Test + implement `Invoke-Download` (TLS 1.2, hidden progress, 3 retries with backoff, 403 rate-limit class) and use it in all download sites — `scripts/hubctl.ps1:454-508`, `scripts/start.ps1:73`
- [ ] T028 [P] [US3] Fix S5: runnable printed commands (full uv path when not on PATH; `powershell -ExecutionPolicy Bypass -File ...`) — `scripts/setup.ps1`, `scripts/hubctl.ps1:447-452`, `packaging/desktop/installer.iss:165-166`, `docs/manual-setup.md:28-34`
- [ ] T029 [P] [US3] Fix S6: tracked default release repository when no `origin`; ZIP message — `scripts/hubctl.ps1:435-446`, `src/mcp_hub/update_runner.py:54`, tests
- [ ] T030 [US3] Fix S9: `desktop` dependency group; `dev`/`build` include it; regenerate `uv.lock`; `start.ps1 -Prepare` syncs with `--no-default-groups`; launcher stamp uses the same options; app-from-source fallback uses `uv run --group desktop` — `pyproject.toml`, `uv.lock`, `scripts/start.ps1:108`, `scripts/service_launcher.pyw`, `scripts/hubctl.ps1:359-365`; verify `scripts/build_desktop.py` and the service import without Qt (`tests/test_module_boundaries.py`)
- [ ] T031 [US3] Test (reproduce S10 first) + fix: `hubctl restart -KeepPid`; updater passes its PID — `scripts/hubctl.ps1:145-156`, `src/mcp_hub/update_runner.py:234-245`, `tests/test_update_runner.py`
- [ ] T032 [P] [US3] Fix S11: `Stop-Process` fallback after `CloseMainWindow` fails — `scripts/hubctl.ps1:394-410`
- [ ] T033 [P] [US3] Fix S12: ACL hardening warns on unsupported drives — `scripts/hubctl.ps1:242-295`
- [ ] T034 [US3] Docs: dependency groups, known limitation (unsigned installer), ZIP vs clone — `docs/packaging-and-qc.md`, `docs/desktop-app.md`, `docs/manual-setup.md`
- [ ] T035 Gate: `/ponytail`; `package_qc.py`; `build_desktop.py`; Sandbox failure matrix ([quickstart.md §3](quickstart.md#3-failure-scenarios-us1-us3))

---

## Phase 6: User Story 4 — Job approvals (P1)

- [ ] T036 [US4] Tests (fail first): approve while the waiting specialist was cancelled and the task still runs → `applied: false` or write runs; reject cancels the task and keeps the rejection summary; waiting does not exceed `max_active`; wait ends at approval expiry; failure during `awaiting_approval` settles the job — `tests/test_job_approvals.py`, `tests/test_job_runner_hardening.py`
- [ ] T037 [US4] Fix B1: remove `hub__approve_job`, `approve_job`, `_approval_codes`, `approve_pending_call(code)`, `approval.code_issued`; `create_pending_call` writes `code_hash=''` (`ponytail:` note: column kept, no migration) — `src/mcp_hub/jobs/tools.py:36`, `jobs/approvals.py`, `jobs/runner.py:92,403`, `jobs/store.py:332-356,403-435`, `src/mcp_hub/audit_events.py`, `src/mcp_hub/instructions.py:82`; update `tests/test_issue_workflow.py`, `tests/test_config.py`, `tests/test_job_modules.py`, `tests/contract_baseline/`
- [ ] T038 [US4] Fix B2/B3/B5: live-waiter check in `_approve_pending_call`; cancel task on reject; `_finish_job` saves summary only for `running`/`awaiting_approval`; `_fail_job` settles `awaiting_approval` — `jobs/approvals.py:28-55`, `jobs/runner.py:326-329,388-394`
- [ ] T039 [US4] Fix B4: keep the slot while waiting; `asyncio.wait_for(event.wait(), ttl)` — `jobs/approvals.py:136-162`
- [ ] T040 [US4] Docs: admin-only approval — `docs/client-rules.md` (+ new Version line), `docs/reference.md`, `docs/architecture.md`, `docs/security-and-logging.md`, `docs/operations/shared-agent-hub.md:138-140`, `docs/clients/templates/mcp-hub/SKILL.md`
- [ ] T041 Gate: `/ponytail`; `package_qc.py`

---

## Phase 7: User Story 5 — Redaction and plan policy (P2)

- [ ] T042 [P] [US5] Test + fix B6: redact `structuredContent` and embedded resource text — `src/mcp_hub/results/shape.py:93-105`, `tests/test_results_shape.py` (or existing redaction test)
- [ ] T043 [US5] Test + fix B7: direct `hub__get_full_result` uses the batch plan rule; failures audited as `tool.call.failed` — `src/mcp_hub/server.py:357-358`, `src/mcp_hub/results/runtime.py:23-41`, `tests/test_full_results.py`
- [ ] T044 [US5] Test (reproduce) + fix B8: reserve call key before the child call, record in `finally`, count cancelled/timed-out batch items — `src/mcp_hub/planning/policy.py`, `src/mcp_hub/server.py:369-391`, `src/mcp_hub/batch.py:187-200`, `tests/test_policy.py`, `tests/test_batch.py`
- [ ] T045 [P] [US5] Test + fix B10: numeric-string `limit` — `src/mcp_hub/planning/policy.py:581`
- [ ] T046 [P] [US5] Test + fix B11: batch item exception type + audit — `src/mcp_hub/batch.py:141-144`
- [ ] T047 [P] [US5] Test + fix B9/B12/B13: `.get` route lookups, rebuild routes before swapping config, guard `maxEntries=0` — `src/mcp_hub/planning/hub_plan.py:239`, `src/mcp_hub/child_lifecycle.py:77-90`, `src/mcp_hub/server.py:511`, `src/mcp_hub/results/full_results.py:44`
- [ ] T048 [US5] Docs: `hub__get_full_result` plan rule, redaction coverage — `docs/reference.md`, `docs/security-and-logging.md`, `docs/client-rules.md`
- [ ] T049 Gate: `/ponytail`; `package_qc.py`

---

## Phase 8: User Story 6 — Large results never stall the Hub (P2)

- [ ] T050 [US6] Test: `hub__status` answers < 1 s while `hub__get_full_result` runs `(a+)+$` over a large stored result; regex over the length bound is refused — `tests/test_full_results.py` — fails first
- [ ] T051 [US6] Fix P1: `await asyncio.to_thread(self._get_full_result, …)`; setting `results.fullResultMaxRegexChars` (default 256) with docs — `src/mcp_hub/server.py:357-358`, `src/mcp_hub/results/full_results.py`, `src/mcp_hub/settings.py`, `docs/settings.md`
- [ ] T052 [P] [US6] Test + fix P2: skip re-condensing given-up items; offload the rest — `src/mcp_hub/batch.py:230-251`
- [ ] T053 [US6] Test + fix P3: one `to_thread` step for redaction, cache sizing/copy and workflow observation above the 100 000-char threshold; sort secrets once — `src/mcp_hub/server.py:505-520`, `src/mcp_hub/audit.py:50-61`, `src/mcp_hub/results/cache.py`, `src/mcp_hub/planning/workflow_scope.py:184,209`
- [ ] T054 [US6] Test + fix P4: dirty flag + debounced snapshot writer; `plan.snapshot.failed` audit event — `src/mcp_hub/planning/hub_plan.py:115-140`, `src/mcp_hub/planning/workflow_runtime.py:210`, `docs/security-and-logging.md`
- [ ] T055 [P] [US6] Test (mock `subprocess`) + fix P5: shared helper that kills the process tree on timeout — `src/mcp_hub/preflight.py:75-79`, `src/mcp_hub/update_runner.py:22-24`
- [ ] T056 [P] [US6] Test + fix P6: truncate before parse/redact, offload — `src/mcp_hub/agents/specialists.py:120-128,294-313`, `src/mcp_hub/jobs/investigation.py:206,209`
- [ ] T057 [P] [US6] Test + fix P7/P8: one-entry decrypted-blob cache for paging; `COUNT(*)` queue check; indexes on `state`, `created_at`, `expires_at` — `src/mcp_hub/jobs/store.py:85,205-266,512`
- [ ] T058 [P] [US6] Test + fix P9: kill sidecar process spawned during a cancelled start; size-bounded `bitnet.log` — `src/mcp_hub/bitnet/sidecar.py:38,140`
- [ ] T059 Gate: `/ponytail`; `package_qc.py`; `scripts/bench_call_path.py` before/after noted in this file

---

## Phase 9: User Story 7 — Ponytail cleanup (P3)

- [ ] T060 [P] [US7] Delete dead code: `read_pending_approvals`, `BUTTON_RADIUS`, `STEPS` — `src/mcp_hub/desktop/hub_api.py:136`, `src/mcp_hub/desktop/theme.py:75`, `src/mcp_hub/bitnet/installer.py:41`
- [ ] T061 [US7] Delete test-only symbols and point tests at real paths: `PlanBook.save_snapshot`, `missing_keys`, `subscriber_count`, `audit_events.ALL` (check `scripts/check_docs.py` first) — `src/mcp_hub/planning/policy.py:265`, `src/mcp_hub/child_requirements.py:131`, `src/mcp_hub/bitnet/processing.py:24`, `src/mcp_hub/audit_events.py:19`
- [ ] T062 [P] [US7] Remove `src/mcp_hub/jobs/timeutil.py`; inline in `jobs/store.py`, `jobs/activity_store.py`; update `tests/test_job_timeutil.py` (delete) and `tests/test_job_modules.py`
- [ ] T063 [P] [US7] Replace `SideEffectPolicy` with module functions; drop `JobRunner(policy=…)` — `src/mcp_hub/jobs/policy.py`, `src/mcp_hub/jobs/runner.py:55,84`
- [ ] T064 [P] [US7] One ISO parser in `src/mcp_hub/textnorm.py`, used by `planning/merge.py:35-48` and `planning/workflow_scope.py:17-24`
- [ ] T065 [P] [US7] Remove duplicate cache defaults; `copy.deepcopy` for `_EMPTY_CONFIG`; drop `set_activity_ui` wrapper — `src/mcp_hub/results/cache.py:22-23`, `src/mcp_hub/hub_settings.py:93,103`
- [ ] T066 Gate: `git grep` for removed names; `/ponytail`; `package_qc.py`

---

## Phase 10: User Story 8 — Specs and docs match the code (P3)

- [ ] T067 [P] [US8] OpenCode in provider docs and `base_url` example; spec 009 status → Implemented — `docs/architecture.md:68`, `docs/settings.md:63`, `docs/operations/shared-agent-hub.md:32,156`, `docs/bitnet.md:7`, `specs/009-opencode-agent-provider/spec.md`
- [ ] T068 [P] [US8] Amendment in `specs/007-change-review/spec.md`: `source__callers` withdrawn (commit `0794bc8`) until mcp-read-source provides it
- [ ] T069 [P] [US8] Note in `specs/003-playbook-usecase-workflows/spec.md`: seven playbooks today; T010 stays open
- [ ] T070 [US8] Final grep per [quickstart.md §5](quickstart.md#5-docs); `uv run python scripts/package_qc.py`; `uv run python scripts/smoke.py`
- [ ] T071 [US8] Ask the user whether to raise the version (`docs/versioning.md`); packaging changes need a new status app release

---

## Dependencies

- Phase 2 blocks Phases 3–5 (they print through `Invoke-Streamed`/`Write-SetupLine`).
- Phase 4 T019 depends on T018; Phase 5 T030 should land before the Sandbox gate T035.
- Phases 6, 7, 8 are independent of 2–5 and of each other, except T043 (plan rule) before T051 (offload) since both touch `server.py:357-358`.
- Phase 9 after 6–8 (several deletions touch the same files). Phase 10 last.

## Parallel examples

- Phase 5: T025, T026, T028, T029, T032, T033 in parallel; then T027, T030, T031.
- Phase 8: T052, T055, T056, T057, T058 in parallel after T050–T051.
