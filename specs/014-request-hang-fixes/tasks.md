# Tasks: Stop requests from looking hung or being blocked

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md) · **Branch**: `feat/014-015-hang-fixes-rule-hierarchy`

Conventions: `[T]` writes a test first (it must fail before the code task); every phase ends with the same three gate tasks. Paths are relative to the repo root. "Plan §" points to the matching section of `plan.md`.

## Phase P0a - BitNet guard, `continue_from`, audit of Hub tools (AC-4, AC-8)

- [x] T001 [T] `tests/hub/test_plan_confirm.py`: `continue_from` with a known previous plan returns no playbook offer, with `confirmPlaybook: always` (FR-003).
- [x] T002 [T] `tests/hub/test_policy.py`: `_assist_plan` is not called for an internal session, and not after a confirm token redeemed with the "none" choice; it is still called when no playbook confirmation happened (FR-001, FR-002).
- [x] T003 `src/batonworks/hub/planning/hub_plan.py`: `need_pb` gets `not continuing`; `_confirm_and_execution` returns `playbook_confirmed` as a third value; `_create_plan` passes `skip = internal or playbook_confirmed` to `_assist_plan`, which returns `(arguments, "off")` when `skip` (Plan §P0a).
- [x] T004 [T] `tests/hub/test_audited_tools.py` (new): `hub__plan`, `hub__workflow` and a fake provider tool each write `tool.call.started` and `tool.call.succeeded` with the same request ID and `duration_ms`; an error result and a raised exception write `tool.call.failed` with `error_type` (FR-060).
- [x] T005 `src/batonworks/hub/server.py`: add `HubRuntime._audited(tool, request_id, call)`; wrap `hub__plan` and `hub__workflow` in `call_tool`; wrap the provider path in `create_mcp_server.call_tool` (Plan §P0a).
- [x] T006 [T] `tests/hub/test_policy.py` (or the workflow runtime test file): a refused workflow call writes `hub.workflow.refused` with `reason` and, for `busy`, `retry_after`, and no task text; the refusal message ends with `Retry after N s.` (FR-011).
- [x] T007 `src/batonworks/hub/planning/workflow.py`: add `class WorkflowBusy(WorkflowError)`; `_idle` raises it for "Calls are active".
- [x] T008 `src/batonworks/hub/planning/workflow_runtime.py`: `_workflow_refusal(..., reason, retry_after=None)` writes both to the audit event and the message; `_workflow_operation` maps `WorkflowBusy` to `busy`; the two `TimeoutError` handlers pass `busy`; other refusals pass `policy`.
- [x] T009 Docs: `docs/usage-policy.md` (continuation skips the playbook confirmation; BitNet never runs for an internal session or after "none"), `docs/bitnet.md` (line 8 now true), `docs/security-and-logging.md` (`tool.call.*` for Hub tools; `hub.workflow.refused` fields `reason`, `retry_after`).
- [x] T010 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T011 Gate: `/ponytail-review` on the phase diff; fix valid findings.
- [x] T012 Gate: `uv run python scripts/package_qc.py` passes; commit `fix(hub): guard BitNet plan assist, skip re-confirm on continue_from, audit Hub tools`.

## Phase P0b - Plan lock wait (AC-3)

- [x] T020 [T] Workflow runtime test: two calls on one workflow plan; the second waits for the first and then runs (fake child with a gate and a fake lock timeout of a few seconds) (FR-010).
- [x] T021 [T] Same file: a lock held past the timeout refuses the waiting call with `busy` and `retry_after`; `report` while a call runs is refused at once with `busy` (FR-011).
- [x] T022 `src/batonworks/core/settings.py`: `PolicySettings.workflow_lock_timeout_seconds` default `30.0` -> `180.0`; update the comment. Update `tests/contract_baseline/settings.json` and any default assertion in `tests/core/test_settings.py`.
- [x] T023 Docs: `docs/settings.md` (new default and the reason), `docs/usage-policy.md` (calls on one workflow plan run one at a time; the wait is long on purpose).
- [x] T024 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T025 Gate: `/ponytail-review` on the phase diff; fix valid findings.
- [x] T026 Gate: `uv run python scripts/package_qc.py` passes; commit `fix(hub): wait longer for the workflow lock and say why a call is refused`.

