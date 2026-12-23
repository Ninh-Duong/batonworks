# Tasks: A strict standard for ticket-review

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md) · **Branches**: `feat/019-ticket-review-standard` (batonworks), `feat/ticket-review-data` (`../mcp-jira-sync`)

Conventions: `[T]` writes or changes a test first (it must fail before the code task); `[US1]`..`[US6]` map to the spec's user stories; "R" points to the plan's research items. Every phase ends with the same gate tasks.

## Phase 1 - Setup

- [x] T001 Create the branch and `specs/019-ticket-review-standard/` (spec, plan, tasks); point `.specify/feature.json` at it.

## Phase 2 - Branch reads and the configuration check [US1] (AC-1, AC-2)

- [x] T010 [T] [US1] `tests/hub/test_policy.py`: `tool_accepts_env(tool, meaning)` is true for a manifest that declares the `env` entity, false for a manifest without it even when the schema has `env`, and schema-based when there is no manifest (R1).
- [x] T011 [T] [US1] `tests/hub/test_policy.py` or the workflow tests: on a plan at `dev`, a source tool with `env=prod` passes the policy; a log tool with `env=prod` is refused with rule `env`.
- [x] T012 [US1] `src/batonworks/hub/planning/policy.py`: `tool_accepts_env(tool, meaning=None)` per R1; `src/batonworks/hub/server.py`: pass the route's meaning when building `CallFacts`.
- [x] T013 [T] [US1] `tests/repo/test_smoke.py`: `_source_ready` returns True when every shared alias declares the allowed envs, None with a note naming the alias and missing envs, False for a malformed reply; the note never contains a path or url.
- [x] T014 [US1] `scripts/smoke.py`: `_source_ready` (Hub projects from `batonworks.core.projects.load_projects`), a `NOTES` dict appended to the source line's reason; replace the `mcp-read-source` check.
- [x] T015 [US1] Docs: `contracts/mcp-read-source/setup.md` and `skills.md` (the Hub does not force `env`; declare a branch per env you read; version 2 entries), `docs/usage-policy.md` (env lock applies to tools that declare the env entity), `docs/child-protocol.md` (table row).
- [x] T016 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T017 Gate: `/code-review` of the phase diff (ponytail); fix valid findings.
- [x] T018a (from the phase reviews) The opt-in is explicit: entity `branch` in `schemas/describe.v1.json` and `core/child_protocol.py`, declared by `../mcp-read-source` (`baton.py`, test, `docs/tools.md`; branch `feat/env-branch-entity`); `_check_branch_env` with per-project `Plan.env_choices`; raw `branch` refused; receipts record `env`; fixtures updated.
- [x] T018 Gate: `uv run python scripts/package_qc.py` passes; commit `feat(policy): read another allowed branch through the branch entity`.

## Phase 3 - The review standard [US2] [US3] [US4] [US5] (AC-3, AC-4)

- [x] T020 [T] [US3] `tests/hub/test_ticket_review.py`: rewrite the workflow tests for the six stages: no source call before `sources_confirmed`; `map_current` needs a read in every confirmed alias; `impact` refuses a report without its own receipt; `confirm_findings` accepts `findings_confirmed` and `findings_skipped`; `supported` still needs reads of every alias and related ticket; a read with a path from `source__callers` passes without a prior search.
- [x] T021 [T] [US2] `tests/hub/test_ticket_review.py` contract test: tools include `source__callers` and `source__map`; the body has the inventory rule, each question-bank group, the four recipes in the maintainer's order, the cross-ticket checks, the knowledge read and the Never list; it names `kb/standards/ticket-review.md`.
- [x] T022 [T] [US5] `tests/hub/test_playbooks.py`: the shared standard points to `kb/standards/ticket-review.md`, which exists with the eight sections, the verdict rules and the short form.
- [x] T023 [US2] [US3] [US4] `playbooks/ticket-review.md`: new frontmatter `when` and tools; steps, question bank, recipes, cross-ticket checks, gate texts, answer section (Requirements shape), Never, and the six-stage workflow JSON (R4, R5).
- [x] T024 [US5] `kb/standards/ticket-review.md` (new) and `playbooks/shared/playbook-standard.md` (Requirements points to it).
- [x] T025 [US3] Untracked templates `kb/private/<alias>/glossary.md`, `invariants.md`, `pitfalls.md` for each source alias the Hub registers (confirm the folder is ignored).
- [x] T026 Update other tests that name the old `compare` stage (`TicketReviewExecutionRoutingTest`) and the contract baseline if the `hub__plan` description changed.
- [x] T027 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T028 Gate: `/code-review` of the phase diff; fix valid findings.
- [x] T029a (from the phase reviews) `impact` has `source_coverage` (counted per stage) and `baseline_reads`; `map_current` reads only the target; `impact_analyzed` needs a baseline read of every alias (the confirmed `baseline_env` when given) unless `baseline_skipped`; gate 1 refuses an alias without the target or baseline env; the budget reserves three receipts per alias; the branch entity is honored only on `code.*` capabilities; branch differences are judged in both directions (a baseline-only hotfix is Blocking); missing comments or an unreachable remote caps the verdict; a saved plan at a removed stage is dropped on restore.
- [x] T029 Gate: `uv run python scripts/package_qc.py` passes; commit `feat(playbooks): a strict ticket-review standard`.

