# Feature Specification: Repository cleanup

**Feature Branch**: `013-repo-cleanup`
**Created**: `2026-12-06`
**Status**: `Implemented`
**Input**: User request of 2026-12-06: scan the repository for junk files, dead code and features that are no longer used, plan the cleanup, and carry it out. For each item the plan says whether it should be cleaned.

## Executive Summary

Three parallel scans (build artifacts and git, dead code and dependencies, docs and configuration), checked again with `git grep`, found a repository that is mostly clean but carries leftovers from the rename (v0.12.0), the restructure (spec 011), the move of jobs to the flow engine (v0.14.0) and the playbook standard (v0.16.0):

- **Junk files:** five tracked files that are all NUL bytes, three superseded history documents, a rules index nobody reads, and test helpers that leave folders in `%TEMP%`.
- **Dead code:** unused parameters, an unused type alias, six unused desktop strings, a JavaScript check for a repository with no JavaScript, and tags left in comments.
- **A feature that no longer runs:** write approvals of the old job system. Nothing creates a pending write since v0.14.0, and old ones expire after 15 minutes, yet the code, two admin routes, a `batonctl` command and a desktop card remain.
- **Expired compatibility shims:** old agent names, old `jobs.*` setting keys, an ignored `dashboard` settings group and an ignored policy key, all promised "for one release" in v0.13.0 (the version is now 0.16.0); a hard-coded child ID fallback; a task-removal helper for a task no version registered; an unused build script.
- **Stale or duplicated docs:** paths from before the rename, copies that drifted, an instruction that overwrites a filled-in private file, and spec status lines that were never updated.

This feature removes them in small steps, each ending with a passing `package_qc.py`, and keeps everything that is still in use.

## Clarifications

### Session 2026-12-06

- Q: Which deep-cleanup items does the user want? → A: The user wants junk files, dead code and unused features cleaned, and asked that every item state whether it should or should not be cleaned. All items marked "should clean" in the plan are in scope.
- Q: Outside the repository? → A: Delete the 13 old branches on GitHub and extend the deny list of `.claude/settings.json`.
- Q: Private configuration? → A: Checked with the commands AGENTS.md allows (names only): no old agent names, no old `jobs.*` keys and no `dashboard` group are in use, and both affected children set `useHubVenv`.

## User Scenarios & Testing

### User Story 1 - No junk in the working tree and in tests (Priority: P1)

A fresh checkout holds no corrupt, superseded or orphaned file, and running the tests leaves nothing behind.

**Why this priority**: It is safe, visible and unblocks the rest.

**Independent Test**: List the tracked files named in the plan; run the test suite and compare `%TEMP%` before and after.

**Acceptance Scenarios**:

1. **Given** the repository, **When** tracked files are listed, **Then** no file is all NUL bytes and the superseded history files and `agent-rules/` are gone with no broken link.
2. **Given** the unit tests ran, **When** `%TEMP%` is compared with the state before, **Then** no `tmp*` folder or `batonworks-git-templates-*` folder was added by them.

---

### User Story 2 - No dead code (Priority: P1)

Parameters, aliases, strings, checks and tags that nothing uses are removed.

**Why this priority**: Dead code misleads readers and agents.

**Independent Test**: Run `package_qc.py`; grep for each removed name.

**Acceptance Scenarios**:

1. **Given** the source, **When** `check_bitnet` is read, **Then** it has no unused parameter and its docstring is the first statement.
2. **Given** `en.json` and `vi.json`, **When** keys are compared with the code, **Then** no unused `clients.*` key remains.
3. **Given** `scripts/check_code_standards.py`, **When** it runs, **Then** it checks Python files only.

---

### User Story 3 - The retired write-approval feature is gone (Priority: P1)

The old pending-write approval path no longer exists: no route, no `batonctl` command, no desktop card, no table.

**Why this priority**: It is the largest piece of inert code and it misleads clients and users.

**Independent Test**: Request the removed routes; run `batonctl approvals`; open the desktop app.

**Acceptance Scenarios**:

1. **Given** a job store that still has a `pending_calls` table, **When** the Hub starts, **Then** waiting legacy jobs are marked expired and the table is dropped once, and old finished jobs still read.
2. **Given** the Hub, **When** `/dashboard/api/jobs/pending` or `/decision` is requested, **Then** the route does not exist.
3. **Given** a ticket-to-pr run at a gate, **When** the user approves in the desktop app or with `baton`, **Then** the gate is decided as before.

---

### User Story 4 - Expired compatibility shims are retired (Priority: P2)

Old names and keys are no longer read; a config that still holds one loads with one warning.

**Why this priority**: The shims promised one release and have outlived it, but removing them changes behavior for anyone with old files.

**Independent Test**: Load a config with an old key and with an old agent name.

**Acceptance Scenarios**:

1. **Given** `hub.json` with `jobs.maxJobSeconds`, **When** settings load, **Then** the key is ignored and one warning names it (never its value).
2. **Given** `agents.json` with the name `coordinator`, **When** the agents load, **Then** that entry is ignored with a warning that names `analyst`.
3. **Given** a child config without `useHubVenv`, **When** a Hub-venv child starts, **Then** no ID is assumed.

---

