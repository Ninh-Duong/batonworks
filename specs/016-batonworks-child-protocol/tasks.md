# Tasks: Batonworks Child Protocol (BCP) v1 and a health gate

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md) · **Branch**: `feat/016-batonworks-child-protocol`

`[T]` marks a test written first, which must fail before the code task that follows it. Every code phase ends with the same four gate tasks:
- **G1**: the changed tests pass: `uv run python scripts/run_tests.py --changed`, or the child repository's own tests.
- **G1b**: the health gate passes: `uv run python scripts/health_check.py`, or `--live <id>` in a child phase.
- **G2**: `/ponytail-review` of the phase diff, with valid findings fixed.
- **G3**: `uv run python scripts/package_qc.py` passes (in a child phase: the child's own checks plus `check_child.py <id>`), then a local commit.

Paths are relative to the repository root; `../mcp-*` is a sibling child repository. While the shared service runs, use `uv run --no-sync`.

## Phase P0 - Health gate on today's behavior (AC-8)

- [x] T001 [T] `tests/repo/test_health_check.py` (new): with a stubbed case runner, the table lists each case with PASS/FAIL and a duration; the exit code is non-zero when any case fails; `--case H5` runs one case; a case past its deadline is reported as FAIL `timeout`.
- [x] T002 `tests/fake_stdio_child.py`: add `FAKE_CHILD_SLOW_SECONDS` (named tool sleeps), `FAKE_CHILD_CRASH_ON` (exit on a named tool), `FAKE_CHILD_HUGE_BYTES` (large text result), each documented in its docstring.
- [x] T003 `scripts/health_check.py` (new): a temporary private and log folder, a `hub.json` with the fake children, the service started on a free loopback port, a client over HTTP and over the stdio bridge, cases H1–H10 (H2, H7, H8 and H9 assert today's behavior), `--case`, `--live <id>` (placeholder that refuses until P6), the table, and the exit code. Every case runs under `anyio.fail_after`.
- [x] T004 `scripts/smoke.py`: a timeout per check (`anyio.fail_after`) and a duration column; update its tests.
- [x] T005 `scripts/package_qc.py`: a `health check` step after the unit tests; `scripts/select_tests.py` maps the script to its test; `docs/packaging-and-qc.md` documents the gate.
- [x] T006 G1 · T007 G1b · T008 G2 · T009 G3 commit `feat(health): add the health gate`.

## Phase P1 - Standard, schemas, core module (AC-1)

- [x] T010 [T] `tests/core/test_child_protocol.py` (new): a valid manifest parses; bad cases are rejected with a named reason (unknown kind, a `write` without `writes`, a `baton_` tool key, a bad protocol); `check_against_tools` reports a missing tool, a read tool without `readOnlyHint`, and an unknown `cache.sync_tool`; the result schema accepts the examples in `data-model.md` and rejects `status: error` without `error`.
- [x] T011 `schemas/*.v1.json` (copied from `specs/016-…/contracts/`); `core/config.py` gains `SCHEMAS_ROOT`.
- [x] T012 `src/batonworks/core/child_protocol.py` (new): vocabularies, `RESERVED_TOOLS`, `load_schema`, `parse_manifest`, `check_against_tools`, the `Manifest` and `ToolMeaning` dataclasses.
- [x] T013 `docs/child-protocol.md` (new): the standard. `docs/child-mcp-compatibility.md` keeps only the Hub-side config notes and links to it. Link it from `AGENTS.md` and `docs/adding-a-child-mcp.md`.
- [x] T014 G1 · T015 G1b · T016 G2 · T017 G3 commit `feat(protocol): define BCP v1 and its schemas`.

## Phase P2 - Probe, protocol states, registry (AC-2, AC-3)

- [x] T020 [T] `tests/hub/test_protocol_probe.py` (new):
  - a marker plus a valid describe gives `compliant`;
  - no marker and no legacy file gives `rejected no_marker`;
  - a describe timeout gives the fallback;
  - an invalid manifest gives `rejected invalid_manifest`;
  - `list_changed` re-probes;
  - the probe never raises;
  - audit events carry names only.
- [x] T021 [T] `tests/hub/test_server_protocol.py` (new):
  - `baton_*` tools are never routed;
  - a pending or rejected child's tools are blocked;
  - each exposed tool carries `meta["batonworks/tool"]`;
  - `hub__status` and the dashboard status show `protocol`;
  - a manifest change is pinned and audited.
- [x] T022 `src/batonworks/hub/children/protocol_probe.py` (new) and `src/batonworks/hub/manifests.py` (new, `ManifestRegistry`).
- [x] T023 `hub/children/child_lifecycle.py`: schedule the probe and rebuild routes when it finishes. `hub/server.py`: `_blocked_tool_reason`, `_public_tool` meta, status fields. `hub/tool_pins.py`: the manifest hash.
- [x] T024 `core/settings.py`: `children.describeTimeoutSeconds` and `children.protocolMode` (`legacy`/`strict`, default `legacy`); docs in `docs/settings.md`; events in `docs/security-and-logging.md`.
- [x] T025 `tests/contract_baseline/*.json`: accept only the declared additions. `scripts/health_check.py`: H2 asserts the states and H7 asserts the re-probe.
- [x] T026 G1 · T027 G1b · T028 G2 · T029 G3 commit `feat(hub): probe children for BCP and track protocol state`.

## Phase P3 - Legacy manifests (AC-4)

- [x] T030 [T] `tests/repo/test_legacy_manifests.py` (new): every default child has `contracts/<id>/manifest.json`; each one validates; every allowlisted tool is described; every `cache.sync_tool` is a described tool.
- [x] T031 `contracts/{mcp-server-logs,mcp-jira-sync,mcp-pr-companion,mcp-read-source,mcp-sqlserver}/manifest.json` (new), written from the research R2 map.
- [x] T032 `scripts/check_rules.py`: validate the manifests. `contracts/README.md`: the fourth file. `scripts/check_docs.py`: config and contract sync.
- [x] T033 `hub/children/protocol_probe.py`: load the legacy file; a child's own describe wins over it. The five children report `legacy` in tests.
- [x] T034 G1 · T035 G1b · T036 G2 · T037 G3 commit `feat(contracts): legacy BCP manifests for the default children`.

## Phase P4 - Remove child names from code (AC-5, AC-2)

- [x] T040 [T] `tests/repo/test_no_child_names.py` (new): no child tool name or `<prefix>__` literal appears in `src/batonworks/hub/planning/`, `core/tool_meta.py`, `hub/server.py` or `agents/`.
- [x] T041 [T] `tests/hub/test_scope_rules.py` (new): each scope checker (`bind`, `window`, `limit`, `nonempty`, `enum`, `path_gate`, `requires_prior`) passes and fails with today's messages.
- [x] T042 `core/tool_meta.py`: `tool_meaning`, `is_cache_refresh`, `is_freshness` and `is_probe` replace `CACHE_SYNC_TOOLS`, `CONTINUE_REFRESH_TOOLS` and `PROBE_TOOLS`. `hub/server.py` (probe timeout) and `hub/planning/policy.py` (continue refresh) use them.
- [x] T043 `hub/planning/workflow_scope.py`: one table-driven `check_scope` over `meaning.scope`; the entity-based exceptions for `project` and `issue_key`.
- [x] T044 `hub/planning/workflow.py`, `workflow_runtime.py`, `workflow_definition.py`: receipts, evidence, auto sync and unlocked paths read from the meaning (the `legacy_parser` path for callers).
- [x] T045 `agents/rules.py`, `agents/readers.py`: server IDs and the sync tool come from the tool meta; update `tests/agents/*`.
- [x] T046 `scripts/health_check.py`: H3 asserts scope, auto sync and write refusal on a fake child that the Hub code does not know. The existing workflow and playbook tests must pass unchanged.
  - Done as built: H3 checks an unknown BCP child's declared cache sync (named in Hub terms, refused unless planned). Scope and auto sync run only inside a playbook workflow, and playbooks are repo files, so they are checked offline through the meaning in `tests/hub/test_scope_rules.py` and the workflow tests (`tests/helpers/workflow.py` builds their meanings from the kept manifests).
- [x] T047 G1 · T048 G1b · T049 G2 · T050 G3 commit `refactor(hub): read tool meaning from manifests, not names`.

## Phase P5 - Envelope and output tool (AC-6)

- [x] T051 [T] `tests/core/test_normalize_result.py` (new): a native envelope is kept; a plain text result is wrapped; an `isError` result gives `status: error`; a truncation note gives `total: null`.
- [x] T052 [T] `tests/hub/test_full_results_fetch.py` (new): `hub__get_full_result` pages through `baton_fetch` within limits; an expired ref reports `not_found`; a legacy child uses the stored result as today.
- [x] T053 `core/child_protocol.py`: `normalize_result`. `hub/results/runtime.py` and `hub/planning/workflow_runtime.py`: receipts store normalized fields and evidence IDs prefixed with the server.
- [x] T054 `hub/results/full_results.py`: fetch through `baton_fetch`. `hub/results/shape.py` and `condense.py`: condense `data` only and keep `status`, `page` and `evidence`.
  - Done as built: condensing already rewrites only the text blocks, so `structuredContent` and the envelope summary in `_meta["batonworks/result"]` stay whole; `shape.py` and `condense.py` needed no change.
- [x] T055 `scripts/health_check.py`: H8 and H9 assert the new behavior. Docs: `docs/child-protocol.md` (envelope use) and `docs/reference.md`.
- [x] T056 G1 · T057 G1b · T058 G2 · T059 G3 commit `feat(results): normalize child results and page through baton_fetch`.

## Phase P6 - Template child, checker, smoke (AC-7)

- [x] T060 [T] `tests/repo/test_check_child.py` (new): the template passes; each broken mode (`bad_manifest`, `no_marker`, a read without `readOnlyHint`, a bad envelope) fails with a named reason.
- [x] T061 `templates/child-mcp/server.py` and `README.md` (new): a compliant child with the health modes.
- [x] T062 `scripts/check_child.py` (new): runs on `<server-id>` or `--command`.
- [x] T063 `scripts/health_check.py`: switch the fakes to the template; enable `--live <id>`. `scripts/smoke.py`: use `baton_health connection` for compliant children. *Deviation:* the fake children stay (they model hangs, crashes and tool changes the template does not); the template joins them and H2 asserts it `compliant`. `--live <id>` runs `scripts/check_child.py <id>`. Clients never see `baton_*` tools, so `smoke.py` calls each exposed tool whose meaning is `kind: check` and needs no arguments, and passes it on envelope status `ok`. The H1 startup wait rose from 3 s to 6 s: seven Python children importing `mcp` at once took longer than 3 s on Windows.
- [x] T064 Docs: `docs/adding-a-child-mcp.md` (start from the template, run the checker) and the quickstart text in `docs/child-protocol.md`.
- [x] T065 G1 · T066 G1b · T067 G2 · T068 G3 commit `feat(protocol): template child and conformance checker`.

## Phase P7 - `../mcp-server-logs` (TypeScript) (AC-9)

- [x] T070 Read its `AGENTS.md`; create branch `feat/016-batonworks-child-protocol`.
- [x] T071 [T] Its tests for the marker, `baton_describe` (equal to the Hub's legacy manifest), `baton_health` (both checks), `baton_fetch` (paging, `not_found`), and the envelope on each domain tool.
- [x] T072 Implement them; `config_status` stays as an alias; the text summary is unchanged.
- [x] T073 G1 (its tests) · T074 G1b `--live mcp-server-logs` · T075 G2 · T076 G3 (its checks + `check_child.py`) commit in the child repo. *Notes:* child commit `85baf5f`, 127 tests, `check_child` PASS (offline and `--live`). The child's `npm run check:package` fails on its preflight before and after this change (no OpenObserve reach here), so it is not a regression. The checker now skips `openWorldHint` tools, so it never calls upstream, and a call timeout is a FAIL line, not a crash.

## Phase P8 - `../mcp-jira-sync` (Python) (AC-9)

- [x] T080–T086: same steps as P7. The manifest declares `read_ticket`'s `cache` with `sync_tool: sync_ticket`. *Notes:* child commit `67b4836`, 54 tests on Python 3.12 and on Python 3.10 with mcp 1.x and 2.x, `check_child` PASS (offline and `--live`). Every jira tool reaches Jira (`openWorldHint`), so the checker calls none of them and the child's own tests cover the envelope. `hub-requirements.json` gained the group id `jira_account`. The repo asks for a GitHub noreply author and the local git email is not one, so the commit uses the noreply address already in its history for that one commit (`git -c`); git config is unchanged.

## Phase P9 - `../mcp-pr-companion` (TypeScript) (AC-9)

- [x] T090–T096: same steps as P7. The PR readers declare `writes: local_cache`, and `get_pr_sync_status` declares `freshness: true`. *Notes:* child commit `d4563c2`, 26 test files, `check_child` PASS (offline and `--live`). `get_pr_sync_status` may sync, so it is not `readOnlyHint`, and the strict tools check would have rejected it. A `freshness: true` tool is now exempt from the read-only rule (`check_against_tools`, docs/child-protocol.md); it is still not a cache refresh.

## Phase P10 - `../mcp-read-source` (Python) (AC-9)

- [x] T100–T106: same steps as P7. `callers`, `search` and `trace` return `file` evidence; `callers` declares `unlocks: file_path`. *Notes:* child commit `e6a3424`, 72 tests, `check_child` PASS (offline and `--live`). Every tool whose manifest declares `file` evidence returns it. `source__index` is now `kind: list` without `writes`, in both manifests. Its old meaning, `write local_files`, clashed with its `readOnlyHint` under the strict check, and making it a write would have broken `change-review`. Every gated source read refreshes the same ai-context, and `force=true` stays refused (`forces_a_sync`). Found on the way and fixed in `f7f6686`: an envelope in `structuredContent` had stopped condensing and scope reading of the text JSON.

## Phase P11 - `../mcp-sqlserver` (C#) (AC-9)

- [x] T110–T116: same steps as P7; `config_status` stays as an alias. *Notes:* child commit `b422fd5` (with ADR 0005), 351 tests, `check_child` PASS on a fresh build published to a temp folder. `--live mcp-sqlserver` waits for the next service restart: the running shared service holds `publish/McpSqlServer.exe`, so `prepare` cannot replace it now, and this run stops only processes it started.

## Phase P12 - Remove legacy mode (AC-3, AC-10)

- [x] T120 [T] `tests/hub/test_protocol_probe.py`: in `strict` mode a child without a marker is `rejected`; no legacy file is read. `tests/repo/test_no_child_names.py` also covers `legacy_parser`.
- [x] T121 Delete `contracts/*/manifest.json`, the `legacy_parser` path and the `config_status` probe in `hub/children/config_sources.py` (the groups come from `baton_health`). The `children.protocolMode` default becomes `strict`.
- [x] T122 Child repositories: drop the `config_status` alias (one commit each, with their checks).
- [x] T123 Docs: `docs/adding-a-child-mcp.md`, `docs/child-mcp-compatibility.md`, `docs/client-rules.md` (only if agent behavior changed), `AGENTS.md`, `docs/architecture.md`, `docs/settings.md`; update `tests/contract_baseline`.
- [x] T124 G1 · T125 G1b (offline, plus `--live` for all five) · T126 G2 · T127 G3 commit `feat(protocol): require BCP v1 for every child`.
- [ ] T128 Final report to the maintainer; ask about the version (AGENTS.md) and about pushing.