## Phase 4 - Complete ticket data in the Jira child [US6] (AC-5)

All tasks in `../mcp-jira-sync` on branch `feat/ticket-review-data`, invented fixtures only.

- [x] T030 [T] [US6] `tests/test_sync.py`: a synced ticket's `ticket.md` has a Comments section (newest first, author, date, text), fix versions, components, sprint, a Custom fields section (non-empty only, display names, bounded), link statuses and an Epic siblings section; `history.md` has a bounded diff for a description edit.
- [x] T031 [T] [US6] `tests/test_sync.py`: a forbidden epic search writes "unavailable" and the sync succeeds; a ticket cached by an older format makes `jira_read_ticket` answer with the sync phrase, and the next sync renders it again without downloading unchanged attachments.
- [x] T032 [US6] `core/jira_client.py`: `search_children(parent_key, exclude_key, limit)` on `/rest/api/3/search/jql`.
- [x] T033 [US6] `core/sync_service.py`: helpers for comments, custom fields, description diff and siblings; meta fields; link status; `FORMAT_VERSION` in the catalog and in `_unchanged_result`; `server.py`: the old-format reply in `jira_read_ticket`; `jira_instructions()`.
- [x] T034 [US6] Docs: `docs/FEATURES.md`, `docs/AI_CONTEXT_FORMAT.md`, `docs/JIRA_ACCESS.md` (search scope); batonworks `contracts/mcp-jira-sync/skills.md`.
- [x] T034a (from the child review) Comments: the newest page is read again when the issue read returned only part, and a missing comment field is `unavailable`; affects versions, due date, resolution and environment are added (section 6 is `Other Fields`); an object without a readable name is compact JSON; a cut sibling list says so; a failed parent search makes the next sync a full one; the header carries the sync time. Child commit `f35dcd8` on `feat/ticket-review-data`.
- [x] T035 Gate: `python utils/env_check.py` and `python -m unittest discover tests` pass in the child (hygiene included); `/code-review` of the child diff; commit in the child (noreply email checked).

## Phase 5 - Routing and docs (AC-6)

- [x] T040 `docs/client-rules.md`: one sentence on `ticket-review` versus `analyze-ticket`; raise its `Version:` line; `README.md` row; `docs/usage-policy.md` §Ticket requirements review.
- [x] T041 Gate: `run_tests.py --changed`, `/code-review`, `package_qc.py`; commit `docs: route ticket reviews and analyses`.

## Phase 6 - Polish

- [x] T050 `/speckit-converge`; mark finished tasks.
- [x] T051 `/code-review` of the batonworks branch against `master`; fix valid findings.
- [x] T051a (from the branch review) `confirm_sources` requires a target `env` (a plan without one gets it at gate 1); `baseline_env` is a review selection: correctable until `sources_confirmed`, never added after, accepted by `hub__plan` and carried by `continue_from`; a failed baseline read is no comparison, so a missing branch is reported with `baseline_skipped` (this replaces the counting of T055); a snapshot without a stage restores at the entry. Declined: other allowed branches in plans without a workflow (spec US1/AC1, FR-002), a baseline equal to the target (the refusal names `baseline_skipped`), odd `environments` shapes in smoke (a contract break fails the line).
- [x] T052 `uv run python scripts/package_qc.py` and `uv run python scripts/smoke.py` (source WARN until the maintainer declares branches). Result 2026-12-23: package_qc passes; smoke: Hub, Jira and PR pass, source warns as expected, logs and SQL fail upstream (unreachable, as before this branch).
- [ ] T053 After the maintainer declares branches (P0 of the plan): smoke shows the source line without the warning; one real review reports `env:branch@commit` for the target and baseline envs (AC-7).
- [x] T054 Ask the maintainer about versions (batonworks 0.21.0; the child's own scheme); push or open PRs only when asked. Result 2026-12-23: the maintainer raised batonworks to 0.21.0; the child versions are unchanged (not asked; the Hub follows each child's default branch).

## Dependencies

Phase 2 and Phase 4 are independent (different repositories). Phase 3 needs Phase 2 for the baseline reads in real runs, but its offline tests do not. Phase 5 follows Phase 3. Phase 6 follows all.

## Phase 7: Convergence

- [x] T055 Count an attempted baseline read (failed included) per alias in `src/batonworks/hub/planning/workflow.py` `_check_coverage`, so a missing baseline branch is a limitation and not a stuck `impact`; align `playbooks/ticket-review.md` step 7 and `docs/usage-policy.md`; test in `tests/hub/test_ticket_review.py` per Spec edge case "baseline branch does not exist" (contradicts)
- [x] T056 Record a limitation when `kb/private/<alias>/` knowledge is missing, in `playbooks/ticket-review.md` step 3 and the Limitations section of `kb/standards/ticket-review.md` per FR-017 (partial)
- [x] T057 Name the target environment (the plan's `env`) in the gate 1 question of `playbooks/ticket-review.md` step 4 per FR-012 (partial)
- [x] T058 Drop "In a plan with an environment" from the raw `branch` sentence of `contracts/mcp-read-source/setup.md`: the Hub refuses it in every plan per FR-002 (contradicts)
