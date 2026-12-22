# Implementation Plan: A strict standard for ticket-review

**Branch**: `feat/019-ticket-review-standard` (batonworks) and `feat/ticket-review-data` (`../mcp-jira-sync`) | **Date**: 2026-12-23 | **Spec**: [spec.md](spec.md)

## Summary

Four changes, each in the smallest place that fixes it:

1. **Hub policy.** Lock `env` to the plan only for tools whose manifest declares the `env` entity (logs, SQL); a branch-selector `env` (source) passes through.
2. **Smoke check.** Warn when a Hub project registered in the source child lacks a branch for one of its allowed environments.
3. **Playbook and report standard.** Rewrite `ticket-review` on the existing workflow primitives into six stages with a signal-driven question bank and reverse-impact recipes. Add `kb/standards/ticket-review.md` and untracked knowledge templates.
4. **Jira child.** Write comments, a description diff, the missing fields, custom fields, link status and epic siblings into the encrypted cache, and render older caches again once.

No new Hub stage type, no new dependency.

## Research: what the code says

- **R1 Environment lock.**
  - `policy.tool_accepts_env` (`src/batonworks/hub/planning/policy.py:204`) is schema-based; `server.py:248` passes its result into `CallFacts`.
  - `_check_env` (`policy.py:570`) refuses a missing or different `env` for every such tool.
  - Manifests (real children and `tests/fixtures/manifests/*.json`) declare the `env` entity on the log and SQL tools, never on source tools; the source child reads `env` as a branch name (`mcp-read-source/src/mcp_read_source/server.py:357-372`).
  - **Decision (after four review rounds):** fail closed. Every `env` stays bound to the plan, except an `env` the manifest declares as the new `branch` entity (added to `schemas/describe.v1.json` and `core/child_protocol.py`; the source child declares it in `../mcp-read-source/src/mcp_read_source/baton.py`). `_check_branch_env` (`policy.py`) applies in every plan: no raw `branch` argument; `env` within the allowed environments of the call's own project (`Plan.env_choices`); an unregistered project may use only the plan's environment. `check_scope` skips the plan-equality test only for a `branch` env. Receipts record `env`. Path unlocks stay per project on purpose: the same path is read on the target and baseline branches.
- **R2 Source configuration.**
  - The child accepts object entries only with `"version": 2`; `url` is optional (the `origin` remote is used); `environments` maps env to branch; `fetch.mode: auto` refreshes the branch (TTL 60 s) before each read (`server.py:526-566`, `remotesync.py`).
  - `source__check_connection` returns `environments: {alias: {default, branches}}` for projects that declare them (`server.py:74-76`).
  - The maintainer's config is version 1 (path strings), so every `env` read fails with `Unknown environment`.
  - **Decision:** smoke compares each Hub project's `allowed_envs` with the branches the child reports, for the aliases both know. It warns (outcome `None`) with a note naming alias and missing envs. No url check (`url` is optional).
- **R3 Smoke machinery.** `CHECKS` entries return a bool; a check returning `None` yields outcome `None` (WARN when no other check passed). **Decision:** replace the single source check with `_source_ready(result)`, which returns `True`, `None` (gaps) or `False`. Notes go to a module dict shown at the end of the source line. Hub projects come from `batonworks.core.projects.load_projects`, as `private_config._print_project_status` does.
- **R4 Workflow primitives.**
  - Interaction nodes need `evidence` or `evidence_any` and no tools.
  - A non-interaction report needs at least one receipt from its own stage (`workflow.py:244-246`), which makes `impact` non-skippable.
  - `source_coverage` needs a successful file read per confirmed alias. Reads with file evidence and the project entity are `read`, `read_symbol`, `outline`, `trace` and `callers`.
  - `source__read` and `source__outline` carry `path_gate`; `source__callers` unlocks `file_path`. So the `after: source__read ← source__search` rule can go.
  - The Hub hard-codes `confirm_sources`, `ticket_reviewed`, `sources_confirmed` and `impact_analyzed` (`workflow.py:149-154`, `:220`); keep them.