## Phase P0c - Per-child limit, slot wait, probe timeout (AC-2, AC-5)

- [x] T030 [T] `tests/core/test_settings.py`: `children.maxConcurrentCalls` default 4, minimum 1; `children.probeTimeoutSeconds` default 15; a config with `batch.maxPerChild` loads with one warning; `BatchSettings` has no `max_per_child` (FR-020, FR-022).
- [x] T031 `src/batonworks/core/settings.py`: add the two `ChildrenSettings` fields and the minimum; remove `BatchSettings.max_per_child`; add `RETIRED_SETTINGS["batch"] = ("maxPerChild",)`. Update `tests/contract_baseline/settings.json`.
- [x] T032 `src/batonworks/core/tool_meta.py`: add `PROBE_TOOLS` (four `*check_connection` tools and `logs__list_openobserve_organizations`).
- [x] T033 [T] `tests/hub/test_child_limits.py` (new): with a gated fake child and limit 2, five calls (single, then batch) never run more than two at once; the child timeout does not count the slot wait (call waits 40 s on a fake clock, runs 5 s, succeeds); a wait past the child timeout fails with `QueueTimeout`; a cancelled waiting call and a cancelled running call both free their slot (FR-020, FR-021).
- [x] T034 [T] Same file: a `PROBE_TOOLS` call to a silent child fails at the probe timeout, an ordinary read keeps the child timeout; the audit line carries `queue_ms` when the call waited (FR-021, FR-022).
- [x] T035 `src/batonworks/hub/server.py`: `self._child_slots`, `_child_slot(route, call)` with the bounded wait and `ChildBusy`; `_call_child` takes the slot and applies `min(timeout, probe)` for `PROBE_TOOLS`; thread `ChildCallState` through `_invoke_child` and `_call_child`; `_complete_call` writes `queue_ms`; `call_child_tool` handles `ChildBusy` (Plan §P0c).
- [x] T036 `src/batonworks/hub/batch.py`: remove the local semaphore and the `per_child` argument of `run_batch`; update `_run_reserved_batch` and the existing batch tests that pass `per_child`.
- [x] T037 Docs: `docs/settings.md` (new rows, retired `batch.maxPerChild`), `docs/batch.md:40`, `docs/security-and-logging.md` (`queue_ms`, `error_type=QueueTimeout`).
- [x] T038 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T039 Gate: `/ponytail-review` on the phase diff; fix valid findings.
- [x] T040 Gate: `uv run python scripts/package_qc.py` passes; commit `feat(hub): limit concurrent calls per child, fail probes fast, audit queue wait`.

## Phase P0d - Heartbeat (AC-1)

