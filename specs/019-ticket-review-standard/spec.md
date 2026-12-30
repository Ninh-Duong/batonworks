# Feature Specification: A strict standard for ticket-review

**Feature Branch**: `feat/019-ticket-review-standard`
**Created**: `2026-12-23`
**Status**: `Implemented` (one real review pending, T053)
**Author**: Claude (agent), for the batonworks maintainer
**Input**: Deep review of the `ticket-review` playbook on 2026-12-23. Developers must not misread a ticket's requirements, and implementing ticket A must not break the logic of ticket B. The only real run (2026-12-11) ended `blocked`.

## 1. Executive Summary & Problem Statement

`ticket-review` asks the client's model to read a Jira ticket, confirm source repositories with the user, compare the ticket with the code and write questions for Product, BE, FE and QC. The review found four kinds of weakness:

- **Missing ticket data.** The Jira child fetches the whole issue but keeps only the description, a few metadata fields, attachments and relations. It drops comments (where decisions are usually made), what a description edit changed (history only says "Description updated."), fix versions, components, sprint, every custom field (acceptance criteria are often one), the status of linked issues, and the other issues of the same epic. A review built on this data misreads requirements however good the model is.
- **Source configuration and the environment lock.** The source child reads a git branch per environment; its projects must declare a remote and an `environments` map. The maintainer's projects still use the old path-only form, so every source call failed with `Unknown environment` and the only real run ended `blocked`. Separately, the Hub locks every tool that has an `env` argument to the plan's environment, although for source tools `env` selects a branch, not a data environment; a review therefore cannot read the release branch (prod) next to the target branch.
- **A generic method.** The playbook applies a long generic checklist (INVEST, Definition of Ready, non-functional requirements) instead of the signals in the ticket, does not read project knowledge, lacks the caller and service-map tools, has no dedicated reverse-impact step, and writes eight report sections that repeat the first review.
- **Blind spots for cross-ticket breakage.** Nothing in the review systematically looks for who else uses what will change, for conflicting acceptance criteria in related tickets, for unfinished dependencies, or for changes on the target branch that are not released yet.

This feature defines a strict review standard on the existing workflow primitives, fixes the environment lock for branch-selector tools, adds a configuration check, and completes the ticket data in the Jira child. The database stays repository-only.

## Clarifications

### Session 2026-12-23

- Q: Which ticket data should the Jira child add? → A: Comments and the change of each description edit; fix versions, components, sprint and the status of linked issues; every non-empty custom field; the other issues of the same epic.
- Q: How are custom fields chosen? → A: Every non-empty custom field, as bounded text, named by its display name; no list to maintain.
- Q: Which branches does a review read? → A: Each environment has its own branch (dev, stg, prod), declared by the maintainer in the source child's project config, which must then be checked. The review always reads the latest code of a branch. The user confirms a target environment and a baseline environment (prod by default) at the first gate.
- Q: A second gate before the final report? → A: Yes, and the user may skip it.
- Q: Read stored-procedure definitions from the live database to catch drift? → A: No. The database stays repository-only, and the report always says it was not compared with the live database.
- Q: Project knowledge? → A: Yes: per-alias templates for a glossary, invariants and pitfalls in the untracked `kb/private/<alias>/`.
- Q: Where does ticket A most often break ticket B? → A: In this order: shared stored procedures and functions; statuses, enums and flows; API and DTO contracts with the front end; configuration, market rules and data.
- Q: Rename the stages? → A: No. The Hub hard-codes `confirm_sources`, `ticket_reviewed`, `sources_confirmed` and `impact_analyzed`, so the new graph keeps those names and needs no Hub workflow change.

## 2. User Scenarios & Workflows

### User Story 1 - A review reaches the code on the right branches (Priority: P1)

A maintainer whose source projects declare a remote and a branch for each environment runs `ticket-review`. Source reads use the target branch, and the same review reads the prod branch to compare.

**Independent Test**: A plan at `dev` calls a source tool with `env=prod`; the call is accepted. A log or SQL tool called with another environment than the plan's is still refused.

**Acceptance Scenarios**:

