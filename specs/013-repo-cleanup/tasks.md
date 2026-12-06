# Tasks: Repository cleanup

**Input**: Design documents in `specs/013-repo-cleanup/`
**Prerequisites**: `spec.md`, `plan.md`

**Format**: `- [ ] T### [P] [US#] description — files — verify`.
- **Test first** where behavior changes: a task named "Test:" fails before the task that follows it.

**Phase gate**, at the end of each phase: `uv run --no-sync python scripts/package_qc.py` passes. Nothing is committed or pushed until the user asks.

---

## Phase 0: Setup (Spec Kit)

- [x] T001 Create the feature folder and point `.specify/feature.json` at it — `specs/013-repo-cleanup/`, `.specify/feature.json`
- [x] T002 Write `spec.md`, `plan.md`, `tasks.md` — `specs/013-repo-cleanup/`

## Phase A: Local junk (US1)

- [x] T003 [US1] Delete `__pycache__` under `src/`, `scripts/`, `tests/`, `.coverage`, `.ruff_cache/`, and the identified folders the tests left in `%TEMP%` — verify: listed again, none left

## Phase B: Tracked junk and stale text (US1, US5)

- [x] T004 [US1] Remove the five NUL-byte files under `.specify/` — `.specify/.gitignore`, `init-options.json`, `integration.json`, `memory/.constitution-template.json`, `workflows/workflow-registry.json`
- [x] T005 [US1] Remove the three superseded history files — `docs/history/plans/*`, `docs/history/specs/*` — `check_docs.py` passes
- [x] T006 [US1] Remove `agent-rules/` and its two links — `docs/client-rules.md`, `docs/connecting-a-client.md`
- [x] T007 [P] [US5] Fix path references written as text — `packaging/desktop/batonworks-status.spec`, `scripts/check_agents.py`, `src/batonworks/agents/roster.py`, `scripts/batonctl.ps1`, `src/batonworks/ops/migrate.py`
- [x] T008 [P] [US5] Replace the `Copy-Item` instruction with `private_config.py init` — `docs/operations/shared-agent-hub.md`
- [x] T009 [US5] **Gate B**: `package_qc.py`

## Phase C: Dead code and test junk (US2)

- [x] T010 [US2] Test: every `ERROR_CODES` entry has a `desktop.bitnet.error.*` string — `tests/hub/` or `tests/desktop/`
- [x] T011 [US2] Remove the unused `check_bitnet` parameters and the chain that feeds them; fix its docstring — `src/batonworks/ops/preflight.py`, `tests/ops/test_preflight.py`
- [x] T012 [P] [US2] Remove the `Check` alias and the six unused `clients.*` strings — `scripts/smoke.py`, `src/batonworks/desktop/locales/{en,vi}.json`
- [x] T013 [P] [US2] Remove the JavaScript check, the `.js/.css/.html` lines and the misplaced `*.cmd` comment, and the "dashboard JS" wording — `scripts/check_code_standards.py`, its test, `.gitattributes`, `AGENTS.md`
- [x] T014 [P] [US2] Remove the nine `# ponytail:` tags, fix `__all__` and the dependency comment — `src/batonworks/**`, `scripts/smoke.py`, `tests/helpers/window.py`, `pyproject.toml`
- [x] T015 [US1] Tests clean up their temporary folders — `tests/hub/test_{children,batch,full_results,kb,policy,server_calls,server_result_cache}.py`, `tests/helpers/git.py`, `tests/repo/test_bootstrap_scripts.py` — 	ests/helpers/git.py unchanged: its template folder is removed at exit; only a killed run leaves it
- [x] T016 [US2] **Gate C**: `package_qc.py`; `%TEMP%` unchanged by the suite — 2026-12-06: 2335 tests OK, coverage 94%, leaks/standards/docs/agents PASS; the suite left no temp folder. package_qc.py hung on 2 of 5 runs (a test stalls at about 75 s CPU, not reproduced under a watchdog), see Notes

## Phase D: Retired features (US3, US4)

