# Tasks: Remove legacy paths and measure a type check

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md) · **Branch**: `feat/018-lean-legacy-typecheck`

Conventions: `[T]` writes or changes a test first; `[US1]`..`[US3]` map to the spec's user stories. Every phase ends with the same gate tasks. Paths are relative to the repo root; "R" points to the plan's research items.

## Phase 1 - Setup

- [x] T001 Create branch `feat/018-lean-legacy-typecheck` and `specs/018-lean-legacy-typecheck/` (spec, plan, tasks); point `.specify/feature.json` at it.
- [x] T002 Measure pyright basic on `src/batonworks/core` and `src/batonworks/hub` and record the result in `plan.md` R1 (352 errors).

## Phase 2 - Remove the move from mcp-hub [US1] (AC-1)

- [x] T010 [US1] Delete `src/batonworks/ops/migrate.py` and `tests/ops/test_migrate.py`.
- [x] T011 [US1] `scripts/batonctl.ps1`: remove `migrate` from `ValidateSet`, the `$old*` names (lines 38-43), `Stop-OldHub`, `Stop-OldStatusApp`, `Move-HubTask`, `Get-RenameHint`, `Move-FromMcpHub`, and the `"migrate"` case; remove any helper that has no caller left (grep each).
- [x] T012 [US1] `scripts/setup.ps1`: remove step 1 and `Migrate` from `$limits`; renumber steps 2-7 to 1-6, set `$stepCount = 6`, and update every `Number -eq` check and the step numbers quoted in the to-do text and skip reasons.
- [x] T013 [T] [US1] `tests/repo/test_setup_script.py`, `tests/repo/test_bootstrap_scripts.py`: drop the migrate tests; update the step numbers they quote; delete `tests/helpers/profile.py` if no test imports it.
- [x] T014 [T] [US1] `tests/repo/test_old_name_gone.py`: `ALLOWED` keeps only `README.md`, `packaging/desktop/installer.iss` and the test itself.
- [x] T015 [US1] Docs: remove the `ops/migrate.py` row in `docs/architecture.md`; remove "Moving from mcp-hub" in `docs/manual-setup.md` and `docs/connecting-a-client.md` (and links to those anchors); remove `batonctl migrate` from `docs/operations/shared-agent-hub.md`; "Setup step 7" becomes "step 6" in `docs/child-mcp-compatibility.md`, `docs/manual-setup.md` and `config/README.md`; the README former-name note becomes one sentence linking `docs/history/2026-12-05-rename-from-mcp-hub.md`, which gains the line on spec 018.
- [x] T016 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T017 Gate: `/code-review` of the phase diff (ponytail: shortest correct fix); fix valid findings.
- [x] T018a (found by the gate) Health check H6 failed on `master` too: a child's stream end was reported only when the session closed the stream, after the SDK had failed the pending request, so `hub__status` still said `connected`. Fixed at the root in `src/batonworks/hub/children/children.py` (report the end when a read finds it; withdraw a connected session at once; never publish a session that closed during the handshake) with tests in `tests/hub/test_children.py`; commit `fix(hub): withdraw a child's session when its stream ends`.
- [x] T018 Gate: `uv run python scripts/package_qc.py` passes; commit `refactor(ops): remove the mcp-hub migration`.

## Phase 3 - Remove the legacy job paths [US2] (AC-2, AC-4)

- [x] T020 [T] [US2] `tests/flow/test_compat_jobs.py`: replace the legacy-job tests with one test: `get_job`, `get_job_detail`, `provide_input` and `cancel_job` with a non-run ID raise `ValueError("Unknown job")` and leave the stored row unchanged (FR-010).
- [x] T021 [US2] `src/batonworks/flow/compat_jobs.py`: add `_require_run(job_id)` and call it first in the four methods; delete `_legacy_job`, `_cancel_legacy`, `settle_legacy_jobs`, `_LEGACY_SUMMARY`, `_LEGACY_INPUT`.
- [x] T022 [US2] `src/batonworks/app/service.py`: remove the calls to `settle_legacy_jobs` and `mark_running_interrupted`.
- [x] T023 [US2] `src/batonworks/flow/store.py`: delete the members listed in R3 (keep `_SCHEMA`, `TERMINAL_STATES`, `purge_expired`, `close` without the detail cache); delete unused imports.
- [x] T024 [T] [US2] `tests/flow/test_job_store.py`, `tests/flow/test_job_platform.py`, `tests/flow/test_run_store.py`, `tests/helpers/legacy_jobs.py`: delete tests of the removed members; keep one test that an old row is still purged when it expires and that a store with a `pending_calls` table opens (FR-011, FR-012); delete helpers with no caller left.
- [x] T025 [US2] Docs: `docs/architecture.md` (`compat_jobs`, `store.py` rows, the job-limits paragraph; the one sentence on playbooks and flow pipelines in Responsibilities, FR-030); `docs/security-and-logging.md` (events no longer written).
- [x] T026 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T027 Gate: `/code-review` of the phase diff; fix valid findings.
- [x] T028 Gate: `uv run python scripts/package_qc.py` passes; commit `refactor(flow): drop jobs from before the flow engine`.

## Phase 4 - Type check decision [US3] (AC-3)

- [x] T030 [US3] `spec.md` §5: record "type check measured at 352 errors (plan R1); not adopted". No change to `scripts/package_qc.py`.

## Phase 5 - Polish

- [x] T040 `/speckit-converge`; mark finished tasks.
- [x] T041 `/code-review` of the branch diff against `master`; fix valid findings.
- [x] T042 `uv run python scripts/package_qc.py` and `uv run python scripts/smoke.py` pass (AC-5).
- [x] T043 Ask the maintainer whether to raise the version (`docs/versioning.md`); push or open a PR only when asked.

## Dependencies

Phase 2 and Phase 3 touch different files and can land in either order; Phase 3's docs task edits `docs/architecture.md` after Phase 2's row removal. Phase 5 follows all.

## Phase 6: Convergence

- [x] T044 Narrow FR-011 in `specs/018-lean-legacy-typecheck/spec.md` to the old job tables: opening the store still settles `tool_calls` rows left `running` (activity log, unchanged by this feature) per FR-011 (contradicts)
