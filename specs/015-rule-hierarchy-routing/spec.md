# Feature Specification: One rule hierarchy per MCP and playbook, and one owner per intent

**Feature Branch**: `feat/014-015-hang-fixes-rule-hierarchy` (spec folder `015-rule-hierarchy-routing`)
**Created**: `2026-12-14`
**Status**: `Implemented`
**Author**: Claude (agent), for the batonworks maintainer
**Input**: User report of 2026-12-14: workflows overlap in logic, and the rules and skills of each MCP and each playbook must never overlap; every level needs its own standard, plus a common standard that all of them obey. The hang part of the same report is feature 014.

## 1. Executive Summary & Problem Statement

Agent-facing rules live in three loosely linked chains that do not share text:

- **AI clients:** a summary in `hub/instructions.py`, `docs/client-rules.md` (only its first 22 lines survive the 4096-character instructions budget), one `contracts/<server-id>.md` per child, one playbook per intent, and `playbooks/shared/playbook-standard.md`.
- **Flow agents:** `skills/<agent>.md`, `pipelines/*.json` and `kb/standards/*.md`.
- **Hub enforcement:** `policy.py`, `settings.py` and the workflow JSON.

The result, found by reading the whole repository:

- **No per-MCP rules and skills.** Each child has one contract that mixes setup, diagnostics, rules and tool know-how. The Hub keeps or drops its sections by heading prefix, so rules vanish (the write rule of `mcp-read-source`) and a recipe stays that fights a playbook (C2).
- **Flow agents never see a contract.** Their skill files copy the child's rules and drift from them (C3, C7).
- **Playbooks copy rules.** The Jira sync rule appears about 6 times, "trace finds callees only" about 8 times, and prose repeats numbers a child owns (C5, C6).
- **14 conflicts** between documents, the worst being time-window inference (C1), Jira sync (C2, C3, C13), limits (C5 to C7), two report standards (C9, C10), two health-check lists (C8) and a playbook catalog copied 7 times (C14).
- **Two owners per intent.** `rcid-bug` runs as a playbook or as the `investigate` pipeline, with different time-window, target, limit and report rules. The server instructions say "plan with a playbook", the `/batonworks` skill says "own words go to `flow__start`", and BitNet can inject a playbook and a window into a flow agent's plan.

This feature gives every rule one home and one ID, gives each MCP its own rules and skills, makes playbooks and agent skills thin, gives each intent one owner, and adds a check that keeps it that way.

## Clarifications

### Session 2026-12-14

The maintainer asked for autonomous execution; these decisions come from earlier answers and a ponytail review of the first draft.

- Q: Who owns which intent? → A: By anchor. Playbooks own rcid, service errors, Jira bug, ticket review, source search and change review (the Hub enforces window, target and write scope there). Flow owns open investigation, investigate-more, analyze ticket to implement or write tests, and PR review. `hub__submit_issue` stays only as an alias of the `investigate` pipeline.
- Q: Where do per-MCP rules and skills live? → A: `contracts/<server-id>/rules.md`, `skills.md`, `setup.md`, with `rules/common.md` for the shared standard. The maintainer's example (`mcp-server-logs-rules.md`) is the same split, with the folder name carrying the server ID.
- Q: What do the levels mean? → A: Hub enforcement, then common, then per-MCP, then playbook or pipeline, then agent skill. A lower level may only tighten a higher one. This is a principle in `rules/README.md`, not something a tool can check.
- Q: What does the check enforce? → A: Only what a script can decide: unique IDs, valid references, the three files per child, no copied rule sentence, no child-owned number in playbook or skill prose, and the common block of `client-rules.md` equal to `rules/common.md`.
- Q: Unify the time-window parsers (`textnorm.parse_window` takes a naive time as UTC; two others require a timezone)? → A: Not here. Changing what `hub__plan` accepts could break clients. The rule is stated once (COMMON-R09) and no code path may invent a window from words.
- Q: BitNet and time windows? → A: BitNet keeps filling playbook, servers and environment from clear words, but never a time window, and never for an internal session (feature 014 already guards the session).

## 2. User Scenarios & Workflows

### User Story 1 - One rule, one place (Priority: P1)

A maintainer changes a rule about Jira syncing. They edit one ID in `contracts/mcp-jira-sync/rules.md`; every playbook and agent that needs it points to the ID.

**Why this priority**: It is the point of the feature; everything else supports it.

**Independent Test**: Run `scripts/check_rules.py` on a tree where a rule sentence is copied into a playbook.

**Acceptance Scenarios**:

