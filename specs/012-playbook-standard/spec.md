# Feature Specification: Playbook standard and weakness fixes

**Feature Branch**: `012-playbook-standard`
**Created**: `2026-12-06`
**Status**: `Implemented (smoke pending upstream access)`
**Input**: User request of 2026-12-06, after a review of the seven playbooks against current community standards. The user wants the playbooks brought to one explicit standard first, using only the tools that exist today; optimizing each child MCP comes in a later feature.

## Executive Summary

The seven playbooks (`rcid-bug`, `jira-ticket-bug`, `service-errors`, `pr-review`, `source-search`, `ticket-review`, `change-review`) work, but a review against current standards found three kinds of problems:

- **No shared standard.** `playbooks/README.md` asks for Goal, Steps, Answer and Never, yet only `change-review` has a `## Never` section. There is no shared definition of confidence, severity, outcome or evidence citation, so every client answers in its own shape.
- **Statements that contradict the tools.** `change-review` tells agents to find callers with `source__trace`, which returns callees only and takes `entry`. Playbooks and a Hub note say source search examines at most 500 files; the child scans up to 20,000. `change-review` collects changes with `git diff`, which misses staged, untracked and renamed files.
- **Gaps against review and triage practice.** No "what changed" step or timeline in investigations; `service-errors` stops on zero Error rows and treats a 50-row sample as a count; `jira-ticket-bug` cannot follow a stack trace without an rcid or service; `pr-review` ignores tests, build status and the ticket; `source-search` uses substring search only although symbol tools exist; `ticket-review` has no NFR or Definition of Ready check.

This feature adds one shared standard that the Hub appends to every playbook, restructures all playbooks to it, corrects the tool statements, and closes the gaps that today's tools allow. Everything that needs a new child capability goes to the backlog for the child-MCP feature.

## Clarifications

### Session 2026-12-06

- Q: Where does the shared answer standard live? → A: Not in `kb/`. The user asked for the most explicit form, with no dependency on the knowledge base. It lives in `playbooks/shared/playbook-standard.md` and the Hub appends it once to every playbook body, so every `hub__plan` answer carries it.
- Q: Should `pr-review` read Jira and source in this feature? → A: Yes. The user accepted that a plan without explicit `servers` is refused while one of the three children is disconnected. The new stages are opt-in and run after the diff review.

## User Scenarios & Testing

### User Story 1 - One explicit playbook standard (Priority: P1)

Every agent that plans with a playbook receives the same answer rules and finds the same sections in the same order.

**Why this priority**: Every other story writes its answers in terms of this standard.

**Independent Test**: Plan any shipped playbook and read the `hub__plan` answer; run the heading-order test.

**Acceptance Scenarios**:

1. **Given** any shipped playbook, **When** `hub__plan` answers, **Then** it contains `# Playbook standard` exactly once, including `jira-ticket-bug` and its three included bodies.
2. **Given** a playbook with its sections out of order or without `## Never`, **When** the unit tests run, **Then** a test fails and names the playbook.
3. **Given** a playbooks folder without `shared/playbook-standard.md`, **When** playbooks load, **Then** nothing is appended and loading succeeds.

---

### User Story 2 - Correct and symbol-aware source use (Priority: P1)

Playbooks describe the source tools as they behave and use the symbol tools that are already allowlisted.

**Why this priority**: Wrong tool statements produce wrong conclusions (for example a claimed caller analysis that only listed callees).

**Independent Test**: Run the source-search and change-review workflow tests; grep the playbooks for `500` and for trace-as-callers wording.

**Acceptance Scenarios**:

1. **Given** a `source-search` plan, **When** the agent looks up an identifier, **Then** `source__find_entry` is allowed in the search stage and `source__read_symbol`, `source__outline` and `source__trace` in the read stage.
2. **Given** paths returned by `source__find_entry` or `source__read_symbol`, **When** the agent reads one with `source__read`, **Then** the Hub allows it; text returned by `source__trace` unlocks no path.
3. **Given** a plan with a bound `query`, **When** `source__find_entry` passes another query, **Then** the Hub refuses it.
4. **Given** `change-review`, **When** the agent analyzes callers, **Then** the playbook says callers come from bounded search and `source__trace(project, entry)` lists callees only.

---

### User Story 3 - Investigations follow incident triage practice (Priority: P2)

`rcid-bug`, `service-errors` and `jira-ticket-bug` produce a timeline, a change context and honest counts, and keep going where today's tools allow.

**Why this priority**: These are the most used playbooks; the gaps cost wrong or premature conclusions.

**Independent Test**: Run the new service-errors and jira workflow scenarios.

**Acceptance Scenarios**:

