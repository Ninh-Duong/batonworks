# Specification Quality Checklist: Playbook standard and weakness fixes

## Content Quality

- [x] CHK001 Each user story states why it has its priority and how to test it alone.
- [x] CHK002 Requirements describe behavior, not implementation detail beyond the files that own it.
- [x] CHK003 All text is English, with repository-relative paths and placeholders only.

## Requirement Completeness

- [x] CHK004 No `[NEEDS CLARIFICATION]` markers remain; the two open choices are recorded under Clarifications.
- [x] CHK005 Every functional requirement maps to an acceptance scenario or an acceptance criterion.
- [x] CHK006 Edge cases cover access errors in optional stages, restored plans, monorepo paths and the new window check.
- [x] CHK007 Work that needs new child capabilities is listed under Non-Goals.

## Feature Readiness

- [x] CHK008 Success criteria are measurable (counts of playbooks, scenarios, line reductions, QC results).
- [x] CHK009 No stage, decision or `when` line is renamed, so active plans and the surface baseline are unaffected.
- [x] CHK010 Every requirement uses only tools allowlisted in `config/hub.example.json`.

## Notes

- Verified against the code by an independent design review on 2026-12-06.
