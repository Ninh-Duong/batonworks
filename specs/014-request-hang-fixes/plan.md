# Implementation Plan: Stop requests from looking hung or being blocked

**Spec**: [spec.md](spec.md) · **Branch**: `feat/014-015-hang-fixes-rule-hierarchy` · **Date**: 2026-12-14

## Summary

Seven small, independent changes, in five phases. Everything reuses existing code paths: the `ChildOptions` progress relay, the `RETIRED_SETTINGS` mechanism, the `service.json` pattern that already carries `port`, and the existing `tool.call.*` audit events. No new module is added except one small class in the leaf module `core/progress.py`.

## Research: what the code says (changes the spec in four places)

These findings come from reading the code, and they correct the first survey.

| Finding | Evidence | Effect on the spec |
|---|---|---|
| In a batch, the per-child semaphore wraps the child call, and the 60 s clock (`anyio.fail_after`) sits inside `_call_child`. The clock already starts after the slot. | `hub/batch.py:130-132`, `hub/server.py:526-528` | FR-021 is already true for batch items. The real gaps are: default `batch.maxPerChild = 8` equals `batch.maxCalls`, so it never limits; and a call outside a batch has no limit at all. The limit moves from `run_batch` to one shared per-child limiter in the runtime. |
| The workflow lock is deliberate serialization: stage checks, the prerequisite rule (`after`), the receipt budget and `blocked` transitions all assume ordered calls. Parallel dependent calls succeed today only because the lock makes them wait. Logs show 1 refusal in 8 days. | `hub/planning/workflow.py:141-188`, `workflow_runtime.py:118-143`, `hub.workflow.refused` count | FR-010 (release the lock during the child call) is dropped: it would refuse a dependent call that today waits and then passes. Instead the wait is raised to cover the slowest holder, and the refusal gets a reason and `retry_after`. |
| The bridge process does not load the Hub config; it reads only `service.json` (host, port, token). Its tunables are module constants from `BridgeSettings()` defaults. The service already writes `port` from settings into `service.json`. | `hub/bridge.py:25-28`, `hub/service_config.py:36-66` | FR-050 follows the `port` pattern: the service writes the bridge block into `service.json`; the bridge reads it. |
| `flow.engine.start()` awaits `_plan_and_continue`, and its cancel handler abandons the run if the caller gives up. Moving planning to a background task changes the run lifecycle (`_planning` slots, `_tasks`, cancel semantics). No flow run exists in the logs. | `flow/engine.py:170-205` | FR-041 (return `run_id` at once) is deferred. FR-040 (planner deadline) is a few lines and stays. |

## Technical context

- Python 3.12, asyncio, `anyio`, MCP SDK 2.2.0, `httpx2`. No new dependency.
- Boundaries (`AGENTS.md`): `core` imports no part; `hub` imports only `core`; `flow` imports `core`, `llm`, `agents`, `runners`; `app` wires. The heartbeat class lives in the leaf `core/progress.py` (already shared by the Hub and the bridge).
- Tunables are keys in `core/settings.py`, validated on load, documented in `docs/settings.md`; the contract baseline `tests/contract_baseline/settings.json` follows.

## Design

### Settings (all in `core/settings.py`)

| Key | Default | Min | Notes |
|---|---|---|---|
| `children.maxConcurrentCalls` | `4` | 1 | Calls one child serves at once, for every client and for batch items. Below `batch.maxCalls` (8), so it has an effect. The default is conservative and tuned later from the new `queue_ms` field. `sql` handles parallel calls well, so `1` or `2` would slow it. |
| `children.probeTimeoutSeconds` | `15` | >0 | Call timeout for the probe tools; the lower of this and the child's `timeoutSeconds` applies. The probe tools are a constant `PROBE_TOOLS` in `core/tool_meta.py` (the four `*check_connection` tools and `logs__list_openobserve_organizations`), not a setting: a tool list is not a tunable. Evidence: sql check 60 s x3, org listing 55 s x2; `logs__list_openobserve_services` stays out because it ran 17 s legitimately. |
| `protocol.progressHeartbeatSeconds` | `5` | 0 | `0` turns the heartbeat off. |
| `flow.plannerTimeoutSeconds` | `90` | >0 | Deadline of one Planner run. |
| `bridge.readTimeoutSeconds` | `360` | >0 | Read timeout of a bridged call: above the workflow wait (180 s) plus a batch deadline (120 s) plus margin. |
| `policy.workflowLockTimeoutSeconds` | `30` -> `180` | existing | Existing key, new default. Covers the slowest holder: a batch of 120 s, or a ticket read, sync and read chain. |
| `batch.maxPerChild` | retired | n/a | Added to `RETIRED_SETTINGS["batch"]`: a config that still sets it loads with one warning. |

### P0a - BitNet guard, `continue_from`, audit of Hub tools