1. **Given** `service-errors` with zero Error rows, **When** the agent reports `no_errors`, **Then** the stage becomes `warning_logs`, which allows only `level: "Warning"` in the same window.
2. **Given** `service-errors`, **When** the agent calls `logs__list_openobserve_services` with another `from`/`to` than the plan, **Then** the Hub refuses it.
3. **Given** a Jira bug with a stack trace and no rcid or service, **When** the agent reports `has_code_reference`, **Then** the stage becomes `service-errors.source_search`.

---

### User Story 4 - PR review follows code-review practice (Priority: P2)

`pr-review` checks tests and build status, reviews along the standard axes, and can compare the change with its ticket and callers.

**Why this priority**: Review findings without test, ticket or caller context miss the most common defects.

**Independent Test**: Run the pr-review workflow scenarios.

**Acceptance Scenarios**:

1. **Given** a finished diff review, **When** the agent reports `check_ticket` with a bound `issue_key`, **Then** the `ticket` stage allows `jira__read_ticket` and `jira__read_asset`.
2. **Given** a finished diff review and a bound `project`, **When** the agent reports `check_impact`, **Then** the `impact` stage allows the source tools.
3. **Given** a bound `project`, **When** the agent reports `review_complete`, **Then** the plan is ready, as today.

---

### User Story 5 - Complete and shorter requirement and change reviews (Priority: P3)

`ticket-review` checks non-functional requirements and readiness; `change-review` reports test impact and security risks; both are shorter.

**Why this priority**: Valuable but narrower; the reviews already work.

**Independent Test**: Run the ticket-review and change-review tests; compare body line counts.

**Acceptance Scenarios**:

1. **Given** `ticket-review`, **When** the agent reviews clarity, **Then** the playbook asks for the NFR checklist and the INVEST/Definition of Ready check.
2. **Given** `change-review` Gate 1, **When** the agent reports, **Then** the playbook asks for a Test impact table and security risks.

### Edge Cases

- An access error in an optional `pr-review` stage moves the workflow to `blocked`; the diff evidence already read is still reported with the limitation.
- A plan restored from `config/private/plans.json` keeps its old `servers`; the optional `pr-review` stages must not be chosen when their server is not planned.
- In a monorepo, `changed_paths` are relative to the registered alias root, not the git root.
- A client that calls `logs__list_openobserve_services` without the plan window is now refused with a message that names the fix.

## Requirements

### Functional Requirements

**Shared standard (US1)**

- **FR-001**: Every shipped playbook body MUST use the sections `## Goal`, `## Steps and tool inputs`, optional extra sections, `## Answer and stop conditions`, `## Never`, `## Workflow definition`, in that order.
- **FR-002**: `playbooks/shared/playbook-standard.md` MUST define evidence citation, the meaning of `supported`/`insufficient`/`blocked`, a High/Medium/Low confidence scale with criteria, a Blocking/Major/Minor/Nit severity scale with Conventional Comments labels, the Investigation, Review and Requirements answer shapes, and the rules every playbook shares. It MUST contain no `workflow` fence.
- **FR-003**: The playbook loader MUST append the standard once to every playbook's final body, after `includes` are merged; without the file it MUST append nothing.
- **FR-004**: Each playbook's Answer section MUST name the answer shape it uses and list its own required elements.
- **FR-005**: Playbooks and Hub notes MUST NOT state a numeric limit that a child owns; they rely on the returned `truncated` and `total`.
- **FR-006**: `playbooks/README.md` MUST document the standard and allow `<subflow>.<stage>` targets.

**Source use (US2)**

- **FR-010**: `source-search` MUST offer `source__find_entry` in its search stage and `source__outline`, `source__read_symbol`, `source__trace` in its read stage.
- **FR-011**: Playbooks MUST describe `source__search` modes and glob-first narrowing, and call a text-mode `total` an observed count.
- **FR-012**: Playbooks MUST state that `source__trace(project, entry)` returns callees as text and that callers come from bounded `source__search`, labeled as bounded.
- **FR-013**: Paths returned by `source__search`, `source__find_entry` and `source__read_symbol` unlock `source__read` and `source__outline`; after `source__trace`, read with `source__read_symbol`.
- **FR-014**: The Hub MUST require `source__find_entry` to pass the bound `query` when one is bound.
- **FR-015**: `ticket-review` MUST offer the four symbol tools in `compare`, keeping `source__read` after `source__search`.
- **FR-016**: `change-review` MUST collect changes with `git status --porcelain`, `git diff --name-status -M HEAD`, `git diff HEAD`, `git ls-files --others --exclude-standard`, and `git diff <base>...HEAD` when a base is named, with paths relative to the alias root.

**Investigations (US3)**

