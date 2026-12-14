# Feature Specification: Stop requests from looking hung or being blocked

**Feature Branch**: `feat/014-015-hang-fixes-rule-hierarchy` (spec folder `014-request-hang-fixes`)
**Created**: `2026-12-14`
**Status**: `Implemented`
**Author**: Claude (agent), for the batonworks maintainer
**Input**: User report of 2026-12-14: "requests hang" and "workflows overlap". This feature covers the hang part. The overlap part (rule hierarchy and routing) is feature 015.

## 1. Executive Summary & Problem Statement

Clients of the Hub report requests that "hang". `logs/batonworks.jsonl` (1,984 events, 2026-12-06 to 2026-12-14) shows no lost request: all 499 audited `tool.call.started` events have a matching end event, and the longest call ended at the 60 s child timeout. What users feel as a hang is a mix of:

- **Silent waits.** The Hub sends no progress of its own, so a 13 to 60 s call looks frozen. `hub__plan`, `hub__workflow`, `flow__*` and job tools write no audit events, so these waits cannot be diagnosed.
- **Calls that wait for each other.** Batch items for one child finish together or in groups (batch 43: five `source__search` ended at about 35.8 s; batch 16: two log searches took 16.4 s and 32.7 s). The per-child cap (8) equals the batch size, so it limits nothing, and calls outside a batch have no cap at all, so the queue forms inside the child, where the 60 s clock is already running.
- **Slow failures.** `sql__check_connection` hit the full 60 s three times and `logs__list_openobserve_organizations` took 55 s twice.
- **A plan lock that gives up too early.** Calls on one workflow plan run one at a time on purpose (stage checks, prerequisites and the receipt budget assume ordered calls). A waiting call is refused after 30 s, while the holder may run up to 120 s (a batch) or about 180 s (a ticket read, sync and read chain). The refusal gives no reason and no hint when to retry.
- **Inline planning.** `flow__start`, `flow__answer` and `hub__submit_issue` run the LLM Planner inside the request, with no deadline. No flow run appears in the logs yet, so this is a latent risk.
- **A BitNet defect.** The BitNet plan assistant also runs for the internal session of a flow agent and after the user confirmed "no playbook". It can inject a playbook and a time window into a reader's plan, after which every reader call is refused or waits for inputs nobody can give.
- **A bridge read without a limit.** The stdio bridge has no read timeout. This comes from reading the code; the logs show no bridge hang.

This feature makes every request finish, show life, or fail fast with a reason, and gives every request kind an audit trail. It changes no child code and no approval rule.

## Clarifications

### Session 2026-12-14

The maintainer asked for autonomous execution without waiting, so each question was answered from earlier decisions and the ponytail review of the first draft.

- Q: Recycle a child's session after N consecutive timeouts? → A: No. The logs show slow connection checks, not a stuck child or a lost session, and a recycle cannot fix an unreachable database. Only the short timeout for check and discovery calls stays.
- Q: Should the bridge reconnect and repeat read-only calls? → A: No, not until a bridge hang is observed. Only the read timeout stays.
- Q: Must `flow__start` return the `run_id` at once? → A: Only if `flow/engine.py` allows it with a small change; the plan phase decides after reading the engine. The planner deadline is required in any case.
- Q: How long may a call wait for a slot? → A: A batch item at most `batch.timeoutSeconds`; a single call at most its child's `timeoutSeconds`. The child timeout starts only after the slot is taken.
- Q: Which audit events do Hub tools use? → A: The existing `tool.call.started` and `tool.call.succeeded` / `tool.call.failed` events, with `server: batonworks`. No new event names. The queue wait is a `queue_ms` field on the existing tool-call line.
- Q: Which calls get a heartbeat? → A: Child tool calls and `hub__batch`, when the client sent a progress token. If the child itself sent progress within the interval, the Hub sends no extra heartbeat.
- Q: Which tools count as discovery for the short timeout? → A: The existing health-check list (`policy.healthCheckTools`) plus the logs listing tools; the plan phase fixes the exact names.
- Q: What happens to the playbook confirmation on `continue_from`? → A: It is skipped; the plan chosen earlier already holds the playbook. The execution confirmation was already skipped there.
- Q: Release the plan lock while a child call runs? (decided in the plan phase, after reading the code) → A: No. The lock keeps calls on one workflow plan ordered; releasing it would refuse a dependent call that today waits and then passes, and the logs show one refusal in eight days. The wait is raised to cover the slowest holder, and the refusal says why and when to retry.
- Q: Where does the bridge get its settings? (plan phase) → A: From `service.json`, like the port: the bridge does not load the Hub config, so the service writes the bridge block there at start.
- Q: Proposed defaults (to confirm in the plan)? → A: check and discovery timeout 15 s, heartbeat 5 s, planner deadline 90 s, bridge margin 30 s. The per-child concurrency limit is measured first.