- [x] T017 [US4] Test: old `jobs.*` keys, the `dashboard` group and `policy.workflowInitialWindowSeconds` load with one warning each; old agent names are ignored with a warning — `tests/core/test_settings.py`, `tests/llm/`
- [x] T018 [US4] Retire the shims — `src/batonworks/core/settings.py`, `src/batonworks/llm/config.py`, `scripts/private_config.py`, `docs/settings.md`, `docs/agents-and-pipelines.md`, `config/agents.example.json`
- [x] T019 [P] [US4] Remove the hard-coded `useHubVenv` fallback — `src/batonworks/core/config.py`, its tests
- [x] T020 [P] [US4] Remove `Remove-LegacyStatusAppTask` — `scripts/batonctl.ps1`, `tests/repo/test_bootstrap_scripts.py`, `docs/desktop-app.md`
- [x] T021 [P] [US4] Remove `scripts/install_bitnet.ps1` and its doc line — `docs/bitnet.md`
- [x] T022 [US3] Test: the store migration expires waiting legacy jobs and drops `pending_calls` once; old finished jobs still read — `tests/flow/`
- [x] T023 [US3] Remove the write-approval feature — `src/batonworks/flow/{approvals,compat_jobs,store}.py`, `app/{flow_wiring,service}.py`, `hub/admin/api.py`, `scripts/batonctl.ps1`, `src/batonworks/desktop/*`, locales, `tests/flow/test_pending_approvals.py`, `tests/helpers/legacy_jobs.py`, `tests/hub/test_dashboard_api.py`, `tests/repo/test_module_boundaries.py`
- [x] T024 [US3] Regenerate baselines and review the diff — `python -m tests.surface_capture` — `tests/contract_baseline/{routes,settings}.json`
- [x] T025 [US5] Docs for the removed feature — `docs/{reference,architecture,security-and-logging,desktop-app,manual-setup,client-rules}.md`, `docs/clients/templates/`, `src/batonworks/hub/instructions.py`
- [x] T026 [US3] **Gate D**: `package_qc.py`

## Phase E: Docs (US5)

- [x] T027 [US5] `client-rules.md`: links instead of copies, meta lines last, raise `Version:` — `docs/client-rules.md`
- [x] T028 [US5] Merge `parent-child-architecture.md` into `manual-setup.md`; fix its anchors; drop the drifted layout and prompt copies — `docs/`, `README.md`, `scripts/setup.ps1`
- [x] T029 [US5] Bring the Gemini template in line with the skill — `docs/clients/templates/batonworks.toml`
- [x] T030 [US5] Update status lines and obsolete tasks of finished specs — `specs/001`–`specs/012`
- [x] T031 [US5] **Gate E**: `package_qc.py`

## Phase F: Outside the repository

- [x] T032 Add the missing private paths to the deny list — `.claude/settings.json`
- [x] T033 Delete the old remote branches after re-checking `git branch -r --merged origin/master` — 12 deleted (11 merged and `chore/agent-plans-local`, obsolete); only `origin/master` is left

## Phase Final

- [x] T034 `package_qc.py` and `smoke.py`; `batonctl restart`; `batonctl status` — 2026-12-07: `package_qc.py` PASS (2325 tests, coverage 94%, no temp folder left); the Hub restarted cleanly (`hub.started`, no configuration warning); smoke: Hub 5/5 children connected, pr-companion and read-source PASS, logs/Jira/SQL FAIL on upstream access as before
- [x] T035 Tick AC-1 to AC-6 and set the status to `Implemented`
- [ ] T036 Ask the user about the version (suggested 0.17.0)

## Notes

- **Intermittent QC stall (found 2026-12-06):** package_qc.py stopped making progress twice (about 75 s CPU, 1.2 GB, no CPU growth for over 9 minutes) before any Phase C change; two full runs under a faulthandler watchdog (plain and under coverage) passed in 254 s and 274 s with no stall. Cause unknown; to diagnose a recurrence, run aulthandler.dump_traceback_later around the suite as in those runs.