1. **Given** a rule sentence copied from `rules/common.md` or a `rules.md` into a playbook or a skill, **When** the check runs, **Then** it fails and names both files.
2. **Given** `Rules: JIRA-R09` in a playbook and no such ID, **When** the check runs, **Then** it fails and names the reference.
3. **Given** two rules with one ID, **When** the check runs, **Then** it fails.

---

### User Story 2 - Each MCP has its own rules and skills (Priority: P1)

An agent that plans with a Jira playbook receives the common rules, the Jira rules and the Jira skills, and nothing about how to install the child.

**Why this priority**: It is what the maintainer asked for, and it fixes the dropped rules.

**Independent Test**: Plan with `hub__plan` and read the contracts it returns; open the `/<server-id>` prompt.

**Acceptance Scenarios**:

1. **Given** any default child, **When** its folder is listed, **Then** it holds `rules.md`, `skills.md` and `setup.md`.
2. **Given** a plan that uses a child, **When** `hub__plan` answers, **Then** the contract it returns is that child's `rules.md` followed by `skills.md`, with no heading-based filtering and no `setup.md` text.
3. **Given** `mcp-read-source`, **When** its rules are read, **Then** the write rule for `source__register_project` is in `rules.md` and reaches every plan that uses the child.

---

### User Story 3 - Flow agents use the same rules as clients (Priority: P1)

The Jira reader of a flow run gets the same common rules and the same Jira rules a client gets, loaded by the code, so its skill file holds only its role.

**Why this priority**: It ends the copy-and-drift between `skills/*.md` and the contracts.

**Independent Test**: Build the prompt of each reader and compare it with the rule files.

**Acceptance Scenarios**:

1. **Given** the `ticket` reader, **When** its system prompt is built, **Then** it contains `rules/common.md`, `contracts/mcp-jira-sync/rules.md` and `skills.md`, then `skills/ticket.md`.
2. **Given** a reader skill that restates a child rule, **When** the check runs, **Then** it fails.
3. **Given** the `ticket` reader and a stale cached ticket, **When** the rules are read, **Then** the one rule about syncing says what a run may do, and the client rules say the same.

---

### User Story 4 - Thin playbooks and one report standard (Priority: P2)

A playbook lists its steps and says `Rules: LOGS-R02, COMMON-R05` instead of repeating them; every playbook and every flow report follows one standard.

**Why this priority**: It removes the copies and the two report shapes.

**Independent Test**: Read a playbook; run the heading-order test and the check.

**Acceptance Scenarios**:

1. **Given** a playbook, **When** it states a number a child owns (a row, line or match limit in prose), **Then** the check fails; the playbook relies on frontmatter or the returned `truncated` and `total`.
2. **Given** an investigation or a review, **When** the answer is shaped, **Then** one standard in `kb/standards/` defines its sections and its severity scale, and `playbooks/shared/playbook-standard.md` points to it instead of defining another.
3. **Given** the `change-review` ticket stage, **When** a ticket is not cached, **Then** the Hub syncs it once as the other playbooks do.

---

### User Story 5 - One owner per intent (Priority: P1)

A client reads one routing table and always knows whether a request goes to a playbook or to a flow. BitNet never changes that choice for a flow agent.

**Why this priority**: It ends the overlap the maintainer saw.

**Independent Test**: Read the server instructions a client receives; run the routing tests.

**Acceptance Scenarios**:

1. **Given** the server instructions, **When** they are cut at 4096 characters, **Then** the whole routing table and the common rule IDs are still inside.
2. **Given** `/batonworks` with an rcid, a service name, a Jira bug key, a ticket review, a source search or a change review, **When** the skill routes it, **Then** it plans with that playbook.
3. **Given** `/batonworks` with an open question, "investigate more", a ticket to analyze or implement, or a PR to review, **When** the skill routes it, **Then** it starts a flow.
4. **Given** a task with a Jira key, **When** BitNet fills a playbook, **Then** it does not pick `jira-ticket-bug` over `ticket-review` when the words ask for a review.
5. **Given** any task text, **When** BitNet or the Planner reads it, **Then** no time window is produced from words such as "today" or "24h".

---

### User Story 6 - Fewer duplicate rules in code (Priority: P3)

The Hub holds one list of cache-refresh tools and one check for a forced refresh, and `hub__provide_job_input` accepts the project's allowed environments.

**Why this priority**: It removes two copies that can drift; it is small.

**Independent Test**: Unit tests for the shared list and for an environment such as `uat`.

**Acceptance Scenarios**:

1. **Given** the lists in `core/tool_meta.py` and `hub/planning/policy.py`, **When** a tool is added to one, **Then** there is no second list to update.
2. **Given** a project that allows `uat`, **When** `hub__provide_job_input` gets `uat`, **Then** it accepts it.

### Edge Cases