- `hub/planning/hub_plan.py`
  - `_confirm_and_execution` returns a third value, `playbook_confirmed` (true when a token was redeemed and the playbook was part of the offer). `need_pb` becomes `not continuing and valid_task and needs_confirmation(...)` (FR-003).
  - `_assist_plan(arguments, skip)`: `skip = internal or playbook_confirmed`; returns `(arguments, "off")` when `skip` (FR-001, FR-002).
- `hub/server.py`
  - New method `_audited(tool, request_id, call)` writing `tool.call.started`, then `tool.call.succeeded` or `tool.call.failed` (`error_type` `ToolError` for an error result, the exception type otherwise) with `duration_ms`, `feature: hub`, `server: batonworks`.
  - `call_tool` wraps `hub__plan` and `hub__workflow`; `create_mcp_server.call_tool` wraps the provider tools (`flow__*`, job tools) with `runtime._audited` (FR-060). `hub__status`, kb and `hub__get_full_result` already audit.
- `hub/planning/workflow.py`: `class WorkflowBusy(WorkflowError)`, raised by `_idle`.
- `hub/planning/workflow_runtime.py`: `_workflow_refusal(workflow, message, request_id, *, reason, retry_after=None)` writes `reason` and `retry_after` to `hub.workflow.refused` and adds `Retry after N s.` to the message. Reasons: `busy` (lock timeout or `WorkflowBusy`), `policy` (everything else). `retry_after` is `5` for `busy` (FR-011).
- Tests: `tests/hub/test_policy.py` and `tests/hub/test_plan_confirm.py` (assistant not called for an internal session, nor after "none"; `continue_from` makes no playbook offer); new `tests/hub/test_audited_tools.py` (events for plan, workflow, a provider tool, success and failure).
- Docs: `docs/usage-policy.md` (continuation, BitNet guard), `docs/bitnet.md:8`, `docs/security-and-logging.md` (events for Hub tools, `hub.workflow.refused` fields).

### P0b - plan lock wait (revised)

- Default `policy.workflowLockTimeoutSeconds` 30 -> 180 in `core/settings.py`; `docs/settings.md`, `docs/usage-policy.md` say the wait is long on purpose (calls on one workflow plan run one at a time) and that the heartbeat covers it.
- `_call_planned` and `_call_batch` pass `reason="busy"` on `TimeoutError`.
- Tests: `tests/hub/test_policy.py` or a workflow runtime test: two calls on one plan, the second waits and then runs; a lock held past the timeout refuses with `busy` and `retry_after`; `report` during a call is refused with `busy`.

### P0c - per-child limit, slot wait, probe timeout

- `hub/server.py`
  - `self._child_slots: dict[str, asyncio.Semaphore]`, filled lazily with `maxConcurrentCalls`.
  - `async def _child_slot(route, call)`: waits for the slot for at most the child's `timeoutSeconds` (`asyncio.wait_for(sem.acquire(), ...)`); a timeout raises `ChildBusy(server_id, waited_s)`; the wait goes to `call.queue_ms`.
  - `_call_child` takes the slot, then `anyio.fail_after(timeout)`, where `timeout = min(server timeout, probeTimeoutSeconds)` if the tool is in `PROBE_TOOLS`. The result cache's shared call and the client's retry rules are unchanged: only a call that really reaches the child takes a slot.
  - `call_child_tool` handles `ChildBusy`: audit `tool.call.failed` with `error_type=QueueTimeout`, result `Child MCP <id> is busy: this call waited <n> s for a free slot. Retry shortly. request_id=<id>`.
  - `ChildCallState` gets `queue_ms`; `_complete_call` writes it when it is above 0 (FR-021).
- `hub/batch.py`: delete the local semaphore and the `per_child` argument of `run_batch`; delete `BatchSettings.max_per_child`.
- `core/settings.py`: the new keys, `RETIRED_SETTINGS["batch"] = ("maxPerChild",)`, minimums.
- Tests: new `tests/hub/test_child_limits.py` (fake child with a gate: at most N at once for single and batch calls; slot wait is not counted by the child timeout; a call waiting past `timeoutSeconds` fails with `QueueTimeout`; a probe tool times out at 15 s while an ordinary read keeps 60 s; `queue_ms` on the audit line); `tests/core/test_settings.py` (new keys, retired key warns, bad values refused); `tests/contract_baseline/settings.json`.
- Docs: `docs/settings.md` (new rows, retired row), `docs/batch.md:40`, `docs/security-and-logging.md` (`queue_ms`, `QueueTimeout`).

### P0d - heartbeat