## 2. User Scenarios & Workflows

### User Story 1 - A long call shows life (Priority: P1)

An AI client runs a call that takes 30 s. It receives a progress notification about every 5 s until the call ends, so it does not look frozen and does not cancel it.

**Why this priority**: It is the visible symptom behind most reports.

**Independent Test**: Run a fake child that answers after 12 s with a progress token on the call; count the notifications.

**Acceptance Scenarios**:

1. **Given** a call with a progress token that runs 12 s, **When** it runs, **Then** the client receives at least two progress notifications before the result, each with a larger progress value than the one before.
2. **Given** a call without a progress token, **When** it runs, **Then** the Hub sends no progress notification.
3. **Given** a `hub__batch` of three items, **When** items finish at different times, **Then** progress names the tool that finished and how many items remain.

---

### User Story 2 - Batch items for one slow child do not time out while queued (Priority: P1)

A client sends five parallel reads for one child. The Hub runs only as many at once as that child allows, and an item's timeout starts when it actually starts.

**Why this priority**: It turns a 35 s all-or-nothing batch into steady results and stops unfair timeouts.

**Independent Test**: A fake child that takes 3 s per call; limit 2; a batch of 5 items.

**Acceptance Scenarios**:

1. **Given** a per-child limit of 2 and five calls for that child (in a batch or from separate requests), **When** they run, **Then** at most two run at once.
2. **Given** a call that waits 40 s for a slot and then runs 5 s, **When** it finishes, **Then** it succeeds; the child timeout counted only its 5 s.
3. **Given** a call that waits for a slot longer than its child's `timeoutSeconds`, **When** that time passes, **Then** it fails with a "queue timeout" reason that differs from a child timeout.

---

### User Story 3 - Calls on one plan wait their turn instead of being refused (Priority: P1)

A client sends two calls on the same `hub_plan_id` while a slow child call still runs. The second waits for the first, up to a wait that covers the slowest holder, and then runs. A refusal, when it comes, says why and when to retry.

**Why this priority**: An early refusal is read as a hang and makes clients retry.

**Independent Test**: Start a 5 s fake child call on a plan, then a second call on the same plan.

**Acceptance Scenarios**:

1. **Given** a running call on a plan, **When** another call on the plan arrives, **Then** it waits and runs after the first, and is not refused before `policy.workflowLockTimeoutSeconds` (default 180).
2. **Given** a lock held past that wait, **When** the waiting call gives up, **Then** it is refused with reason `busy` and `retry_after`.
3. **Given** a running call, **When** `hub__workflow` `report`, `finish` or `provide_input`, or a `continue_from` plan, arrives, **Then** it is refused at once with reason `busy` and `retry_after`.

---

### User Story 4 - Flow agents' plans are never changed by BitNet, and "none" is final (Priority: P1)

A flow agent plans for its own session, or a user picks "no playbook" at the confirmation. The Hub uses the plan as given and adds no playbook or time window.

**Why this priority**: It is a defect that blocks flow agents completely and contradicts `docs/bitnet.md`.

**Independent Test**: Plan inside an internal session with a task holding a Jira key; plan with the "none" choice and an rcid in the task.

**Acceptance Scenarios**:

1. **Given** an internal agent session with a task naming an rcid, **When** `hub__plan` runs, **Then** the plan has no playbook and no window the agent did not pass.
2. **Given** the user confirmed "none", **When** the second `hub__plan` call arrives, **Then** BitNet adds no playbook.
3. **Given** a plan made with a playbook, **When** a client calls `hub__plan` with `continue_from`, **Then** the Hub does not ask the playbook confirmation again.

---

### User Story 5 - Checks and discovery fail fast (Priority: P2)

A child does not answer a connection check or a discovery call. The Hub fails it in seconds instead of after 55 to 60 s.

**Why this priority**: It removes the longest observed waits.

**Independent Test**: A fake child that never answers a `*check_connection` call; measure time to failure.

**Acceptance Scenarios**:

1. **Given** a check or discovery call to a child that does not answer, **When** the short timeout passes, **Then** the call fails with a timeout error that names the tool.
2. **Given** an ordinary read call to the same child, **When** it runs, **Then** it keeps the normal child timeout.

---

### User Story 6 - A flow cannot plan for ever (Priority: P2)

A client calls `flow__start`, `flow__answer` or `hub__submit_issue`. The Planner is bounded by a deadline.

