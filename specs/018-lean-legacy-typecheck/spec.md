# Feature Specification: Remove legacy paths and measure a type check

**Feature Branch**: `feat/018-lean-legacy-typecheck`
**Created**: `2026-12-22`
**Status**: `Implemented`
**Author**: Claude (agent), for the batonworks maintainer
**Input**: Architecture review of 2026-12-22. The maintainer chose three follow-ups: remove the compatibility code for older versions now, measure a static type check before adopting it, and keep both orchestration paths with a stated reason.

## 1. Executive Summary & Problem Statement

The architecture review found code that serves only installations older than the current release:

- **The move from mcp-hub.** `ops/migrate.py` (569 lines), the `batonctl migrate` command and the first Setup step copy data folders and AI client settings from the old name. The rename shipped on 2026-12-05, and every installation the maintainer runs is on batonworks v0.19.
- **Jobs from before the flow engine.** The job tools still read, cancel and settle jobs that an earlier version stored under its own IDs, and opening the store settles jobs that waited for a write approval the Hub no longer makes. No current version creates such jobs.

The review also found that the Hub has no static type check. Its runtime is composed from nine mixins that read shared attributes without declaring them, so an attribute mistake shows up only when a test reaches it. The cost of adding a checker is unknown.

Finally, playbooks (client-driven) and flow pipelines (server agents) look like duplicates, but they serve different users: playbooks run on the client's own model and need no API key, while flow pipelines need models in `config/private/agents.json`. The architecture document does not say so.

This feature deletes the legacy code, keeps every stored row and every config that loads today, adopts a type check only if its cost is small, and records why both orchestration paths stay.

## Clarifications

### Session 2026-12-22

- Q: Remove the legacy code now, at a later release, or keep it? → A: Now. Every installation is on v0.19; an older one can run Setup from v0.19.0 first.
- Q: Add a type checker outright? → A: Measure first. Pyright in basic mode on `core` and `hub`; adopt it in the quality gate only at 40 errors or fewer, otherwise record the count and change nothing.
- Q: Remove playbooks that overlap flow pipelines? → A: No. Keep both and state the reason in `docs/architecture.md`.
- Q: Remove `RETIRED_NAMES` (old agent names) too? → A: No. An unknown agent name makes `agents.json` fail to load, so removing it would break a config that loads today.
- Q: Drop the old job tables? → A: No. Code only; stored rows stay and expire with the 30-day retention.

## 2. User Scenarios & Workflows

### User Story 1 - A current installation behaves the same (Priority: P1)

A user on v0.19 runs Setup again, starts the Hub, and uses playbooks, flow runs and job tools as before.

**Independent Test**: Run Setup and the smoke check on a v0.19 installation; submit an investigation and read it with `hub__get_job`.

**Acceptance Scenarios**:

1. **Given** a v0.19 installation, **When** Setup runs, **Then** it shows no "Move from mcp-hub" step and every other step runs as before.
2. **Given** a run started with `hub__submit_issue`, **When** the user calls `hub__get_job`, `hub__get_job_detail`, `hub__provide_job_input` or `hub__cancel_job` with its ID, **Then** each answers as before.

### User Story 2 - An old job ID is refused clearly (Priority: P2)

A client asks for a job ID that an earlier version stored.

**Acceptance Scenarios**:

1. **Given** an ID that is not a run ID, **When** any of the four job tools is called with it, **Then** the tool refuses with "Unknown job" and changes nothing.

### User Story 3 - A maintainer learns the type-check cost (Priority: P3)

**Acceptance Scenarios**:

1. **Given** the measurement reports 40 errors or fewer, **When** the change lands, **Then** the quality gate runs the type check and fails on a new type error in `core` or `hub`.
2. **Given** it reports more than 40, **When** the change lands, **Then** the quality gate is unchanged and the plan records the count and the main rule groups.

### Edge cases

- `batonctl migrate` is typed by someone following an old guide: the command is refused as an unknown action.
- An `agents.json` with an old agent name still loads, with its existing warning.
- A store still holding a `pending_calls` table or jobs waiting for approval opens without error; those rows are no longer read.
- The type-check tool cannot run in CI on one platform: switch to an equivalent checker with the same scope, or record the failure and stop the phase.

## 3. Functional Requirements

- **FR-001** Setup MUST NOT run a move from mcp-hub, and `batonctl` MUST NOT accept `migrate`.
- **FR-002** The repository MUST NOT contain the migration module or its tests. The old name may remain only in the README note, `docs/history/`, the desktop installer cleanup and the test that enforces this.
- **FR-003** The docs MUST NOT describe the move; the rename record MUST say that an older installation runs Setup from v0.19.0 first.
- **FR-010** The four job tools MUST refuse an ID that is not a run ID with "Unknown job" and MUST NOT read or change stored rows for it.
- **FR-011** The service start MUST NOT settle jobs from earlier versions, and opening the store MUST NOT settle or drop anything in the old job tables (`jobs`, `events`, `details`, `pending_calls`). The activity log keeps settling its own `tool_calls` rows left `running`, as before this feature.
- **FR-012** No stored table or row is deleted or rewritten by this feature.
- **FR-020** The type check MUST be measured on `core` and `hub` in basic mode before any change to the quality gate.
- **FR-021** At 40 errors or fewer the quality gate MUST run the type check; above 40 it MUST stay unchanged.
- **FR-030** `docs/architecture.md` MUST state in one sentence why both playbooks and flow pipelines are kept.

## 4. Non-Functional Requirements & Constraints

- Shortest correct diff: deletion over addition; no new abstraction. Type fixes on mixins are class-level attribute declarations only.
- Repository rules of `AGENTS.md` apply: English only, docs change with the code, `package_qc.py` and `smoke.py` pass.
- `RETIRED_NAMES` and `RETIRED_SETTINGS` stay.

## 5. Non-Goals (Out of Scope)

- A static type check in the quality gate: pyright (basic) on `core` and `hub` reported 352 errors (plan R1), above the threshold of 40, so it is not adopted; 301 of them are undeclared mixin attributes.
- Replacing the mixins with composition; running flow agents in a separate process; a sweep of broad exception handlers; changes to the Windows service model; deduplicating `tool.definition.changed` log lines; removing playbooks.

## 6. Acceptance Criteria

- **AC-1** (FR-001, FR-002, FR-003) Setup and `batonctl` have no migrate step or action; `tests/repo/test_old_name_gone.py` passes with the reduced allowlist.
- **AC-2** (FR-010, FR-011, FR-012) A test calls the four job tools with a non-run ID and gets "Unknown job"; existing run tests pass; no table is dropped.
- **AC-3** (FR-020, FR-021) The measured count is recorded in `plan.md`; the quality gate matches the rule.
- **AC-4** (FR-030) The sentence is in `docs/architecture.md`.
- **AC-5** `package_qc.py` and `smoke.py` pass.
