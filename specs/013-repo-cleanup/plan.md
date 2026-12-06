# Implementation Plan: Repository cleanup

**Branch**: `013-repo-cleanup` | **Date**: `2026-12-06` | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/013-repo-cleanup/spec.md`

## Summary

Remove junk, dead code, a retired feature, expired shims and stale docs in six phases, each ending with `package_qc.py`. Behavior that is still used does not change; old settings keys and agent names keep loading with one warning.

## Technical Context

**Language/Version**: Python 3.12, PowerShell, Markdown, JSON
**Primary Dependencies**: none added
**Storage**: the SQLite job store gets a one-time migration
**Testing**: `unittest` through `uv run --no-sync python scripts/package_qc.py`; baselines through `python -m tests.surface_capture`
**Constraints**: nothing under `config/private/`, `logs/`, `vendor/` is read or changed; the Hub keeps running during source edits

## Constitution Check (AGENTS.md)

| Rule | How this plan complies | Status |
|---|---|---|
| English only | All new text is English | Pass |
| Small single-purpose functions | Removals only; the migration is one small function | Pass |
| Unit tests for core features | Tests for the migration, retired keys and names, removed routes | Pass |
| Keep the architecture | Removals respect the part boundaries; `test_module_boundaries.py` is updated for deleted modules | Pass |
| Tunables go in settings | Retired keys move to `RETIRED_SETTINGS` | Pass |
| Docs change with the code | Docs updated in the same phase; `check_docs.py` | Pass |
| Privacy and paths | No private file opened | Pass |
| Ask before raising the version | Asked after the final QC | Pass |

## Phases

1. **A (local)**: delete caches and the folders the tests left in `%TEMP%`.
2. **B (junk and stale text)**: tracked junk, superseded history, `agent-rules/`, path references, the runbook instruction that overwrites private files.
3. **C (dead code and test junk)**: dead parameters, alias, strings, JS check, tags; tests that leak temporary folders.
4. **D (retired features)**: D2 settings and names, D3 `useHubVenv`, D4 legacy task, D5 `install_bitnet.ps1`, then D1 write approvals; regenerate baselines.
5. **E (docs)**: client rules, merge `parent-child-architecture.md`, Gemini template, spec status lines.
6. **F (outside the repository)**: deny list, then remote branches.

## Project Structure

### Documentation (this feature)

```text
specs/013-repo-cleanup/
├── spec.md
├── plan.md
└── tasks.md
```

### Source Code (repository root)

Touched areas: `src/batonworks/{flow,app,hub,core,llm,ops,desktop}`, `scripts/`, `tests/`, `docs/`, `config/`, `.specify/`, `.claude/settings.json`, `.gitattributes`.

**Structure Decision**: removals and small edits only; no new module.

## Risks & Mitigation

| Risk | Mitigation |
|---|---|
| A removed item is still used | Each removal is checked with `git grep` first; tests and `package_qc.py` after each phase |
| Old job store with waiting writes | One-time migration: expire, then drop; tested with a legacy fixture |
| Surface baselines change | Regenerated with `tests.surface_capture` and the diff reviewed |
| Remote branches deleted by mistake | Re-check `git branch -r --merged origin/master` right before; the single unmerged branch is the only exception and was confirmed obsolete |

## Complexity Tracking

No violation to justify.