**Why this priority**: A Planner run can take several minutes in the worst case, and no client can tell it from a hang.

**Independent Test**: Start a run with a Planner stub that sleeps.

**Acceptance Scenarios**:

1. **Given** a Planner that exceeds `flow.plannerTimeoutSeconds`, **When** the deadline passes, **Then** the run ends in the existing planning-failed ending with the reason `planner_timeout`, and `flow__status` shows it.

---

### User Story 7 - The stdio bridge does not wait for ever (Priority: P2)

A client uses the stdio bridge while the shared service freezes. A read fails with a clear error within a bounded time.

**Why this priority**: The bridge serves Copilot, Cursor, Gemini and Antigravity, which have no other way in.

**Independent Test**: Point the bridge at a service stub that never answers.

**Acceptance Scenarios**:

1. **Given** a service that never answers, **When** the read timeout passes, **Then** the bridge returns an error to the client.
2. **Given** bridge settings in the Hub config, **When** the service starts, **Then** it writes them to `service.json`, and the bridge uses them.

---

### User Story 8 - Every request leaves an audit trail (Priority: P2)

An operator investigates a "hang" report. For `hub__plan`, `hub__workflow`, `flow__*` and job tools, the audit log shows when each call started and finished, with its outcome and, for a workflow refusal, its reason.

**Why this priority**: These are blind spots today, so the next hang cannot be diagnosed.

**Independent Test**: Call each tool once and read the audit lines.

**Acceptance Scenarios**:

1. **Given** any of the listed tools, **When** called, **Then** one started and one finished event exist with the same request ID and a duration.
2. **Given** a refused `hub__workflow` call, **When** it is refused, **Then** `hub.workflow.refused` carries a reason code and `retry_after`, never the task text.

### Edge Cases

- A client sends no progress token: the Hub sends no progress and breaks nothing.
- The child sends its own progress within the interval: no extra heartbeat.
- The queue wait of an item alone exceeds the batch deadline: it fails with the queue-timeout reason.
- `service.json` has no bridge block (written by an older Hub): the bridge uses the documented defaults.

## 3. Functional Requirements

**Plan assistance and continuation (US4)**

- **FR-001**: The BitNet plan assistant MUST NOT run for an internal session of a flow agent.
- **FR-002**: The assistant MUST NOT run on the confirm call where the user chose "no playbook".
- **FR-003**: A `hub__plan` call with `continue_from` MUST NOT request the playbook confirmation again.

**Plan lock (US3)**

- **FR-010**: Calls on one workflow plan MUST keep running one at a time, and a waiting call MUST NOT be refused before `policy.workflowLockTimeoutSeconds` (default raised to 180 s, enough for the slowest holder).
- **FR-011**: A call refused because of an active call or a lock timeout MUST return the reason `busy` and `retry_after` (seconds), and the `hub.workflow.refused` event MUST carry `reason` and `retry_after` and MUST NOT carry task text or tool arguments.

**Child concurrency and timeouts (US2, US5)**

- **FR-020**: The Hub MUST limit concurrent calls per child, for batch items and for single calls alike, with `children.maxConcurrentCalls` (default 4, lower than `batch.maxCalls`, so it has an effect). `batch.maxPerChild` is retired.
- **FR-021**: A call's child timeout MUST start when it gets its slot. A call waiting for a slot MUST fail with a queue-timeout reason after the child's `timeoutSeconds`; the batch deadline still ends a whole batch. The wait MUST be written as `queue_ms` on the existing tool-call audit line.
- **FR-022**: The four `*check_connection` tools and `logs__list_openobserve_organizations` MUST use `children.probeTimeoutSeconds` (default 15) when it is lower than the child's timeout.

**Progress (US1)**

- **FR-030**: While a call or batch runs and the client sent a progress token, the Hub MUST send a progress notification about every `progress.heartbeatSeconds` (default 5), unless the child sent its own within the interval. Each notification MUST carry a larger progress value than the one before. A batch notification MUST name the tool that just finished and the number of items left.

**Flow and jobs (US6)**

- **FR-040**: The Planner (plan and follow-up questions) MUST be bounded by `flow.plannerTimeoutSeconds` (default 90); a timeout MUST end the run in the existing planning-failed ending, with a message that names `planner_timeout`.
- **FR-041** (deferred): Returning the `run_id` before planning is not part of this feature. The engine ties planning to the caller's cancellation and to the run slots, and no flow run appears in the logs. Revisit with evidence.

**Bridge (US7)**

- **FR-050**: The stdio bridge MUST apply a read timeout (`bridge.readTimeoutSeconds`, default 360, above the lock wait plus a batch deadline) to the calls it forwards, and MUST take its bridge settings from `service.json`, which the service writes at start. `docs/settings.md` MUST describe each bridge key as what it is.

