# Tasks: Playbook standard and weakness fixes

**Input**: Design documents in `specs/012-playbook-standard/`
**Prerequisites**: `spec.md`, `plan.md`, `research.md`, `data-model.md`, `contracts/README.md`, `quickstart.md`

**Format**: `- [ ] T### [P] [US#] description — files — verify`.
- `[P]` means the task can run in parallel with other `[P]` tasks of the same phase.
- **Test first.** A task named "Test:" must fail before the implementation task that follows it, and pass after.

**Phase gate**, at the end of each phase:
1. `/ponytail` review of the phase's diff.
2. `uv run --no-sync python scripts/package_qc.py`.
3. The phase's acceptance criteria.

Nothing is committed or pushed until the user asks.

---

## Phase 0: Setup (Spec Kit)

- [x] T001 Create the feature folder and point `.specify/feature.json` at it — `specs/012-playbook-standard/`, `.specify/feature.json` — `create-new-feature.ps1 -ShortName playbook-standard`
- [x] T002 Write `spec.md`, `research.md`, `plan.md`, `data-model.md`, `contracts/README.md`, `quickstart.md`, `checklists/requirements.md`, `tasks.md` — `specs/012-playbook-standard/`

## Phase A: Shared standard (US1, P1)

**Goal**: every playbook follows one order and carries the shared standard once.

- [x] T003 [US1] Test: the loader appends the standard once, also with `includes`; a missing file appends nothing; `shared` is not a playbook id — `tests/hub/test_playbooks.py` — fails today
- [x] T004 [US1] Test: the seven shipped playbooks use the standard section order and name an answer shape; a `jira-ticket-bug` plan answer holds the standard once — `tests/hub/test_playbooks.py`, `tests/hub/test_playbook_workflows.py` — fails today
- [x] T005 [US1] Append the standard in `load_playbooks()` — `src/batonworks/hub/planning/playbooks.py` — T003 passes
- [x] T006 [US1] Write the shared standard — `playbooks/shared/playbook-standard.md` — T004 plan-answer test passes
- [x] T007 [US1] Restructure the seven playbooks to the standard order, with `## Never` and a named answer shape; `rcid-bug` gains the timeline and change context — `playbooks/*.md` — T004 passes
- [x] T008 [US1] Docs: playbook standard, layout and startup sentence; the Answer bullet; the module row — `playbooks/README.md`, `docs/usage-policy.md`, `docs/architecture.md` — `check_docs.py` passes
- [x] T009 [US1] **Gate A**

## Phase B: Correct source use (US2, P1)

**Goal**: playbooks describe the source tools as they behave and use the symbol tools.

- [x] T010 [US2] Test: in `source-search`, `source__find_entry` runs in the search stage and its paths unlock `source__read`; `source__read_symbol` paths unlock reads; trace text unlocks nothing; `source__find_entry` must pass the bound `query` — `tests/hub/test_playbook_workflows.py` — fails today
- [x] T011 [US2] Test: update the exact `ticket-review` tool set; rewrite the fake trace-returns-callers case to use search matches; the source note no longer names `500` — `tests/hub/test_ticket_review.py`, `tests/hub/test_change_review.py`, `tests/hub/test_playbook_workflows.py` — fails today
- [x] T012 [US2] Tie `source__find_entry` to the bound query; remove the number from the source note — `src/batonworks/hub/planning/workflow_scope.py`, `src/batonworks/hub/planning/workflow.py` — T010, T011 pass
- [x] T013 [P] [US2] `source-search`: tools, stages, modes, glob-first, observed counts — `playbooks/source-search.md`
- [x] T014 [P] [US2] `ticket-review`: the four symbol tools in `compare` — `playbooks/ticket-review.md`
- [x] T015 [P] [US2] `change-review`: git collection, callers by bounded search, `source__trace(project, entry)` lists callees — `playbooks/change-review.md`
- [x] T016 [US2] Docs: branch table; search modes, truncation and trace in the contract; the limit sentence — `playbooks/README.md`, `contracts/mcp-read-source.md`, `docs/usage-policy.md`, `README.md` — `check_docs.py` passes
- [x] T017 [US2] **Gate B**