- **R5 Playbook delivery.** `policy._scope_lines` sends the full body with every plan; `kb__*` calls bypass plans (`server.py:404`); `check_rules.py` forbids "at most N"-style numbers in playbooks. **Decision:** method in the playbook (compact), report shape and bounds in `kb/standards/ticket-review.md`.
- **R6 Jira child.**
  - `get_issue` already returns every field (no `fields` filter) with `expand=changelog,names`. The renderer keeps only description, meta, attachments and relations (`core/sync_service.py`).
  - A `❌` reply containing "jira_sync_ticket first" maps to `cache_missing` (`baton.py:77-88`), which the Hub's stage auto-sync handles.
  - `_unchanged_result` skips work when Jira `updated` matches.
  - **Decisions:**
    - comments from `fields.comment.comments` (ADF → markdown), newest first, bounded;
    - the history renders a bounded `difflib.unified_diff` of each description edit;
    - meta gains `fix_versions`, `components`, `sprint`;
    - a Custom fields section renders every non-empty `customfield_*` by its display name from `names`, as bounded text;
    - linked issues show their status;
    - siblings come from one `GET /rest/api/3/search/jql?jql=parent = <parent> AND key != <key>` (bounded); a failure writes "unavailable";
    - `FORMAT_VERSION` goes into the catalog; `jira_read_ticket` answers an older format with the "jira_sync_ticket first" phrase, and `_unchanged_result` requires the current format, so attachments are reused by id and size.
- **R7 Tests to touch.**
  - batonworks: `tests/hub/test_policy.py`, `tests/repo/test_smoke.py`, `tests/hub/test_ticket_review.py` (stages renamed; `compare` → `map_current`/`impact`), `tests/hub/test_playbooks.py`, and the contract baseline if the `hub__plan` description lists playbook `when` lines.
  - child: `tests/test_sync.py` (`TestContracts` and new sync tests with invented fixtures).

## Technical context

Python 3.12 (batonworks), Python 3.10+ (child), `uv`, `unittest`. Constitution `.specify/memory/constitution.md` is the unfilled template: the gates are `AGENTS.md` (batonworks) and the child's `AGENTS.md` (public-repo hygiene, docs with code, tests with every change).

## Design

Design artifacts (data model, contracts, quickstart) are not produced separately. The contracts are the report standard file and the child's `docs/AI_CONTEXT_FORMAT.md`, both changed in this feature. Validation is in "Phase order".

### P1 - Hub env and smoke
`tool_accepts_env(tool, meaning)` + `server.py` passes `meaning`. `scripts/smoke.py`: `_source_ready`, a `NOTES` dict appended to the reason. Docs: `contracts/mcp-read-source/setup.md` and `skills.md` (the Hub no longer requires `env`; branches are declared for each env you read), `docs/usage-policy.md`, `docs/child-protocol.md` (table row: the `env` entity locks the plan environment).

### P2 - Playbook, report standard, templates
`playbooks/ticket-review.md`:
- frontmatter tools add `source__callers` and `source__map`;
- the workflow has the six stages of spec FR-010;
- the steps carry the inventory rule, the question bank (signals → questions), the recipes in the maintainer's order, the cross-ticket checks, the knowledge reads and the Never list (rule IDs only).

`kb/standards/ticket-review.md` holds the eight sections, the verdict rules, the bounds and the short form. `playbooks/shared/playbook-standard.md` points Requirements to it. Untracked templates go to `kb/private/<alias>/{glossary,invariants,pitfalls}.md` for each source alias.

### P3 - Jira child (`../mcp-jira-sync`, branch `feat/ticket-review-data`)
New small helpers in `core/sync_service.py` (`_comments_markdown`, `_custom_fields_markdown`, `_description_diff`, `_siblings`), `JiraClient.search_children`, `FORMAT_VERSION` in the catalog. Docs (`FEATURES.md`, `AI_CONTEXT_FORMAT.md`, `JIRA_ACCESS.md`), `jira_instructions()`, tests with invented fixtures. batonworks side: `contracts/mcp-jira-sync/skills.md`.

### P4 - Routing and docs
One sentence in `docs/client-rules.md` (raise its `Version:` line and refresh the common block if needed), `README.md`, and `docs/usage-policy.md` §Ticket requirements review.

## Phase order and exit criteria

Each phase ends with `run_tests.py --changed`, `/code-review` of the phase diff, `package_qc.py`, and a local commit.

| Phase | Exit criterion |
|---|---|
| P1 | AC-1, AC-2 |
| P2 | AC-3, AC-4, templates of AC-6 |
| P3 | AC-5 (child tests and hygiene pass; batonworks contract updated) |
| P4 | AC-6 docs |
| P5 | `/speckit-converge`, branch review, `package_qc.py`, `smoke.py`; AC-7 after the maintainer declares branches; version question |

## Risks and mitigations

- **A client passes a wrong branch env.** The child refuses it with the declared list, the review records a limitation, and the baseline read is never required for coverage.
- **Custom fields are noisy.** Values are rendered short and bounded, and empty ones are skipped.
- **The epic search is forbidden by the account.** The section says "unavailable"; nothing else fails.
- **Tool pins change** when the Jira tool descriptions change: in `warn` mode they keep working; `batonctl pins` accepts them.

## Out of scope (recorded)

Live database reads, git history, other developers' PRs, Jira search beyond the epic, merging with `analyze-ticket`, automatic knowledge writes, editing the maintainer's source config.