- **FR-020**: `service-errors` MUST add the stage `warning_logs` (level `Warning`) reached by `no_errors` from `logs`.
- **FR-021**: The `logs` stage of `service-errors` MUST allow `logs__list_openobserve_services` for window-level counts; a service-log `total` is a sample size.
- **FR-022**: The Hub MUST require `logs__list_openobserve_services` to pass the plan's exact `from`/`to`.
- **FR-023**: `jira-ticket-bug` MUST route `has_code_reference` from `ticket` and `fresh_ticket` to `service-errors.source_search`, without changing `includes`, `max_limit` or `needs`.
- **FR-024**: `jira-ticket-bug` MUST extract expected and actual behavior, reproduction steps and environment, and list linked issues without reading them.
- **FR-025**: The three investigation playbooks MUST report a change context from available evidence, or say it was not verified and ask the user; they MUST NOT claim that nothing changed without evidence.
- **FR-026**: New-versus-recurring MUST come from cached first/last-seen evidence; otherwise the answer proposes a separate, user-approved baseline plan.

**PR review (US4)**

- **FR-030**: `pr-review` MUST list `mcp-pr-companion`, `mcp-jira-sync`, `mcp-read-source` and add the opt-in stages `ticket` (from `check_ticket`) and `impact` (from `check_impact`) after `review`; `review_complete` MUST still lead to `ready`.
- **FR-031**: The playbook MUST tell the agent to choose an optional stage only when its server is planned, and to re-plan with the connected servers when a plan is refused.
- **FR-032**: `pr-review` MUST look for test changes (`change_kind: "test_only"`) and report the build status from the context pack.
- **FR-033**: `pr-review` MUST review design, functionality, complexity, tests, naming and documentation, and security, and label findings with the standard's severity scale.
- **FR-034**: `pr-review` MUST compare the diff with the PR description, and with the ticket when it was read.

**Requirement and change reviews (US5)**

- **FR-040**: `ticket-review` MUST check non-functional requirements and INVEST/Definition of Ready; a report section with nothing to report says so in one line.
- **FR-041**: `change-review` Gate 1 MUST include a Test impact table and security risks.
- **FR-042**: `ticket-review` and `change-review` bodies MUST be at least 20% shorter in characters, excluding the workflow JSON, and keep every phrase the tests check.

### Non-Functional Requirements

- **NFR-001**: No `when` line, existing stage name or existing decision name changes, and no workflow input name is added.
- **NFR-002**: Every new branch has an offline test; `package_qc.py` passes with coverage of at least 85%.
- **NFR-003**: All new text is English with repository-relative paths and placeholders only.

### Key Entities

- **Playbook standard**: the Markdown file appended to every playbook body.
- **Playbook**: frontmatter, prose sections in the standard order, one workflow graph.

## Non-Goals

Deferred to the child-MCP feature or a later Hub feature:

- `mcp-read-source`: callers reverse lookup (`source__callers`), git history or blame.
- `mcp-server-logs`: error counts by pattern without an export, `offset` paging, deploy or release markers.
- `mcp-pr-companion`: merged pull requests by date range with merge dates and authors, several ticket keys.
- `mcp-jira-sync`: versions, environment, components, comments, duplicate search.
- Hub: optional servers for a playbook, `multi_ticket` for `jira-ticket-bug`, a real-model evaluation harness.

## Acceptance Criteria

- [x] **AC-1**: Every `hub__plan` playbook answer contains `# Playbook standard` exactly once.
- [x] **AC-2**: All seven playbooks pass the heading-order test.
- [x] **AC-3**: No playbook or Hub note states `500` files, and no playbook says `source__trace` finds callers.
- [x] **AC-4**: The new workflow scenarios of US2–US4 pass.
- [x] **AC-5**: `ticket-review` and `change-review` are at least 20% shorter (excluding workflow JSON).
- [ ] **AC-6**: `package_qc.py` and `smoke.py` pass; the surface baseline is unchanged.

## Success Criteria

### Measurable Outcomes

- **SC-001**: 7 of 7 playbooks follow the standard order, and the standard appears once per plan answer.
- **SC-002**: Zero hard-coded `500` limits and zero trace-as-callers statements remain.
- **SC-003**: At least 8 new workflow scenarios pass.
- **SC-004**: `ticket-review` and `change-review` are at least 20% shorter.
- **SC-005**: `package_qc.py` and `smoke.py` pass with the surface baseline unchanged.

## Assumptions

- AGENTS.md is the constitution; `.specify/memory/constitution.md` is an unfilled template.
- Tool behavior was verified against `contracts/` and the sibling child sources on 2026-12-06.
- Plans active during the upgrade keep working because no stage or decision is renamed.