- [x] T050 [T] `tests/core/test_progress_heartbeat.py` (new): on a fake clock and a recording sender - ticks every interval; no ticks without a sender or with interval 0; a child progress inside the interval suppresses a tick; sent values strictly increase, also after a child value; a failing sender is swallowed; the ticker task is cancelled on exit (FR-030).
- [x] T051 `src/batonworks/core/progress.py`: add `class Heartbeat` with `forward`, `notify` and the async context manager (Plan §P0d).
- [x] T052 [T] `tests/core/test_settings.py`: `protocol.progressHeartbeatSeconds` default 5, minimum 0.
- [x] T053 `src/batonworks/core/settings.py`: add `ProtocolSettings.progress_heartbeat_seconds`; update `tests/contract_baseline/settings.json`.
- [x] T054 [T] `tests/hub/test_server_calls.py`: a child call with a progress token sends at least two heartbeats while a fake child runs 12 s; without a token it sends none (AC-1).
- [x] T055 `src/batonworks/hub/server.py`: `ChildOptions.beat`; `_child_options(ctx, params, interval)` builds it and uses `beat.forward`; `call_tool` wraps `_call_planned` and `_call_batch` in the heartbeat context; `hub__batch` builds `ChildOptions` too.
- [x] T056 [T] `tests/hub/test_batch.py`: a batch of three fake calls ending at different times notifies `<tool> finished, <n> left` after each item (FR-030).
- [x] T057 `src/batonworks/hub/batch.py` and `src/batonworks/hub/planning/workflow_runtime.py`: `run_batch(..., on_done)`; `_call_batch_core` and `_call_batch` accept `options` and pass a callback that calls `beat.notify`.
- [x] T058 Docs: `docs/settings.md` (`protocol.progressHeartbeatSeconds`), `docs/batch.md` (progress while a batch runs).
- [x] T059 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T060 Gate: `/ponytail-review` on the phase diff; fix valid findings.
- [x] T061 Gate: `uv run python scripts/package_qc.py` passes; commit `feat(hub): send progress heartbeats while a call or batch runs`.

## Phase P0e - Planner deadline and bridge read timeout (AC-6, AC-7)

- [x] T070 [T] `tests/core/test_settings.py`: `flow.plannerTimeoutSeconds` default 90 (>0); `bridge.readTimeoutSeconds` default 360 (>0).
- [x] T071 `src/batonworks/core/settings.py`: add both keys; update `tests/contract_baseline/settings.json`.
- [x] T072 [T] Flow engine test (existing `tests/flow/` engine file): a Planner stub that sleeps past a short deadline ends the run in the planning-failed ending with a message naming `planner_timeout`; the same for the follow-up Planner call returns no questions (FR-040).
- [x] T073 `src/batonworks/flow/engine.py` and `src/batonworks/app/flow_wiring.py`: `planner_timeout` constructor argument from `settings.flow.planner_timeout_seconds`; `asyncio.wait_for` around `self.planner(...)` in `_plan_and_continue` and around the follow-up planner call.
- [x] T074 [T] `tests/hub/test_service_config.py`: the service writes the `bridge` block into `service.json`; a file without it gives the defaults; invalid values are refused (FR-050).
- [x] T075 `src/batonworks/hub/service_config.py` and `src/batonworks/app/service.py`: `ServiceConfig.bridge`; `load_service_config(..., bridge=settings.bridge)` writes it; readers parse it.
- [x] T076 [T] `tests/hub/test_bridge.py`: `hub_http_client` for the forwarding client has the read timeout; the presence client has none; a stub that never answers raises within a short test timeout (FR-050).
- [x] T077 `src/batonworks/hub/bridge.py`: `hub_http_client(token, bridge, *, read_timeout)`; `serve_bridge` uses the file's values; `_listen_once` keeps `read=None`; `src/batonworks/app/cli.py` keeps working with the default.
- [x] T078 Docs: `docs/settings.md` (the two new keys; corrected `bridge.connectTimeoutSeconds`: connect and write timeout of the bridge's HTTP client), `docs/agents-and-pipelines.md` (planner deadline), `docs/operations/shared-agent-hub.md` if it lists bridge tunables.
- [x] T079 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T080 Gate: `/ponytail-review` on the phase diff; fix valid findings.
- [x] T081 Gate: `uv run python scripts/package_qc.py` passes; commit `feat(flow,bridge): bound the Planner and the bridge read`.

## Phase Close (AC-9)

- [ ] T090 `/speckit-converge`: check the code against `spec.md`; fix gaps or record deviations in the spec.
- [ ] T091 `uv run python scripts/package_qc.py` and `uv run python scripts/smoke.py` pass (a smoke failure caused by a child or upstream outside the repo is reported, not fixed).
- [ ] T092 Update `specs/014-request-hang-fixes/spec.md` status to `Implemented`; commit.