1. **Given** a plan whose environment is `dev`, **When** a source tool is called with `env=prod`, **Then** the Hub forwards it and the child reads the latest commit of the prod branch.
2. **Given** a plan whose environment is `dev`, **When** a log or SQL tool is called with `env=prod`, **Then** the Hub refuses it as today.
3. **Given** a source project without a branch for one of its allowed environments, **When** the smoke check runs, **Then** it reports a warning that names the project and the missing environments, never a path or url.

### User Story 2 - The review does not misread requirements (Priority: P1)

The review lists every requirement with its source and date, takes the latest source when the description and a comment disagree, and asks only the questions whose signals appear in the ticket, each with an owner and whether the product owner or the code can answer it.

**Acceptance Scenarios**:

1. **Given** a ticket whose comment changes the description's rule, **When** the review lists requirements, **Then** the requirement cites the comment as its latest source and flags the conflict.
2. **Given** a ticket that adds a status, **When** the review asks questions, **Then** it asks which transitions apply and whether filters, reports and jobs use the new status.

### User Story 3 - The review finds where ticket A can break ticket B (Priority: P1)

For each candidate change, the review runs the reverse-impact recipe of its kind, compares the touched code on the target and prod branches, checks related and sibling tickets, and lists consumers outside the registered repositories as a limitation.

**Acceptance Scenarios**:

1. **Given** sources were confirmed, **When** the client tries to finish without any call in the impact stage, **Then** the Hub refuses the report.
2. **Given** a candidate change to a stored procedure, **When** the review reports its impact, **Then** it lists the callers found in every confirmed repository with the method used and its bounds.

### User Story 4 - The user answers findings before the final report (Priority: P2)

Before the final report, the review shows the blocking questions, candidate changes and cross-ticket risks; the user answers what they know or skips.

**Acceptance Scenarios**:

1. **Given** the impact stage is done, **When** the user answers or skips, **Then** the workflow reaches `ready` in both cases and the report records which happened.

### User Story 5 - One report standard with a clear verdict (Priority: P2)

The report follows `kb/standards/ticket-review.md`: a verdict (Ready, Needs confirmation, Insufficient) decided by written rules, a requirement trace, one table of questions with owners, scope and what must not change, candidate changes with impact, cross-ticket risks, a test and regression matrix, and limitations. A short form exists.

### User Story 6 - Complete ticket data (Priority: P1)

Reading a ticket returns its comments, what each description edit changed, fix versions, components, sprint, non-empty custom fields, the status of each linked issue and the other issues of its epic. A ticket cached by an older version is rendered again once, without downloading unchanged attachments.

### Edge cases

- A source project declares no environments: the call fails in the child with `Unknown environment`; smoke warns before any review.
- The baseline branch does not exist in a project: that read fails and the review records a limitation; it does not block the stage when the target branch was read.
- A ticket has no comments, no custom fields or no epic: the sections say so in one line.
- A custom field holds a structure (a user, an option list): it is rendered as short text; a value that cannot be rendered is skipped and counted.
- The epic search is not permitted by the Jira account: the siblings section reports it is unavailable; the rest of the ticket is written.
- Project knowledge files are missing or empty: the review records a limitation.

## 3. Functional Requirements

### Hub

- **FR-001** The Hub MUST keep every `env` bound to the plan's environment (fail closed), except an `env` the child's manifest declares as the new `branch` entity; the source child declares its `env` that way (`../mcp-read-source`).
- **FR-002** A `branch` env MUST name an environment that the call's own project allows (`allowed_envs`), in every plan, with or without an environment; a raw `branch` argument MUST be refused; a project the Hub does not register may use only the plan's environment. Each workflow receipt records the env it read.
- **FR-003** The smoke check MUST warn, per source project registered in the Hub, when the source child declares no branch for one of the project's allowed environments, naming only the project and the missing environments (a remote url is optional: the child uses `origin`).

### Playbook