- `core/progress.py`: `class Heartbeat(send, interval)`.
  - `forward(progress, total, message)`: the child's own progress; sent as it is; records the time and the highest value.
  - `notify(message, total=None)`: sends `max(last, counter) + 1`, so values only grow.
  - `async with heartbeat:` starts a ticker task when `send` is set and `interval > 0`; each tick sends `notify("<label>: still running, <n> s")` unless a progress was sent within the interval; the task is cancelled on exit; send errors are swallowed (the client left).
- `hub/server.py`
  - `ChildOptions` gets a third field `beat: Heartbeat | None`; `_child_options(ctx, params, interval)` builds it and uses `beat.forward` as `progress`.
  - `call_tool` wraps `_call_planned` and `_call_batch` in the heartbeat context, so the wait for the plan lock is covered too. `hub__batch` now builds `ChildOptions` as well.
- `hub/batch.py`, `hub/planning/workflow_runtime.py`: `run_batch(..., on_done)` calls `on_done(item)` as each item ends; `_call_batch_core` passes a callback that sends `<tool> finished, <n> left` through `beat.notify` (FR-030).
- Tests: new `tests/core/test_progress_heartbeat.py` (fake clock and sender: ticks, no ticks without a token or with interval 0, child progress suppresses a tick, values strictly increase, errors swallowed, task cancelled on exit); `tests/hub/test_batch.py` (per-item message).
- Docs: `docs/settings.md`, `docs/batch.md`.

### P0e - planner deadline and bridge read timeout

- `flow/engine.py`: `_plan_and_continue` runs `asyncio.wait_for(self.planner(plan_request), self.planner_timeout)`. `TimeoutError` becomes the existing planning-failed ending with the text `The Planner did not answer within <n> s (planner_timeout). Try again, or check its model in config/private/agents.json.` The constructor takes `planner_timeout` and `app/flow_wiring.py` passes `settings.flow.planner_timeout_seconds`. Follow-up Planner calls get the same deadline (`_follow_up`).
- Bridge
  - `core/settings.py`: `BridgeSettings.read_timeout_seconds = 360.0`.
  - `hub/service_config.py`: `ServiceConfig` gets `bridge: BridgeSettings`. The service (`create=True`) writes the three bridge values into `service.json` under `bridge`, like it writes `port`; a reader that finds none uses the defaults.
  - `hub/bridge.py`: `hub_http_client(token, bridge=BridgeSettings(), *, read_timeout=...)` builds `httpx2.Timeout(connect, read=read_timeout)`; `serve_bridge` uses the file's values for the `remote` client; the presence stream keeps `read=None`.
- Tests: `tests/flow/test_engine*.py` (sleeping planner stub past the deadline: planning-failed ending, reason text); `tests/hub/test_service_config.py` (bridge block written and read, absent block gives defaults, bad values refused); `tests/hub/test_bridge.py` (the remote client has the read timeout, the presence client has none; a stub that never answers fails within the timeout using a short test value).
- Docs: `docs/settings.md` (`flow.plannerTimeoutSeconds`, `bridge.readTimeoutSeconds`, and the corrected `bridge.connectTimeoutSeconds`: connect and write timeout of the bridge's HTTP client, not a per-request timeout), `docs/agents-and-pipelines.md` (deadline), `docs/operations/shared-agent-hub.md` if it lists bridge tunables.

## Phase order and exit criteria

Each phase ends with `uv run python scripts/run_tests.py --changed`, `/ponytail-review` on its diff, fixes, `package_qc.py`, and one commit.

| Phase | Depends on | Exit |
|---|---|---|
| P0a | none | AC-4, AC-8 |
| P0b | P0a (`WorkflowBusy`, refusal fields) | AC-3 |
| P0c | none | AC-2, AC-5 |
| P0d | P0b (the heartbeat covers the lock wait) | AC-1 |
| P0e | none | AC-6 (deadline part), AC-7 |
| Close | all | AC-9: `package_qc.py`, `smoke.py`, docs checked |

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| `maxConcurrentCalls = 4` slows a child that handles parallel calls well | It is a setting; `queue_ms` and `duration_ms` in the audit show the effect; the retired `batch.maxPerChild` loads without error. |
| A heartbeat value below a child's own progress value | `notify` uses `max(last child value, counter) + 1`. A child that later restarts its counter is a child-side issue, not fixed here. |
| The 180 s lock wait looks like a hang | The heartbeat covers it; `hub__workflow status` stays instant and shows `busy`. |
| A bridge started before the Hub wrote the new `bridge` block | Defaults apply; the block appears at the next Hub start. |
| A slot is never released after a cancel | The slot is taken with `async with`, so cancellation releases it; a test cancels a waiting and a running call. |
| `hub__plan` audit adds a write on the call path | The audit log write is the one synchronous write the standards allow; no new work is added. |

## Out of scope (recorded)

Recycling a child, bridge reconnect-and-repeat, returning the `run_id` before planning, running calls of one workflow plan in parallel. Revisit with evidence.