**Audit (US8)**

- **FR-060**: `hub__plan`, `hub__workflow`, every `flow__*` tool and the job tools MUST write the existing `tool.call.started` and `tool.call.succeeded` / `tool.call.failed` events with `server: batonworks`, request ID, outcome and duration.

## 4. Non-Functional Requirements & Constraints

- **Reliability**: A slow child affects only calls to that child; no call waits without an upper bound.
- **Security & Privacy**: New audit fields hold metadata only: request ID, tool, outcome, duration, queue wait, reason code. No task text, arguments, results or secrets.
- **Compatibility**: No new required argument; result shapes change only by added fields (`retry_after`). Without a progress token, behavior is unchanged.
- **Architecture and process**: Follow `AGENTS.md` for the architecture table, no blocking work on the event loop, functions of at most 50 lines, English only, offline tests with fake children and a fake clock, new tunables in `core/settings.py`, and docs changed with the code.

## 5. Non-Goals (Out of Scope)

- Changing any child MCP's code or its own timeouts. Child-side serialization is reported, not fixed here.
- Changing the default 60 s child call timeout.
- Recycling a child's session, and bridge reconnect-and-repeat (revisit only with evidence of a stuck child or a bridge hang).
- An "auto" confirmation mode, and changing `confirmPlaybook` or `confirmExecution` defaults.
- The rule and skill hierarchy, routing owners, and playbook cleanup (feature 015).
- Changing the plan and diff gates, or any approval rule.
- Token usage capture, per-step model choice, and any new dashboard.

## 6. Acceptance Criteria

- [ ] AC-1: With a progress token, a 12 s fake call produces at least two heartbeats with increasing progress values; without a token it produces none; a child's own progress suppresses the extra heartbeat. (US1)
- [ ] AC-2: Five calls for a child with limit 2, in a batch or separate, never run more than two at once; a call queued 40 s then run 5 s succeeds; a wait past the child timeout fails with the queue-timeout reason; `queue_ms` appears on the audit line; a config that still sets `batch.maxPerChild` loads with one warning. (US2)
- [ ] AC-3: A second call on a plan with a running call waits and then runs; a lock held past the timeout refuses with `busy` and `retry_after`; `report`, `finish`, `provide_input` or `continue_from` during a call is refused at once with `busy` and `retry_after`. (US3)
- [ ] AC-4: BitNet hints are never requested for an internal session or after a "none" confirmation; `continue_from` never returns a playbook offer. (US4)
- [ ] AC-5: A `*check_connection` call to a silent fake child fails within the short timeout; an ordinary read keeps the normal timeout. (US5)
- [ ] AC-6: A Planner stub past its deadline ends the run in the planning-failed ending with a message naming `planner_timeout`. (US6)
- [ ] AC-7: The bridge fails a call to a silent service within the read timeout, keeps no read timeout on its presence stream, and uses the bridge settings from `service.json`. (US7)
- [ ] AC-8: Each of `hub__plan`, `hub__workflow`, `flow__*` and job tools writes started and finished events; `hub.workflow.refused` holds a reason code and `retry_after` and no task text. (US8)
- [ ] AC-9: Docs follow `AGENTS.md`; `package_qc.py` (including `check_docs.py`) and `smoke.py` pass; real use after a service restart shows heartbeats on a long batch and audit lines for the tools in AC-8.

## 7. Assumptions and Open Items

- **Assumption**: The evidence that child calls queue or contend (batch 43, batch 16) comes from timing only. The plan phase measures whether a limit of 2 shortens the tail before it fixes the default.
- **Resolved in plan**: default limit 4 (tuned later from `queue_ms`); the probe tools (the four `*check_connection` tools and `logs__list_openobserve_organizations`) are a constant, not a setting; FR-041 deferred; the lock stays and its wait grows.

## 8. Convergence (2026-12-14)

- FR-001 to FR-003, FR-010, FR-011, FR-020 to FR-022, FR-030, FR-040, FR-050 and FR-060 are implemented with tests; FR-041 stays deferred (see Clarifications).
- `package_qc.py` passes (coverage 94 %). `smoke.py`: five of six checks pass; `mcp-sqlserver` fails `sql__check_connection` for `stg` and `prod`, and fails the same way on `master` before this feature, so it is the environment (those databases are not reachable from this machine), not a regression. With this feature the failure now arrives at the 15 s probe timeout instead of 60 s.
- AC-9's "real use after a service restart" (heartbeats on a long batch, audit lines for the Hub tools) is left to the maintainer: it needs the shared service restarted with this build.
