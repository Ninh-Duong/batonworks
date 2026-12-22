# Implementation Plan: Remove legacy paths and measure a type check

**Branch**: `feat/018-lean-legacy-typecheck` | **Date**: 2026-12-22 | **Spec**: [spec.md](spec.md)

## Summary

Delete the move from mcp-hub (Python module, `batonctl` action, Setup step, docs) and every read, settle and write path of the job tables that only versions before the flow engine filled. Keep the tables, their schema and their purge, so no stored row is rewritten and old rows expire on their own. The type check was measured in research: 352 errors, above the threshold of 40, so the quality gate stays as it is (FR-021). Add one sentence on why playbooks and flow pipelines both stay.

## Research: what the code says

- **R1 Type check (FR-020).** `uvx pyright@1.1.414 --pythonpath .venv/Scripts/python.exe src/batonworks/core src/batonworks/hub` (basic mode) reports **352 errors** in 85 files:
  - 301 `reportAttributeAccessIssue`, all of them a mixin reading a `HubRuntime` attribute it does not declare (`hub_plan.py` 71, `child_lifecycle.py` 66, `workflow_runtime.py` 43, `batch.py` 33);
  - 31 `reportArgumentType`, mostly `annotations={"readOnlyHint": True}` dicts passed where `ToolAnnotations` is typed, and Optional values passed to `str` parameters;
  - 15 `reportOptionalMemberAccess`, on paths that the policy has already narrowed at run time;
  - 5 others.

  None of the 51 non-mixin errors was a defect on reading: for example, `server.py:427` is `**fields` unpacked next to `level`. **Decision:** above 40, so `package_qc.py` is unchanged; the count is recorded here and in the spec's non-goals. Declaring the mixin attributes would clear 301 of the errors and is the first step if the maintainer revisits this.
- **R2 Migration footprint.** `ops/migrate.py` and `tests/ops/test_migrate.py`. In `scripts/batonctl.ps1`: the `migrate` action, the `$old*` names (lines 38-43), and `Stop-OldHub`, `Stop-OldStatusApp`, `Move-HubTask`, `Get-RenameHint`, `Move-FromMcpHub` (lines 393-460); nothing else uses them. In `scripts/setup.ps1`: step 1 and `$limits.Migrate`. Removing that step renumbers steps 2-7 to 1-6: `$stepCount`, the `Number -eq` checks, the step numbers named in the to-do text, and the tests in `tests/repo/test_setup_script.py` that quote them. The test helper `tests/helpers/profile.py` and the `Move-FromMcpHub` tests in `tests/repo/test_bootstrap_scripts.py` go too. The docs that cite "Setup step 7" (`docs/child-mcp-compatibility.md`) are renumbered.
- **R3 Legacy jobs footprint.** `CompatJobs` reaches the old `jobs` table only through `_legacy_job`, `_cancel_legacy`, `settle_legacy_jobs` and the non-run branch of `get_job_detail`. After those go, these `JobStore` members have no production caller (checked by grep over `src/`):
  - `get_job`, `list_job_ids_by_state`, `save_summary`, `save_encrypted_result` (already had none), `get_detail_page` with its decrypted-detail cache (`_detail_text`, `_set_detail_cache`, `_expire_detail_cache`, `_DETAIL_CACHE_SECONDS`);
  - `append_event`, `list_evidence_refs`, `list_events`, `transition_job`, `_insert_event`, `_job_row`, `JOB_STATES`, `TRANSITIONS`;
  - `_retire_pending_approvals` with `_APPROVAL_RETIRED_SUMMARY`;
  - `mark_running_interrupted`, called by `app/service.py` but only for the old `jobs` table (runs settle themselves in `run_store`).

  `TERMINAL_STATES` stays (`compat_jobs` uses it). `_SCHEMA` and `purge_expired` stay, so the old rows are deleted when they expire (FR-012). `hub/ext/activity_ui/tracker.py` has its own `append_event`; it is not the store's.
