# Hub settings

The values an operator may want to change live in one optional `settings` object in the Hub config (`config/private/hub.json`, or the file `BATONWORKS_CONFIG` names). Every default is defined once, in `src/batonworks/core/settings.py`. The Hub reads the block at start and passes each value to the object that uses it, so a change applies at the next Hub start (`batonctl restart`).

```json
{
  "version": 1,
  "settings": {
    "http": {"port": 8765},
    "jobs": {"maxActive": 3},
    "flow": {"maxSeconds": 1200},
    "logs": {"maxBytes": 10485760}
  }
}
```

- **Every group and key is optional.** A missing one keeps its default.
- **Unknown groups or keys are refused.** So is a value of the wrong type or out of range. The Hub does not start; `config.load.failed` in `logs/batonworks.jsonl` names the key, so a typo never silently keeps a default. The one exception is a [retired setting](#retired-settings).
- Keys are camelCase, like the rest of the Hub config.
- **Whole numbers:** every numeric key takes only whole numbers, except the ones below.
- **Other numbers:** a key that is a time in seconds or minutes takes any finite number.
- **Text and lists:** `policy.mode`, `policy.confirmPlaybook`, `policy.confirmExecution`, `protocol.validateArguments`, `protocol.toolExposure`, `security.toolPinMode`, and `children.protocolMode` take one of the listed words; `bitnet.model` and `bitnet.releaseRepository` take any text that is not empty; `policy.healthCheckTools` takes a list of tool names.
- **True or false:** `jobs.promptCache` and `security.redactResults` take `true` or `false`.
- All values must be positive, except where the table gives another range.

| Group | Key | Default | What it changes |
|---|---|---|---|
| `http` | `port` | `8765` | The shared service's port on `127.0.0.1` (1024 to 65535; the host is always `127.0.0.1`). The service writes it to `service.json` and the connection file, so the bridge, `batonctl`, and the desktop app follow it. **HTTP clients configured with `http://127.0.0.1:8765/mcp` must be updated by hand.** |
| `http` | `shutdownDrainSeconds` | `20` | How long a stopping Hub waits for open requests before it closes them. |
| `bridge` | `presenceRetrySeconds` | `5` | Seconds the stdio bridge waits before it opens the presence stream again. |
| `bridge` | `connectTimeoutSeconds` | `60` | Connect and write timeout of the stdio bridge's HTTP clients. It is not a limit on how long a request may run (see `readTimeoutSeconds`). |
| `bridge` | `readTimeoutSeconds` | `360` | How long the stdio bridge waits for the shared service to answer a forwarded tool call before it fails the call, so a service that froze does not hold a client for ever. It must outlast the longest call: the workflow lock wait (180 s) plus a batch (120 s) plus a margin. The presence stream has no read timeout. **The bridge does not load the Hub config:** the service writes all three `bridge` values into `service.json` at each start, and the bridge reads them there, so a change takes effect after the Hub and then the bridge restart. |
| `protocol` | `validateArguments` | `"warn"` | Checks each call's arguments against the child's input schema: `off` does nothing, `warn` writes a `tool.arguments.invalid` audit line and runs the call, `enforce` refuses invalid arguments before calling the child. |
| `protocol` | `listChangedDebounceSeconds` | `1` | Quiet time before one `notifications/tools/list_changed` is sent for a burst of tool changes; `0` sends each change at once. |
| `protocol` | `toolsListTtlMs` | `0` | `ttlMs` of `tools/list` results; `0` tells clients not to cache the list. |
| `protocol` | `progressHeartbeatSeconds` | `5` | While a child call or a `hub__batch` runs, the Hub sends a progress notification this often to a client that sent a progress token, so a 30 s call does not look frozen (a batch notification names the call that just finished and how many are left). A child's own progress counts and holds the next notification back. `0` turns it off. A client that sends no token gets none. |
| `protocol` | `toolExposure` | `"all"` | Child tools exposed by `tools/list`: `all` exposes every allowlisted child tool upfront; `planned` exposes Hub coordination tools initially and unlocks child tools from active `hub__plan` servers via `notifications/tools/list_changed`. |
| `security` | `toolPinMode` | `"warn"` | Tool definition pins: `off` does nothing; `warn` writes a `tool.definition.changed` audit line when a child's tool definition changes; `enforce` also omits changed or suspicious-description tools from routing until pins are accepted. |
| `security` | `maxDescriptionChars` | `4096` | Longest tool description accepted without a `tool.description.suspicious` audit line. |
| `security` | `redactResults` | `true` | Redact known configured child secrets and high-confidence credential token shapes from text blocks returned to clients before caching or delivery. |
| `children` | `reconnectInitialSeconds` | `1` | The first delay before a dropped child MCP is started again; it doubles after each failed attempt. |
| `children` | `reconnectMaxSeconds` | `60` | The longest delay between reconnect attempts. A session that stayed up this long resets the delay. |
| `children` | `startupWaitSeconds` | `10` | Longest the Hub waits for children at start; a child that has not answered by then joins later, and the Hub serves without it. |
| `children` | `maxConcurrentCalls` | `4` | Calls one child serves at the same time, for every client and for batch items. A call over the limit waits for a free slot and the child's call timeout starts only when it gets one; a call that waits as long as that timeout fails with `error_type=QueueTimeout`. Keep it below `batch.maxCalls`. The audit line of a call that waited carries `queue_ms`. |
| `children` | `probeTimeoutSeconds` | `15` | Timeout of a tool its child declares `kind: check` or `probe: true` ([child protocol](child-protocol.md); today the four connection checks and `logs__list_openobserve_organizations`): they fail in seconds when a child does not answer. The child's own call timeout applies when it is lower. |
| `children` | `describeTimeoutSeconds` | `5` | Longest the Hub waits for each of a child's `baton_describe` and `baton_health` answers after it connects (at most `60`). A child that does not answer in time is `rejected` until it reconnects ([child-protocol.md](child-protocol.md)); its required-settings groups then come from the Hub file only. |
| `children` | `protocolMode` | `"strict"` | `strict`: a child that does not follow the Batonworks Child Protocol (it lists no `baton_describe`) is rejected and its tools are not routed. `legacy`: such a child still connects as an outside server, its tools routed by their annotations alone, without meanings. |
| `logs` | `maxBytes` | `5242880` (5 MiB) | Size at which `logs/batonworks.jsonl` rotates, and the cap of each child's stderr log. |
| `logs` | `backups` | `3` | Rotated audit logs kept (`.1` to `.3`); `0` or more. |
| `cache` | `maxEntries` | `256` | Read-only results the Hub keeps in memory for their `cacheSeconds`. |
| `cache` | `maxBytes` | `4194304` (4 MiB) | Total size of those cached results. |
| `results` | `fullResultMaxRegexChars` | `256` | Longest `regex` a client may pass to `hub__get_full_result`; a longer one is refused. The search runs on a worker thread, but Python's `re` cannot be interrupted. A `regex` with nested quantifiers (a quantified group that holds a quantifier, such as `(a+)+` or `(.*)*`) is refused before it runs. This is a heuristic, not a guarantee: it does not see alternation overlap such as `(a\|a)+`, and a pattern like `a*a*a*c` is still slow (polynomial); only `fullResultMaxRegexLineChars` bounds that cost. |
| `results` | `fullResultMaxRegexLineChars` | `1024` | Most characters of one line or row that a `regex` of `hub__get_full_result` is run on; a longer line or row is matched on its first characters only, and the answer says how many were cut (`regex_cut` in JSON answers, a closing note in text answers). A single line of text with no line breaks is searched window by window instead. `contains` is not capped. |
| `results` | `wholeReadChars` | `48000` | Most characters of code and ticket reads that one answer returns whole: the results of the tools whose manifest says `kind: read` with `file` or `ticket` evidence. The reads of one `hub__batch` share it (small ones stay whole, big ones get equal parts) and do not count toward `batch.packChars`. A longer read is cut at its end, in order, with a `result_id` for the full text. |
| `activity` | `batchSize` | `50` | Events the activity UI's recorder writes to its store in one batch. |
| `activity` | `batchSeconds` | `1` | Longest wait before a partly filled batch is written. |
| `activity` | `queueLimit` | `10000` | Events the recorder holds while it waits to write; more are dropped and counted. |
| `activity` | `streamKeepaliveSeconds` | `15` | Seconds without an event before the activity stream sends a keep-alive comment. |
| `jobs` | `maxActive` | `2` | Investigations that run at the same time. The engine refuses a new one while this many are working, and `hub__submit_issue` answers `The investigation queue is full: ...`; there is no queue. A run that waits for input or for the final choice does not count. |
| `jobs` | `retentionDays` | `30` | Days finished jobs and runs and their encrypted evidence are kept. |
| `jobs` | `maxWindowHours` | `168` | Longest `since` to `until` span accepted in a plan or investigation job (in hours). |
| `jobs` | `coordinatorSeconds` | `90` | Time the Analyst gets, after a run's time or call budget ran out, to write the closing report from what exists. |
| `jobs` | `toolResultChars` | `6000` | Characters of one tool result an agent reads; the rest is kept as evidence. |
| `jobs` | `contextChars` | `48000` | Character budget of a reader's conversation; older tool results are replaced by one-line evidence references. |
| `jobs` | `promptCache` | `true` | Ask the model provider to cache the stable start of each prompt (tool definitions first). |
| `jobs` | `providerTimeoutSeconds` | `60` | Timeout of one request to a model provider (OpenAI, Anthropic, Gemini, OpenCode). |
| `jobs` | `providerOutputTokens` | `2048` | Output budget of one model call made by the Planner or a reader. The Test agent has its own fixed budget (8192), because it writes whole files. |
| `jobs` | `coordinatorInputChars` | `12000` | Characters of the findings the Analyst reads; the Code reviewer reads up to four times as many of a diff (and the redaction limit of that payload). |
| `jobs` | `coordinatorOutputTokens` | `1200` | Output budget of the Analyst's and the Code reviewer's answer. |
| `jobs` | `detailPageLimit` | `2000` | Default page size of `hub__get_job_detail` when the caller gives no `limit`. |
| `jobs` | `questionMaxChars` | `5000` | Longest question `hub__submit_issue` accepts (and the longest request `flow__start` accepts). |
| `kb` | `maxFileBytes` | `262144` (256 KiB) | Largest file `kb__search` reads; a bigger one is skipped there, and `kb__read` still pages through it. |
| `kb` | `searchLimit` | `10` | Matches `kb__search` returns when the caller gives no `limit` (`1` to `20`; the caller's `limit` is also at most `20`). |
| `kb` | `readLines` | `200` | Lines `kb__read` returns when the caller gives no `limit` (`1` to `400`; the caller's `limit` is also at most `400`). |
| `flow` | `maxSeconds` | `900` | The longest one pipeline run may take; a run that reaches it stops with a partial result. A pipeline file may set a lower value, never a higher one. |
| `flow` | `maxCalls` | `30` | Child tool calls one pipeline run may make. |
| `flow` | `maxRoundsPerAgent` | `8` | Model rounds one agent may take in a run. |
| `flow` | `reviewRounds` | `2` | The most rounds of Writer, checks and Code reviewer in `ticket-to-pr` (`0` or more; `0` still runs one round). A pipeline file may set `budget.review_rounds` lower, never higher. The loop ends early when the checks pass and the reviewer has no blocking finding; after the last round the diff gate shows what is left and the user decides. See [the write path](agents-and-pipelines.md#the-write-path). |
| `flow` | `plannerTimeoutSeconds` | `90` | The longest one Planner answer may take, for the plan of a run and for a follow-up question. A plan that exceeds it ends the run in the planning-failed ending (the message names `planner_timeout`); a follow-up that exceeds it asks nothing and the run goes on. |
| `flow` | `gateWaitMinutes` | `30` | How long a gate (plan or diff approval) waits for the user. After that the gate expires and the run asks what next (`stop`); an expired diff gate leaves the worktree until `baton worktree remove`. A run that waits at a gate holds no active slot and costs no budget. |
| `batch` | `maxCalls` | `8` | Most calls in one `hub__batch` (at least 2); the tool's schema follows it. |
| `batch` | `timeoutSeconds` | `120` | Time the whole batch may take; a call still running is cancelled and reported. |
| `batch` | `packChars` | `9500` | Target combined character budget for `hub__batch`; oversized batches shrink large items proportionally using the structural condenser. |
| `policy` | `mode` | `"enforce"` | How the Hub applies a client's `hub__plan`: `enforce` refuses calls that break it, `warn` runs them with a warning, `off` needs no plan. See [usage-policy.md](usage-policy.md). |
| `policy` | `maxPlans` | `256` | Plans kept in memory; the least recently used one is dropped, and a call naming it must plan again. |
| `policy` | `confirmPlaybook` | `"session"` | Whether `hub__plan` asks the user to choose a playbook first: `session` asks once per client session whether to plan automatically (the matching playbook and the client profile's default models, no more questions) or to confirm each plan as `always` does; `always` offers the playbooks before every plan, `ambiguous` offers only when no single playbook matches the task, `off` never asks. See [usage-policy.md](usage-policy.md#playbook-confirmation). |
| `policy` | `confirmExecution` | `"always"` | Whether `hub__plan` confirms per-client execution mode (`multi_agent` or `single_agent`), reasoning model, and execution model at the start of a new plan: `always` asks when the client profile has selectable choices, `off` applies the profile defaults. See [usage-policy.md](usage-policy.md#session-execution-confirmation). |
| `policy` | `confirmTokenSeconds` | `600` | Seconds a playbook offer's `confirm_token` stays valid; a token is single use. |
| `policy` | `writeApprovalSeconds` | `600` | Seconds a write asked for on the Chat page of batonworks Status waits for the user, and then the seconds its approval stays usable; an approval is single use. See [usage-policy.md](usage-policy.md#writes-from-the-chat-page). |
| `policy` | `workflowInputMaxChars` | `2000` | Maximum characters per workflow context value and retained evidence anchor. |
| `policy` | `workflowMaxReceipts` | `128` | Maximum child-call receipts in a playbook workflow; inherited plans share the same budget. |
| `policy` | `workflowMaxLimit` | `50` | Maximum explicit row limit for workflow upstream log calls, also bounded by the playbook. |
| `policy` | `workflowLockTimeoutSeconds` | `180` | Maximum seconds a concurrent workflow call waits on the plan's execution lock before being refused with reason `busy` and `retry_after`. Calls on one workflow plan run one at a time, so the wait covers the slowest holder (a batch of up to 120 s, or a ticket read, sync and read chain). |
| `policy` | `repeatAfterSeconds` | `0` | An identical call that already succeeded is refused unless this many seconds have passed; `0` refuses every repeat, as before. |
| `policy` | `healthCheckTools` | `jira__check_connection`, `pr__check_bitbucket_connection`, `source__check_connection`, `sql__check_connection` | Tool names treated as connection checks: allowed only after a failed call of the plan, or with `connection_checks: true`. A list of strings. |
| `bitnet` | `port` | `8766` | llama-server port on `127.0.0.1` (`1024` to `65535`). |
| `bitnet` | `threads` | `0` | CPU threads for llama-server; `0` means auto (half the CPU count, at least 1). |
| `bitnet` | `model` | `"BitNet-b1.58-2B-4T"` | Model folder name under `vendor/bitnet/models/`. |
| `bitnet` | `maxRestarts` | `3` | Sidecar restarts before marked unavailable. |
| `bitnet` | `planTimeoutSeconds` | `3` | Time budget in seconds for the local model's answer in `hub__plan`. When it runs out, the rule hints are still used; the Hub stops waiting for the assistant one second later. |
| `bitnet` | `condenseTimeoutSeconds` | `8` | Time budget in seconds for `ResultCondenser.condense`. |
| `bitnet` | `condenseMinChars` | `9000` | Minimum tool result text length to condense (code and ticket reads follow `results.wholeReadChars`). |
| `bitnet` | `fullResultTtlSeconds` | `1800` | Lifetime in seconds of a stored original result. |
| `bitnet` | `fullResultMaxEntries` | `50` | Maximum number of original results kept in memory (LRU). |
| `bitnet` | `fullResultMaxBytes` | `33554432` | Total bytes of original results kept in memory; the oldest are dropped first (32 MiB). |
| `bitnet` | `releaseRepository` | `"Ninh-Duong/batonworks"` | GitHub repository (`owner/name`) whose Release carries the prebuilt BitNet runtime and model manifest that the desktop app installs. |
| `bitnet` | `downloadTimeoutSeconds` | `60` | Seconds without data before a BitNet download fails. |
| `bitnet` | `minFreeBytes` | `3221225472` | Free disk space in bytes needed under `vendor/` before a BitNet install starts (3 GiB). |
| `bitnet` | `sidecarContextTokens` | `4096` | Context window, in tokens, that llama-server starts with. |
| `bitnet` | `sidecarHealthSeconds` | `0.5` | Timeout of one health check while the sidecar starts. |
| `bitnet` | `sidecarRecheckSeconds` | `1` | Timeout of the health check that runs while the sidecar is up. |
| `bitnet` | `setupWaitSeconds` | `5` | How long a stop waits for a running BitNet install to end at its next chunk. |
| `bitnet` | `condenseChunkChars` | `10000` | Characters per chunk the BitNet condenser sends to the model. |

## Retired settings

A setting that nothing reads any more is removed from the tables above and listed in `RETIRED_SETTINGS` (a whole group in `RETIRED_GROUPS`) in `src/batonworks/core/settings.py`. A config that still holds one loads: the key is ignored, and the Hub logs one warning per key at start (`setting <group>.<key> is no longer used; remove it`, never the value). Remove the key from `config/private/hub.json` when you see it. A key that is not in the tables and not in this list is still refused.

- `jobs.maxQueued`: there is no job queue; a new run is refused while `jobs.maxActive` runs are working.
- `jobs.approvalCodeMinutes`: no approval code exists any more.
- `jobs.coordinatorSummaryChars`: nothing reads it.
- `jobs.maxJobSeconds`, `jobs.maxChildCalls`, and `jobs.specialistMaxRounds`: they were aliases of `flow.maxSeconds`, `flow.maxCalls`, and `flow.maxRoundsPerAgent`, which now stand alone, and no job reads them.
- `policy.workflowInitialWindowSeconds`: no time window is inferred; ask the user for log times.
- `batch.maxPerChild`: replaced by `children.maxConcurrentCalls`, which also limits calls outside a batch.
- The whole `dashboard` group: the browser website and its pairing sessions were removed.
- `bitnet.summaryInputChars`, `bitnet.summaryOutputTokens`, and `bitnet.summaryTimeoutSeconds`: the draft summarizer is gone.

## What stays in code

Values that are part of a contract, not a preference, stay as named constants next to the code that uses them. They are documented there.

- Protocol and security limits: the 64-character token, the 128-character denied-name cap, redaction margins, and the result size of `hub__batch`.
- The local API's page sizes.
- The activity UI's internal queue sizes.

The desktop app has its own preferences (`%APPDATA%\batonworks-status\desktop.json`, see [desktop-app.md](desktop-app.md)). It never reads the Hub config.

`scripts/service_launcher.pyw` runs before the Hub environment is loaded, so it keeps its own 5 MiB cap for `logs/batonworks-service.err`.