## Phase C: Investigations (US3, P2)

**Goal**: timeline, change context, honest counts, Warning fallback, code branch from Jira.

- [x] T018 [US3] Test: `service-errors` with zero Error rows reports `no_errors`, then only `level: "Warning"` is allowed in `warning_logs`; `logs__list_openobserve_services` runs in `logs` and is refused outside the plan window — `tests/hub/test_playbook_workflows.py` — fails today
- [x] T019 [US3] Test: `jira-ticket-bug` reports `has_code_reference` and enters `service-errors.source_search` — `tests/hub/test_playbook_workflows.py` — fails today
- [x] T020 [US3] Check the window of `logs__list_openobserve_services` — `src/batonworks/hub/planning/workflow_scope.py` — T018 window case passes
- [x] T021 [US3] `service-errors`: `warning_logs`, window counts, new versus recurring, change context — `playbooks/service-errors.md` — T018 passes
- [x] T022 [US3] `jira-ticket-bug`: code branch, ticket facts, linked issues, change context — `playbooks/jira-ticket-bug.md` — T019 passes
- [x] T023 [US3] Docs: branch table; list-services window and counts — `playbooks/README.md`, `contracts/mcp-server-logs.md`, `docs/usage-policy.md` — `check_docs.py` passes
- [x] T024 [US3] **Gate C**

## Phase D: PR review (US4, P2)

**Goal**: tests, build, review axes, optional ticket and impact stages.

- [x] T025 [US4] Test: `check_ticket` enters `ticket` (Jira reads allowed); `check_impact` enters `impact` (source tools allowed); a bound `project` with `review_complete` is ready — `tests/hub/test_playbook_workflows.py` — fails today
- [x] T026 [US4] `pr-review`: servers, tools, stages, test and build checks, review axes, re-plan guidance — `playbooks/pr-review.md` — T025 passes
- [x] T027 [US4] Docs: `pr-review` servers and re-planning; branch table; README row — `docs/usage-policy.md`, `playbooks/README.md`, `README.md` — `check_docs.py` passes
- [x] T028 [US4] **Gate D**

## Phase E: Requirement and change reviews (US5, P3)

**Goal**: NFR and readiness checks, test impact, shorter bodies.

- [x] T029 [US5] Test: `ticket-review` asks for the NFR and INVEST/Definition of Ready checks; `change-review` asks for Test impact and security risks — `tests/hub/test_ticket_review.py`, `tests/hub/test_change_review.py` — fails today
- [x] T030 [P] [US5] `ticket-review`: NFR, INVEST/DoR, one-line empty sections, shorter — `playbooks/ticket-review.md` — T029 passes; at least 20% shorter
- [x] T031 [P] [US5] `change-review`: Test impact, security, shorter — `playbooks/change-review.md` — T029 passes; at least 20% shorter
- [x] T032 [US5] **Gate E**

## Phase Final: Convergence

- [ ] T033 Run `/speckit-converge` against this folder
- [ ] T034 `uv run --no-sync python scripts/package_qc.py` and `uv run --no-sync python scripts/smoke.py` — 2026-12-06: package_qc PASS (2335 tests, coverage 94%); smoke: Hub 5/5 children connected, pr-companion and read-source PASS; logs (fetch failed), jira (401 credentials), sqlserver (timeout) FAIL on upstream access, unrelated to this change — rerun when credentials and network are available
- [ ] T035 Tick AC-1 to AC-6 in `spec.md` and set its status to `Implemented`
- [x] T036 Ask the user whether to raise the version (`docs/versioning.md`) — done: raised to 0.16.0

## Dependencies

- Phase A comes first: every later playbook edit uses the standard order.
- Phases B, C and D are independent of each other; Phase E follows B (both edit `ticket-review` and `change-review`).