### User Story 5 - Docs match the code (Priority: P2)

No doc names a removed path, feature or command; duplicated rules point to their owner; no instruction overwrites private files.

**Why this priority**: Agents follow these docs.

**Independent Test**: `check_docs.py`; grep the removed names.

**Acceptance Scenarios**:

1. **Given** the docs, **When** searched, **Then** `pending_calls`, `batonctl approvals`, `install_bitnet.ps1` and `agent-rules` appear only in `specs/`.
2. **Given** the runbook, **When** a user follows its configuration step, **Then** it uses `private_config.py init`, which never overwrites a file.

### Edge Cases

- A job store from before v0.14.0 holds waiting writes: they are expired by the one-time migration, not deleted.
- Active clients keep the old `docs/client-rules.md`: its `Version:` line is raised so they refresh it.
- The `.specify` NUL files may be regenerated by a future Spec Kit upgrade; that is harmless.

## Requirements

### Functional Requirements

**Junk (US1)**

- **FR-001**: Remove `__pycache__`, `.coverage` and `.ruff_cache` from the working tree and the folders the tests left in `%TEMP%`, without touching other applications' files.
- **FR-002**: Remove the five NUL-byte files under `.specify/`, the three superseded `docs/history` files and `agent-rules/`, with the links to them.
- **FR-003**: Tests MUST create temporary folders through `TemporaryDirectory` or register cleanup; the Git template helper cleans up on failure; the desktop build test MUST NOT point at the checkout's `dist/` and `build/`.

**Dead code (US2)**

- **FR-010**: Remove the unused parameters of `check_bitnet` and the chain that feeds them, the `Check` alias in `scripts/smoke.py`, the six unused `clients.*` strings, the JavaScript check, and the `# ponytail:` tags; fix `__all__` in `tests/helpers/window.py` and the dependency comment in `pyproject.toml`.
- **FR-011**: Keep `ERROR_CODES` and test that each code has a `desktop.bitnet.error.*` string.

**Write approvals (US3)**

- **FR-020**: Remove `flow/approvals.py`, the approval branches of `CompatJobs`, the pending-call methods of the job store, the two admin routes, `batonctl approvals`, the desktop card and its strings.
- **FR-021**: The job store MUST, once, mark waiting legacy jobs expired and drop `pending_calls`.
- **FR-022**: Plan and diff gates, `CompatJobs` reads of old jobs, and the strings the gate dialog uses MUST stay.

**Shims (US4)**

- **FR-030**: Move the old agent names, the old `jobs.*` keys, the `dashboard` group and `policy.workflowInitialWindowSeconds` to retired handling with one warning per key or name.
- **FR-031**: Remove the hard-coded `useHubVenv` fallback, `Remove-LegacyStatusAppTask` and `scripts/install_bitnet.ps1`.

**Docs (US5)**

- **FR-040**: Fix the stale text and path references, replace the duplicated rules with links, merge `docs/parent-child-architecture.md` into `docs/manual-setup.md`, bring the Gemini template in line with the skill, and update status lines of finished specs.
- **FR-041**: Raise the `Version:` line of `docs/client-rules.md`.

**Outside the repository**

- **FR-050**: Add the missing private paths to the deny list of `.claude/settings.json`.
- **FR-051**: Delete the old remote branches after confirming they are merged or obsolete.

### Non-Functional Requirements

- **NFR-001**: `package_qc.py` passes after every phase, coverage stays at least 85%.
- **NFR-002**: Nothing under `config/private/`, `logs/`, `vendor/` or `.env*` is read or changed.
- **NFR-003**: All new text is English with repository-relative paths.

## Non-Goals

- `.venv/`, `logs/`, `config/private/`, `src/batonworks.egg-info/`.
- The duplicate files between `kb/standards/` and `src/batonworks/flow/defaults/` (a tested fallback).
- The `source__callers` placeholders (re-enabled with the child-MCP feature), `bench.json`, the migration from mcp-hub, and `CompatJobs` reads of old jobs.
- The public `format: "json"` option of `hub__get_full_result`.

## Acceptance Criteria

- [x] **AC-1**: No tracked NUL-only file, superseded history file or `agent-rules/` remains, and `check_docs.py` passes.
- [x] **AC-2**: The test suite leaves no folder in `%TEMP%`.
- [x] **AC-3**: The removed names no longer appear outside `specs/`, except `pending_calls` in the job store migration that drops it, its tests and one doc line.
- [x] **AC-4**: Old settings keys and agent names load with one warning each.
- [x] **AC-5**: The job store migration is tested; gates still work.
- [x] **AC-6**: `package_qc.py` passes; the surface baselines are regenerated and reviewed.

## Success Criteria

### Measurable Outcomes

- **SC-001**: Zero all-NUL tracked files and zero orphan docs.
- **SC-002**: Zero temporary folders left by the test suite.
- **SC-003**: Zero references to the removed approvals, script and folder outside `specs/`.
- **SC-004**: `package_qc.py` passes with coverage of at least 85%.

## Assumptions

- AGENTS.md is the constitution.
- The retention purge of 30 days keeps legacy job reads needed until about 2027-01-04.
- Nobody outside this machine depends on the retired names (the repository has a single user).
