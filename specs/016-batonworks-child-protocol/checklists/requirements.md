# Checklist: Batonworks Child Protocol (BCP) v1 and a health gate

Traceability from [spec.md](../spec.md) to [tasks.md](../tasks.md). Tick an item only with its evidence (a test name, a gate output, or a commit).

## Acceptance criteria

| AC | Requirement(s) | Tasks | Evidence |
|---|---|---|---|
| AC-1 Standard doc, four schemas, one vocabulary module | FR-001..003 | T010–T013 | `tests/core/test_child_protocol.py` |
| AC-2 Unknown compliant child is routed with its manifest's rules | FR-010..014, FR-030, FR-033 | T020–T025, T040–T046 | `test_protocol_probe.py`, `test_server_protocol.py`, health H2/H3 |
| AC-3 Non-compliant child rejected with a reason, others unaffected | FR-012, FR-022 | T020, T021, T120, T121 | health H2; strict-mode test |
| AC-4 Legacy manifests keep existing behavior | FR-020, FR-021, FR-031, FR-032 | T030–T033 | `test_legacy_manifests.py`; existing suites unchanged |
| AC-5 No child names in planning, tool meta, server or agents | FR-030 | T040, T042–T045 | `test_no_child_names.py` |
| AC-6 Normalized results; `baton_fetch` paging | FR-040..042 | T051–T055 | `test_normalize_result.py`, `test_full_results_fetch.py`, health H8/H9 |
| AC-7 Checker, template child, smoke timeouts | FR-050..052 | T004, T060–T064 | `test_check_child.py` |
| AC-8 Health gate H1–H10 under 60 s, in package_qc | FR-060..062 | T001–T005, T025, T046, T055, T063 | gate output with durations |
| AC-9 Five children compliant | FR-070 | P7–P11 | `check_child.py` + `--live` PASS per child |
| AC-10 Legacy removed, docs match | FR-022, FR-071 | T120–T127 | `package_qc.py` (docs check) |

- [ ] AC-1 · [ ] AC-2 · [ ] AC-3 · [ ] AC-4 · [ ] AC-5 · [ ] AC-6 · [ ] AC-7 · [ ] AC-8 · [ ] AC-9 · [ ] AC-10

## Code standards (AGENTS.md)

- [ ] English only; no translated text in Python.
- [ ] Every function at most 50 lines; no duplicated block (`check_code_standards.py`).
- [ ] Each new module under `src/batonworks/` is imported by a test.
- [ ] Module boundaries hold (`tests/repo/test_module_boundaries.py`): `core/child_protocol.py` imports no other part; `agents` reads meaning from the tool meta only.
- [ ] New tunables live in `core/settings.py` and `docs/settings.md`.
- [ ] Docs change with code (`check_docs.py` passes in every phase).
- [ ] `/ponytail-review` ran on every code phase diff, with its valid findings fixed.

## Tests and gates

- [ ] Every `[T]` test failed before its code task and passes after it.
- [ ] G1, G1b, G2 and G3 recorded for P0–P12.
- [ ] Coverage stays at or above 85%.
- [ ] Each child suite is green in P7–P11.

## Security and error handling

- [ ] Manifest text is redacted and pinned; a change is audited under `security.toolPinMode`.
- [ ] Audit events carry names and reason codes only, never values or paths.
- [ ] `baton_*` tools are never visible to clients or agents.
- [ ] The allowlist still decides exposure; a manifest cannot expose a tool on its own.
- [ ] Every probe and every fetch is bounded by a setting timeout and never raises into the tool-call path.
- [ ] The health check never prints the service token or reads child secret files.

## Performance and non-blocking

- [ ] H5: `hub__status` median under 500 ms during a slow call; a hung call ends at `timeoutSeconds`.
- [ ] H1: the Hub serves within the startup wait while a child hangs on initialize.
- [ ] H4: a batch on a slow child takes about its slowest call.
- [ ] The offline health gate finishes in under 60 s.
