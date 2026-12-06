# Implementation Plan: Playbook standard and weakness fixes

**Branch**: `012-playbook-standard` | **Date**: `2026-12-06` | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/012-playbook-standard/spec.md`

## Summary

Add one shared standard that the playbook loader appends to every playbook, restructure the seven playbooks to it, correct their tool statements, and close the gaps that today's allowlisted tools allow. Three small Hub changes support it: the loader append, two scope checks, and one note without a hard-coded limit.

## Technical Context

**Language/Version**: Python 3 (Hub), Markdown with a JSON workflow block (playbooks)
**Primary Dependencies**: none added
**Storage**: none
**Testing**: `unittest` through `uv run --no-sync python scripts/package_qc.py`; workflow scenarios use `tests/helpers/workflow.py`
**Target Platform**: the Hub service on Windows, Linux and macOS
**Project Type**: single Python package plus Markdown runtime files
**Constraints**: no renamed stage, decision or `when` line; no new workflow input; only allowlisted tools
**Scale/Scope**: 7 playbooks, 1 new shared file, 3 source files in `src/batonworks/hub/planning/`

## Constitution Check (AGENTS.md)

`.specify/memory/constitution.md` is an unfilled template, so AGENTS.md is the constitution.

| Rule | How this plan complies | Status |
|---|---|---|
| English only | All new and changed text is English | Pass |
| Small single-purpose functions | The loader append and the scope checks are small helpers | Pass |
| Unit tests for core features | Tests first, offline, through `tests/helpers/workflow.py` | Pass |
| Keep the architecture | Changes stay inside `hub/planning`; no new imports | Pass |
| Core never depends on extensions | Not touched | Pass |
| No blocking work on the event loop | The standard is read once at startup | Pass |
| Tunables go in settings | No tunable added | Pass |
| Docs change with the code | Owning docs listed below; `check_docs.py` | Pass |
| One start path | Not touched | Pass |
| Privacy and paths | Placeholders and repository-relative paths only | Pass |
| Ask before raising the version | Asked after `package_qc.py` passes | Pass |

## Code changes

1. `src/batonworks/hub/planning/playbooks.py`: `load_playbooks()` reads `directory / "shared" / "playbook-standard.md"` when it exists and appends `# Playbook standard` to each merged body. `_merged` joins raw bodies, so the standard appears once. `policy.py` returns `playbook.body` in every plan answer.
2. `src/batonworks/hub/planning/workflow_scope.py`: `logs__list_openobserve_services` must pass the plan's `from`/`to` (same comparison as `check_logs`); `source__find_entry` must pass the bound `query`.
3. `src/batonworks/hub/planning/workflow.py`: the source-search note no longer names a file count.

## Project Structure

### Documentation (this feature)

```text
specs/012-playbook-standard/
├── spec.md
├── research.md
├── plan.md
├── data-model.md
├── quickstart.md
├── contracts/README.md
├── checklists/requirements.md
└── tasks.md
```

### Source Code (repository root)

```text
playbooks/
├── shared/playbook-standard.md     # new: appended to every playbook
├── README.md                       # the playbook standard and branch table
└── <id>.md                         # the seven playbooks
src/batonworks/hub/planning/
├── playbooks.py                    # append the standard
├── workflow_scope.py               # window and query checks
└── workflow.py                     # note text
tests/hub/
├── test_playbooks.py
├── test_playbook_workflows.py
├── test_ticket_review.py
├── test_change_review.py
└── test_workflow.py
```

**Structure Decision**: playbook behavior stays in Markdown; the Hub only appends the standard and enforces scope.

## Docs to change

- `playbooks/README.md`: file layout, startup sentence, the writing standard, subflow targets, branch table.
- `docs/usage-policy.md`: `pr-review` servers and re-planning, the Answer bullet, the source search limit sentence, the list-services window.
- `docs/architecture.md`: the `planning/playbooks.py` row.
- `contracts/mcp-read-source.md`: search modes, the truncated text scan, trace returns callees.
- `contracts/mcp-server-logs.md`: per-level counts, the default `from`, `total` is rows returned.
- `README.md`: the `pr-review` and `source-search` rows only; keep eight `text` blocks.

## Risks & Mitigation

| Risk | Mitigation |
|---|---|
| `pr-review` plans without `servers` are refused while a child is disconnected | Prose tells the agent to re-plan with the connected servers; tested |
| Each `pr-review` answer carries two more child contracts | Accepted by the user |
| Clients calling list services without the window are refused | The refusal names the fix; prose updated |
| Every plan answer grows by the standard | Keep the standard short (about 60 lines) |

## Complexity Tracking

| Addition | Why needed | Simpler alternative rejected because |
|---|---|---|
| Loader appends a shared file | One explicit standard in every plan answer | A copy per playbook repeats four times in `jira-ticket-bug`; `kb__read` depends on the client |