- **R4 Tests that use old jobs.** `tests/helpers/legacy_jobs.py` (`insert_legacy_job`, `insert_legacy_pending_call`) is used by `test_compat_jobs.py`, `test_job_store.py`, `test_job_platform.py` and `test_run_store.py`. The tests of deleted behavior go; a test that uses an old row only to prove coexistence or purge keeps the helper. Delete `insert_legacy_pending_call` if nothing uses it after that.
- **R5 Docs and events.** `docs/architecture.md` (the `ops/migrate.py` row, the `compat_jobs` row, the `store.py` row, the paragraph on job limits) and `docs/security-and-logging.md` (`job.abandoned`, `approval.expired`, `job.interrupted` if listed). `scripts/check_docs.py` fails on an event that is documented but no longer written, which keeps them in step.
- **R7 Health check H6 (found at the P1 gate).** H6 failed on `master` as well: `_ClosingReadStream` called its close callback only in `aclose`, after the SDK had failed the pending request with "Connection closed", so status and the next call still saw the session as connected. Three review rounds turned down two shortcuts: withdrawing on the `CONNECTION_CLOSED` code (a live child, or one HTTP stream, can send -32000) and waiting for confirmation on the call path (it adds latency outside the call timeout). The fix reports the end when a read finds it.
- **R6 Old name.** `tests/repo/test_old_name_gone.py` `ALLOWED` keeps `README.md`, `packaging/desktop/installer.iss` and itself; `docs/history/` and `specs/` are already exempt by prefix.

## Technical context

Python 3.12, `uv`, `unittest` through `scripts/run_tests.py`, PowerShell 7 scripts tested from Python. No new dependency. Constitution: `.specify/memory/constitution.md` is still the unfilled template, so the gates are the rules of `AGENTS.md` (English, small functions, tests with the change, docs with the code, `package_qc.py` and `smoke.py`).

## Design

Only deletions, plus one guard and one sentence. No data model, contract or interface is added, so `data-model.md`, `contracts/` and `quickstart.md` are not produced: the validation steps are in "Phase order and exit criteria".

### P1 - remove the move from mcp-hub
Delete the files and functions of R2. Renumber the Setup steps 1-6 and `$stepCount = 6`, and update every quoted number. The README former-name note becomes one sentence that links the rename record. The rename record gains: "Spec 018 removed the migration; to move an older installation, run Setup from v0.19.0 first."

### P2 - remove the legacy job paths
`CompatJobs` gets `_require_run(job_id)`, which raises `ValueError("Unknown job")` when `job_id` does not start with `RUN_PREFIX`. It is called first in `get_job`, `get_job_detail`, `provide_input` and `cancel_job` (it replaces the four existing branches). Delete the members listed in R3 and the two calls in `app/service.py` (`settle_legacy_jobs`, `mark_running_interrupted`). In `docs/architecture.md`, add to the Responsibilities list: "Playbooks and flow pipelines are kept side by side on purpose: a playbook runs on the client's own model and needs no API key, while a flow pipeline runs the Hub's agents and needs their models in `config/private/agents.json`."

### P3 - type check
Already decided by R1: no change to the quality gate. The phase records the result in `spec.md` §5.

## Phase order and exit criteria

| Phase | Exit criterion |
|---|---|
| P1 | AC-1; `run_tests.py --changed`, `/code-review` of the phase diff, `package_qc.py` pass |
| P2 | AC-2, AC-4; same gates |
| P3 | AC-3 (the count is in this plan and in the spec) |
| Final | `/speckit-converge`, `/code-review` of the branch, `package_qc.py`, `smoke.py` (AC-5); ask the maintainer about the version |

## Risks and mitigations

- **A machine still on mcp-hub.** Mitigation: the rename record says to run Setup from v0.19.0 first.
- **An old client keeps an old job ID.** It gets "Unknown job"; the investigation can be submitted again.
- **A test outside `tests/flow` depends on a deleted store member.** `run_tests.py --changed` and the full `package_qc.py` catch it.

## Out of scope (recorded)

Mixin declarations or composition (R1 is the starting data), flow in its own process, exception-handler sweep, Windows service model, `tool.definition.changed` deduplication, `RETIRED_NAMES`, `RETIRED_SETTINGS`, dropping tables.
