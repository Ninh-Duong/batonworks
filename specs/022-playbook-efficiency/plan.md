# Implementation Plan: Efficient playbooks

**Spec**: [spec.md](spec.md) · **Branch**: `feat/022-playbook-efficiency`

## Design

- **Workflow answers** (`hub/planning/workflow.py`, `workflow_runtime.py`): `Workflow.status(receipts=False)`; receipts keep every field in memory, so path gates and coverage do not change. Receipt IDs are `r1`, `r2`... within a plan.
- **Whole reads** (`hub/results/runtime.py`, `hub/results/condense.py`, `hub/batch.py`): decided from the manifest meaning, never from a tool name. New setting `results.wholeReadChars`.
- **Staged briefing** (`hub/planning/briefing.py`, new): the sections a plan may still have to tell (child contracts, included playbooks, the report standard) and the ones the active stage needs. A plan restored after a restart loads them again and may repeat one.
- **Plan assistance** (`hub/ext/bitnet/planner.py`): return the rule hints when they name a playbook.
- **Playbooks**: `log-errors` has five stages, `cache_list`, `cache_read`, `logs`, `warnings` and `source`; `logs` holds the request search, the service search and the service list, so the engine needs no new branching.

## Plan check (AGENTS.md)

`core` imports no other part; files are read off the event loop; a tunable is a setting with its documentation; no new dependency; docs change with the code.