- **FR-010** `ticket-review` MUST follow six stages in order: `ticket` (with `refresh` and `fresh_ticket`), `confirm_sources` (gate 1), `related_tickets` when keys were confirmed, `map_current`, `impact`, `confirm_findings` (gate 2), then `ready`.
- **FR-011** No source call MAY run before `sources_confirmed`; `map_current` MUST have a successful read in every confirmed repository; `impact` MUST have at least one call of its own; `confirm_findings` MUST accept both `findings_confirmed` and `findings_skipped`.
- **FR-012** Gate 1 MUST ask one question that confirms the repositories (each with a reason), the related keys (suggested from links and the epic) and the target and baseline environments (prod by default); a request that already names them gets one yes/no question.
- **FR-013** The review MUST list requirements with their source and date and take the latest source; each gap MUST carry an owner, whether the product owner or the code answers it, and whether it blocks.
- **FR-014** The review MUST ask only the question groups whose signals appear in the ticket, from the bank in the playbook.
- **FR-015** For each candidate change, the review MUST run the recipe of its kind, in the maintainer's order, and MUST report consumers outside the registered repositories, that the database was not compared, and that searches are bounded.
- **FR-016** The review MUST check related and sibling tickets for conflicting criteria and unfinished dependencies, and compare the touched code on the target and baseline branches.
- **FR-017** The review MUST read the project knowledge in `kb/private/<alias>/` when present and record a limitation when it is not.
- **FR-018** The playbook MUST offer `source__callers` and `source__map` and MUST NOT require a search before a read (the child's path gate already does).

### Report

- **FR-020** `kb/standards/ticket-review.md` MUST define the sections, the verdict rules, the table bounds and the short form; the playbook standard's Requirements shape MUST point to it.
- **FR-021** The report MUST name the environment, branch and commit of each read and state that the database was not compared with the live database.

### Jira child (`mcp-jira-sync`)

- **FR-030** The ticket MUST include its comments, newest first, with author, date and text, bounded.
- **FR-031** The history MUST show a bounded diff of each description edit.
- **FR-032** The ticket MUST include fix versions, components, sprint and every non-empty custom field by display name, as bounded text.
- **FR-033** Linked issues MUST show their status, and the other issues of the epic MUST be listed with their status, bounded.
- **FR-034** A ticket cached in an older format MUST be rendered again once, without downloading unchanged attachments.

### Knowledge templates

- **FR-040** Templates `glossary.md`, `invariants.md` and `pitfalls.md` MUST exist under `kb/private/<alias>/` for each registered source project; the folder stays untracked.

### Docs and routing

- **FR-050** The client rules MUST state in one sentence when to use `ticket-review` rather than `analyze-ticket` (with the file's version line raised); the README, the usage policy, the source contract and the child protocol table MUST match the new behavior.

## 4. Non-Functional Requirements & Constraints

- Shortest correct diff: existing workflow primitives only; no new Hub stage types; no new runtime dependency (the diff uses the standard library).
- The playbook body is sent with every plan, so it stays compact; presentation numbers live in the report standard, not in the playbook (rule check).
- The Jira child is a public repository: invented fixtures only, its hygiene test passes, it stays compatible with Python 3.10, and its docs move with the code.
- No path, url, credential or ticket content is printed by the smoke check or written to tracked files.

## 5. Non-Goals (Out of Scope)

- Reading the live database; git history or blame; other developers' pull requests; Jira searches other than the epic's issues; merging `ticket-review` with `analyze-ticket`; writing project knowledge automatically; editing the maintainer's source configuration (the maintainer declares branches).

## 6. Acceptance Criteria

- **AC-1** (FR-001, FR-002) Policy and workflow tests: a `branch` env of an allowed environment passes in a plan at another one; a disallowed one, a raw `branch` argument and an unregistered project's other env are refused; every other `env` stays bound, also where the schema has no `env`; the ticket-review receipt records the env.
- **AC-2** (FR-003) Smoke test: a missing environment gives a warning naming the project and the environments, with no path or url.
- **AC-3** (FR-010, FR-011, FR-012, FR-018) Workflow tests: stage order, no source before confirmation, coverage in `map_current`, a receipt required in `impact`, gate 2 confirmed or skipped, the new tools offered.
- **AC-4** (FR-013 to FR-017, FR-020, FR-021) The playbook and the report standard contain the inventory rules, the question bank, the recipes in order, the cross-ticket checks, the knowledge reads, the verdict rules and the short form; the rule check passes.
- **AC-5** (FR-030 to FR-034) Child contract tests cover comments, the description diff, fields, custom fields, link status, epic siblings and the one-time re-render; the hygiene test passes.
- **AC-6** (FR-040, FR-050) Templates exist and are untracked; docs updated; `package_qc.py` and `smoke.py` pass.
- **AC-7** A real review, after the maintainer declares the branches, shows no `Unknown environment` and reports the environment, branch and commit of its reads.