- A rule sentence shorter than 8 words may repeat; the check ignores it.
- A new child with no `contracts/<id>/` folder: `check_docs.py` and `check_rules.py` fail with the missing file names.
- `setup.md` may mention the same facts as `rules.md` in other words; only rule sentences copied verbatim into agent-facing files fail.
- A playbook stage that needs a number of its own (a stage limit in the workflow JSON) keeps it in the workflow definition, not in prose.
- A plan restored from `config/private/plans.json` keeps the contract text it was created with; new text applies to new plans.

## 3. Functional Requirements

**Common standard**

- **FR-001**: `rules/common.md` MUST hold every rule that applies to all clients and all agents, one line each, with an ID `COMMON-Rnn`, and `rules/README.md` MUST state the levels, the ID format and the rule that a number belongs to one owner (frontmatter, a setting or the child).
- **FR-002**: `docs/client-rules.md` MUST contain the common rules as a generated block between `<!-- common:start -->` and `<!-- common:end -->`, equal to `rules/common.md`, and MUST keep only client-specific text outside it (routing, confirmation, flow and job use).
- **FR-003**: The common rules MUST state the time-window rule once: ask the user for log times, use absolute windows, never infer or widen one.

**Per-MCP rules and skills**

- **FR-010**: Each default child MUST have `contracts/<server-id>/rules.md` (rules with IDs `LOGS`, `JIRA`, `PR`, `SRC`, `SQL` and `-Rnn`, written as MUST or NEVER), `skills.md` (how to use the tools well, with no new MUST or NEVER), and `setup.md` (configuration, build, diagnostics and the child's own caching contract, for people).
- **FR-011**: `hub__plan` and the `/<server-id>` prompt MUST serve `rules.md` followed by `skills.md`, in full; the heading-prefix filter MUST be removed, and `setup.md` MUST NOT be sent to an agent.
- **FR-012**: The `mcp-read-source` write rule, a read-only and personal-data rule for `mcp-sqlserver`, and the logs rule that a search `total` is a sample MUST be in the matching `rules.md`.
- **FR-013**: The "Task: a ticket key" recipe MUST leave `mcp-jira-sync`; a request to read a ticket routes to the `ticket-review` playbook.
- **FR-014**: `scripts/check_docs.py` MUST require every allowlisted tool name to appear in its child's `skills.md`.

**Flow agents**

- **FR-020**: The system prompt of a reader agent MUST be built as `rules/common.md`, then its child's `rules.md` and `skills.md`, then its `skills/<agent>.md`.
- **FR-021**: `skills/<agent>.md` MUST describe only the agent's role and output, and MUST NOT restate a rule from `rules/` or `contracts/`.

**Playbooks and reports**

- **FR-030**: A playbook MUST point to rules with `Rules: <IDs>` instead of restating them, and MUST NOT state in prose a number a child owns.
- **FR-031**: One report standard in `kb/standards/` MUST define the answer shapes and one severity scale for playbooks and flows; `playbooks/shared/playbook-standard.md` MUST point to it, and the copies in `src/batonworks/flow/defaults/` MUST stay equal.
- **FR-032**: The `change-review` ticket stage MUST sync a never-synced ticket once, like the other playbooks (`auto_sync_missing`).
- **FR-033**: The playbook catalog MUST be written once, from each playbook's `when` line; other files MUST link to it or be generated from it.

**Routing**

- **FR-040**: A routing table (intent, owner, entry) MUST open `docs/client-rules.md` and the server instructions, and the instructions MUST keep the whole table inside the 4096-character budget.
- **FR-041**: `docs/clients/templates/batonworks/SKILL.md` and `batonworks.toml` MUST route by the same table.
- **FR-042**: `skills/planner.md` MUST send an own-words request with an anchor (an rcid, a service name, a Jira bug, a ticket review, a source search, a change review) to its playbook instead of a pipeline.
- **FR-043**: The BitNet rules MUST NOT produce a time window, MUST know all seven playbooks, and MUST choose `ticket-review` over `jira-ticket-bug` when the words ask for a review.

**Check and code**

- **FR-050**: `scripts/check_rules.py`, run by `package_qc.py`, MUST fail on: a duplicate or malformed ID; a `Rules:` reference to an unknown ID; a child folder without the three files; a rule sentence of 8 or more words copied between agent-facing files; a child-owned number in playbook or skill prose; and a client-rules common block that differs from `rules/common.md`.
- **FR-051**: The cache-refresh tool list and the forced-refresh check MUST each exist once in code.
- **FR-052**: `hub__provide_job_input` MUST validate the environment against the project's allowed environments.
- **FR-053**: Docs that describe a changed behavior MUST change in the same commit, as `AGENTS.md` requires.

## 4. Non-Functional Requirements & Constraints

- **Compatibility**: No change to a tool name or schema; the `/<server-id>` prompt text changes (rules and skills only). Existing plans keep working.
- **Budget**: The server instructions stay within 4096 characters, and the first 512 characters hold the routing summary (Codex reads only those).
- **Maintainability**: Adding a child means adding one folder of three files and one ID prefix; the check explains what is missing.
- **Privacy**: Rule files hold no real values, as `AGENTS.md` requires.
- **Process**: Follow `AGENTS.md`: English only, tests offline, functions of at most 50 lines, docs with code, and `package_qc.py` passing.

## 5. Non-Goals (Out of Scope)

- Any change to a child MCP's code or its own repository.
- Unifying the time-window parsers (see Clarifications).
- The plan and diff gates, the "auto" confirmation mode, and model routing.
- Rewriting the knowledge-base reports beyond one shared standard.
- Rewriting `docs/` that explain setup; only links and the changed behavior are updated.

## 6. Acceptance Criteria

- [ ] AC-1: `check_rules.py` fails for a duplicate ID, an unknown `Rules:` reference, a missing child file, a copied rule sentence, a child-owned number in a playbook or skill, and a differing common block; it passes on the repository. (US1, FR-050)
- [ ] AC-2: Every default child has `rules.md`, `skills.md` and `setup.md`; `hub__plan` and the `/<server-id>` prompt return rules plus skills and no setup text; the read-source write rule reaches a plan. (US2)
- [ ] AC-3: A reader agent's prompt is built from common rules, its child's rules and skills, and its role file; no skill file restates a rule. (US3)
- [ ] AC-4: Playbooks use `Rules:` references; one report standard defines shapes and severity; `change-review` auto-syncs a missing ticket. (US4)
- [ ] AC-5: The server instructions, cut at 4096 characters, still contain the whole routing table and the common rule IDs; `SKILL.md` and the toml route by it; the Planner prefers a playbook for an anchored request. (US5)
- [ ] AC-6: BitNet returns no window, knows seven playbooks, and picks `ticket-review` for a review request. (US5)
- [ ] AC-7: One cache-refresh list and one forced-refresh check exist; `hub__provide_job_input` accepts an allowed environment such as `uat`. (US6)
- [ ] AC-8: `package_qc.py` and `smoke.py` pass (the SQL `stg` and `prod` smoke failure is environmental and unchanged), and docs match the code.

## 7. Assumptions

- **Assumption**: The five conflicts C3, C4, C7, C9 and C10 are fixed by choosing one text, not by changing behavior: agents keep refreshing stale caches only as the run allows (C3), `refresh=true` still needs the user's request (C4), SQL examples use `TOP` (C7), and the investigation and review shapes in `kb/standards/` are the shapes (C9, C10).
- **Assumption**: The numbers a child owns are the ones the child's `skills.md` states; a playbook may use the frontmatter `max_limit` the Hub enforces.

## 8. Convergence (2026-12-14)

All acceptance criteria hold, checked by `package_qc.py` (coverage 94 %) and its tests. Deviations from the text above, all decided while implementing:

- **FR-030 and `Rules:` lines.** A playbook cites a rule by its ID in parentheses at the step that needs it (for example `(LOGS-R02)`), not in a separate `Rules:` line; `check_rules.py` checks every rule ID named in a playbook, a skill or a report standard, and a test requires each playbook to cite at least one rule.
- **FR-020 and which agents get rules.** Only the five readers that use a child's tools (`ticket`, `source`, `data`, `runtime`, `pr`) get the common rules and their child's rules and skills. The Planner, Analyst, Test agent, Writer and Code reviewer keep their own prompts; a note in the reader prompt says that COMMON-R01 and COMMON-R06 are done for it by the run.
- **FR-031 and the report standard.** The answer shapes stay in `kb/standards/` and the severity scale is two levels (**Blocking**, **Advice**) everywhere. `Timeline (UTC)` and `Change context` became optional wording inside "What happened" and "Other evidence", because the Analyst treats every `##` heading as a required section.
- **FR-033 and the catalog.** The routing table in `docs/client-rules.md` is the catalog of owners. The README table and `playbooks/README.md` still describe each playbook for their own readers; `check_docs.py` keeps every playbook ID listed.
- **FR-051 and one forced-refresh check.** `forces_a_sync(arguments)` is the one check; it now refuses `force` or `refresh` set to anything but false for any tool, as the playbook workflow already did.
- **Time-window parsers** stay as they are (Non-Goals); the rule is stated once (COMMON-R09) and BitNet no longer produces a window.
- `smoke.py`: five of six checks pass; `mcp-sqlserver` fails `sql__check_connection` for `stg` and `prod` exactly as on `master` before feature 014.
