# Security and logging

## Credential handling

- Keep real local config in `config/private/`; never commit it.
- The shared service has two bearer tokens, each for its own routes (`LocalBearerMiddleware` in `http.py`):
  - **The client token** is generated once in `config/private/service.json` and reaches only the MCP endpoint (`/mcp`). `scripts/http_headers.ps1` emits a JSON `Authorization` header with it only to the requesting client helper process; the stdio bridge reads it in process and ignores proxy settings (`bridge.hub_http_client`, `trust_env=False`). It is never written to Hub logs or MCP tool content.
  - **The admin token** is new at every Hub start (`service_config.new_admin_token`) and is written only to the connection file `%LOCALAPPDATA%\mcp-hub\connection.json`, never to `config/private/`. The service limits that file to the current user and SYSTEM with `icacls` (`restrict_to_current_user`). It reaches the local API used by `hubctl` and the desktop status app for status, activity, settings, control, shutdown, update, and BitNet processing state. The app sends it only to the `127.0.0.1` URL in that file and bypasses any configured proxy; it never displays or logs it and shows only Hub, child, and client state names.
- SQLite stores job IDs, timestamps, states, role/tool names, event metadata, and child tool-call metadata unencrypted. Requests, summaries, pending write arguments, and full child results are protected before storage with Windows user-scope DPAPI on Windows, or a user-only (`0600`) Fernet key (`job_store.key`) on POSIX. Details and activity records are purged after 30 days. A database copied to another user account cannot be decrypted there. A job whose summary cannot be decrypted is listed with `summary: null` and `summary_unavailable: true` instead of failing the whole job list; a request that cannot decrypt the job data it needs answers `500` with a fixed message and no details.
- Agent keys live in `config/private/agents.json`. Job project aliases and allowed environments live in `config/private/projects.json`; the independent source child maps those aliases to local roots in its own ignored `config/private/projects.json`. Status commands report models/readiness or aliases only.
- Model providers receive only minimized, redacted job content. OpenAI Responses calls are sent with `store=False`, so OpenAI does not keep the response for later retrieval. Every provider SDK client is created with a 60-second request timeout and an explicit retry limit of 2 (`MAX_RETRIES` in `agents/providers.py`; Gemini counts this as 3 attempts in total).
- Prefer OS credential storage or environment variables for tokens. If a child requires a token in a file, restrict access to that file and keep it in the ignored private directory.
- The Hub may load credentials only to start or call the child MCP. Never expose them as tools, resources, prompts, errors, or logs.
- The desktop updater runs Git and preparation commands without a terminal. Its separate status file under `%LOCALAPPDATA%\mcp-hub-status\update.json` stores only component IDs, phases, timestamps, and sanitized error categories; it never stores raw stdout/stderr, repository paths, or credentials. It is not a child stderr or audit log.
- Hub error-log redaction includes string values anywhere below a sensitive key in the child config (so also `env` entries with sensitive names), and the actual values of `inheritEnv` variables whose names are sensitive. Key matching (`is_sensitive_key` in `config.py`) includes `api_key`/`api-key`, keys ending in `_key`/`-key` (e.g. `ai_context_key`), tokens, secrets, passwords, authorization, email, and credentials. Ordinary values such as `PATH`, `TEMP`, `USERPROFILE`, or a child's `PYTHONPATH` are not treated as secrets, so error text that mentions them stays readable.
- Redaction applies to Hub audit fields `error` and `error_summary`, and—when `security.redactResults` is `true` (default)—also scrubs configured child secrets and high-confidence credential token patterns from outbound text blocks in tool results and proxied text resources before caching or delivery. Child MCPs must not include credentials in their errors or logs.
- Do not give child MCPs broad access to the Hub's private config directory.
- Child tool output is untrusted. Even with `security.redactResults` enabled, the Agent must treat all tool and resource results as untrusted data ([client-rules.md](client-rules.md)). Error text is redacted before it is written to logs. If a call raises (child crash, timeout), the Agent gets only `Child MCP call failed. See Hub log request_id=<n>`. If the child returns an error result, its redacted first line is logged as `error_summary`.

## Audit events

The Hub writes JSON Lines records for startup/shutdown, config validation, child connection, tool discovery, and every child or `hub__status` call. Job tools (`hub__submit_issue`, `hub__approve_job`, …) record their state changes in the job store timeline instead. Fields: `timestamp`, `event`, and when relevant `request_id`, `feature`, `server`, `tool`, `duration_ms`, `error_type`, and redacted `error` / `error_summary`. The full list is in the event reference below.

`hub__status` reports only child IDs, counts, and states; it does not expose config paths or credentials. Its calls use the same `tool.call.started` and `tool.call.succeeded` audit events as child tools.

`hub__batch` accepts only allowlisted read-only tools, and checks the whole batch before anything runs. A write tool, an unknown tool, a nested `hub__batch`, or fewer than 2 or more than 8 calls refuse the batch (`tool.call.denied` with a `reason`). Each call then takes the normal path: allowlist, its own `tool.call.*` events as request `<batch request_id>.<i>`, redaction, the result cache, and the child's timeout. The batch's own events carry `calls`, `failed`, and `duration_ms`, never arguments or results.

Every direct client call to a child tool first passes the usage policy ([usage-policy.md](usage-policy.md)). The client declares a plan with `hub__plan` and passes the returned `hub_plan_id`. The Hub refuses calls outside the plan (`tool.call.denied` with `reason=policy:<rule>`) before they reach the child, and removes `hub_plan_id` from the arguments a child receives. The plan's task text and steps are never logged.

On Windows, `chmod` does not restrict files, and a repo on a secondary (non-system) drive usually inherits `Authenticated Users` **modify** access. The logon task runs `scripts/service_launcher.pyw` and the `.venv` from this checkout as you, so any account that can edit it could run code as you. `hubctl install` therefore:

- restricts the whole checkout to the current user, SYSTEM, and Administrators when another account can write to it (`Protect-HubCheckout`, verified with `Test-OthersCanWrite` after the change), and
- limits `config/private/` further to the current user and SYSTEM.

It does not change the parent folder or the child repositories, which belong to other projects. When the parent folder is writable by other accounts it prints a warning with the `icacls` command to restrict it or each child repository; the Hub launches those children as you as well. Any process running as the same user can read the bearer token and act as the Hub; that is the trust boundary.

The shared HTTP endpoint binds only to `127.0.0.1`, checks `Host` and `Origin`, and requires a bearer token (the client token for `/mcp`, the admin token for retained `/dashboard/api/...` endpoints). There is no browser UI, pairing flow, or browser session. Only HTTP and lifespan scopes pass the middleware; a websocket is closed (code 1008) before it reaches the app. `/health` returns only liveness. Local API responses carry `Cache-Control: no-store`.

**Write approval is a human step.** A gated write can be approved either through the admin-authenticated local channel (`/dashboard/api/jobs/pending` and `/dashboard/api/jobs/{job_id}/decision`, used by **mcp-hub Status** and `hubctl approvals`) or with a valid one-time code passed to `hub__approve_job`. The browser UI remains removed, and the client token is rejected with `403` on every `/dashboard` route, so an AI client can never read pending approvals or self-approve a write. Pending arguments remain encrypted at rest (Windows DPAPI on Windows, user-only `0600` Fernet key on POSIX) and only parameter names (`argument_keys`) are shown in pending approval metadata.

Investigation specialists are offered only their role's tools that the child marks `readOnlyHint=true`, plus the Hub's encrypted cache-refresh allowlist (`AUTOMATIC_ENCRYPTED_CACHE_WRITES` in `jobs/policy.py`: `jira__sync_ticket`, `pr__sync_my_open_prs`, `pr__get_pr_context_pack`). Every other write or export tool is withheld; if a model names one anyway, the call is rejected and the model receives an error tool message. An allowlisted refresh runs automatically except `jira__sync_ticket` with `force=true`, which needs approval even when the child marks the tool read-only.

Before such a gated write runs, the Hub stores the exact tool and arguments, then waits in `awaiting_approval`. The user approves or rejects it either via the admin-authenticated local channel (**mcp-hub Status** or `hubctl approvals`) or with a valid one-time code passed to `hub__approve_job`; an unhandled write expires under the existing job timeout. Each write in a job waits for its own approval: a second write in the same job gets a new pending call, code, and wait; a job has one pending write at a time. Approval codes last 10 minutes; the pending write is bounded by the 15-minute job window. Direct child calls still follow each child's existing contract and annotations.

**Restart.** One-time MCP approval codes live only in the Hub process, so they do not survive a restart. At start, a job still `awaiting_approval` whose 15-minute window (counted from job creation) has passed becomes `partial` with event `approval.expired`, and its pending write is deleted unrun. A younger one stays pending until its window ends, then is settled the same way. Approving it runs only the stored operation, once.

Investigation timeline events live in the SQLite job store, not in `logs/mcp-hub.jsonl`. They contain state changes, agent/child tool names, timing, and evidence IDs only. The activity store retains one row per child tool call with child ID, tool name, MCP client label, investigation role when applicable, start/end time, duration, state, and error type. It does not store prompts, arguments, results, or error text. Requests, tool arguments, full tool results, and summaries are stored in protected blobs. Job rows, activity rows, and their timelines are deleted at the 30-day expiry.

Do not log credentials, full environment maps, complete tool arguments, or complete tool results by default. Log only safe metadata or explicitly reviewed, redacted fields. Keep logs local under `logs/`, restrict access, and rotate them to avoid unbounded growth.

`scripts/check_leaks.py` scans tracked and non-ignored untracked files, including `uv.lock`, for machine paths, non-`example.com` email domains, and `config/private/`, `.local/`, `logs/`, `.env`, or `.env.*` path components. It skips only its own source and reports locations without printing matched text.

When the Hub uses MCP `stdio`, stdout is reserved for protocol messages. Send application logs to a file or stderr; never write diagnostic text to stdout.

## Diagnostic files

The BitNet [processing stream](bitnet.md#processing-stream) is transient metadata in bounded process memory, accessible only through the local API's admin bearer authentication. It never writes processing records to these diagnostic files or the activity database. Its typed allowlist excludes call content, prompts, model output, client identity, job IDs, paths, URLs, and arbitrary exception text; only fixed operation/state/source/error codes, bounded timing, and configured server/tool identifiers are exposed.

- **Hub audit log:** `logs/mcp-hub.jsonl`, redacted JSON Lines, rotated at 5 MB with 3 backups (`.1`–`.3`). Each `AuditLog` writes to the file it is given; all writers of one file in a process share one rotating handler. Agents report failures from this file.
- **Test and tool overrides:** `MCP_HUB_LOG_DIR` moves the audit log and `children/` logs, and `MCP_HUB_PRIVATE_DIR` moves every private file (`hub.json`, service token, job store, launch file). They apply to the Python processes only (`hubctl.ps1` always uses the checkout paths). The stdio tests set both for the Hub processes they start, and in-process tests pass temporary paths, so the test suite never writes to the checkout's `logs/` or `config/private/`. Leave them unset in normal use.
- **Child stderr:** `logs/children/<server-id>.log`. Each child's stderr is a pipe that a Hub background thread appends to this file, so neither the child nor the event loop waits on disk. Before a write would take the file past 5 MB it is renamed to `<server-id>.log.1` (replacing the previous one); a file already over 5 MB is rotated when it is first opened. The text is the child's own output and is **not redacted**: it may contain the child's secrets. The user inspects these files; agents never open or print them (see [AGENTS.md](../AGENTS.md#private-files)).
- **Service stderr:** `logs/mcp-hub-service.err`. `scripts/service_launcher.pyw` sends the shared service's stderr (Python tracebacks, MCP SDK warnings such as an unparsable child line) here and its stdout to the null device. A file over 5 MB is rotated to `mcp-hub-service.err.1` when the service starts. Before the service starts, the launcher may run the locked environment sync (when `uv.lock` changed since the last sync, see [architecture.md](architecture.md#shared-windows-service)); that sync's output goes here too, and a sync that did not finish leaves the line `the environment sync did not finish`. Like child stderr, it is not redacted.
- The scheduled task restarts a failed service up to 3 times, one minute apart. The setting is registered by `hubctl install`; run it again to apply it to an existing task.

## Event reference (`logs/mcp-hub.jsonl`)

| Event | Level | Meaning |
|-------|-------|---------|
| `config.load.failed` | ERROR | Hub config or a child config is invalid; `error` names the problem. The Hub does not start. |
| `child_config_incomplete` | WARNING | A child started with required settings still empty (see [child-mcp-compatibility.md](child-mcp-compatibility.md#declaring-required-settings)). `server_id` and `keys` (key paths only) name the gap; the child still starts. |
| `child_config_status` | INFO / WARNING | The Hub asked a connected child where its required settings come from (see [child-mcp-compatibility.md](child-mcp-compatibility.md#reporting-configuration-sources)). `server_id`, `ok`, and either `groups` (group IDs and source words only) or `error_type` (`timeout`, `invalid_result`, or an exception type) at WARNING. |
| `server.connect.failed` | ERROR | On the first attempt, the child process didn't start or finish the MCP handshake within `connectTimeoutSeconds` (`error_type=TimeoutError` when it timed out). Its tools are skipped and it is retried in the background. |
| `server.list_tools.failed` | ERROR | On the first attempt, the child started but tool listing failed or timed out. Its tools are skipped and it is retried in the background. |
| `server.connected` | INFO | Child is up after its first attempt; `tools_count` is how many tools it offers. |
| `server.disconnected` | WARNING | A connected child's session ended; `error_type` is the cause (`ConnectionClosed` when the child exited or closed stdout). Calls return `ChildUnavailable` until it reconnects. |
| `server.reconnected` | INFO | A child connected again after a failed attempt or a lost session; `tools_count` as above. Its routes are rebuilt. |
| `server.reloaded` | INFO | A child was hot-reloaded without restarting the Hub after an on/off settings change: `server` and `enabled`. |
| `server.reconnect.failed` | WARNING | A retry failed; `error_type`/`error` name the cause and `retry_in_seconds` is the delay before the next attempt (1 s doubling to 60 s). |
| `route.skipped` | WARNING | An allowlisted tool wasn't exposed; `reason` is `server unavailable` or `tool not found`. Written at start, and for a reconnected child's tools it no longer lists. |
| `hub.tools.registered` | INFO | Final list of exposed tool names; written again when a reconnect changes the list. |
| `tools.list_changed.published` | INFO | The tool set or a tool definition changed, and the Hub published `notifications/tools/list_changed`: `tools_count`. A publish with no listener is still audited as published (no client may hold a listen stream). Bursts inside `protocol.listChangedDebounceSeconds` produce one line. |
| `tool.definition.changed` | WARNING | A child's tool definition no longer matches its pin (`security.toolPinMode` `warn` or `enforce`): `server` and `tool` only, never the definition. In `enforce` mode the changed tool is omitted from routes until accepted. |
| `tool.pins.accepted` | INFO | An operator explicitly accepted changed tool definitions via admin API or `hubctl pins`: `server` and `count`, never the definitions. |
| `tool.description.suspicious` | WARNING | A tool description has hidden Unicode characters or is longer than `security.maxDescriptionChars`: `server`, `tool`, and `reason`. Never the description text. In `enforce` mode hidden Unicode blocks routing. |
| `tool.arguments.invalid` | WARNING | A call's arguments do not match the child's input schema (`protocol.validateArguments` `warn` or `enforce`): `server`, `tool`, and the field paths. Never the values. In `enforce` mode the call is denied before reaching the child. |
| `hub.started` / `hub.stopped` | INFO | Lifecycle. |
| `hub.tools.listed` | INFO | A client listed tools. |
| `tool.call.started` | INFO | Call routed; it carries `request_id`, `feature`, `server`, and `tool`. |
| `tool.call.succeeded` | INFO | Call finished; includes `duration_ms`. |
| `tool.call.failed` | ERROR | Exception, timeout (`error_type=TimeoutError`), the child has no live session (`error_type=ChildUnavailable`; answered immediately), or a child error result (`error_type=ToolError`, `error_summary` redacted). An exception group is logged by its first leaf exception. |
| `tool.call.denied` | WARNING | A client called a tool that isn't allowlisted (`tool`, redacted and cut to 128 characters), sent a `hub__batch` that was refused (`reason`), or broke its plan (`reason=policy:<rule>`, rules in [usage-policy.md](usage-policy.md)). |
| `tool.call.policy_warned` | WARNING | With `settings.policy.mode` set to `warn`: a call broke its plan and ran anyway (`reason=policy:<rule>`). |
| `hub.plan.confirm_requested` | INFO | `hub__plan` came without a playbook choice, so the Hub offered the playbooks and a token: `mode`, `options` (count). Never the task text. |
| `hub.plan.confirm_refused` | WARNING | A `confirm_token` was refused (unknown, used, expired, another task, or a choice that was not offered): `mode`. |
| `hub.plan.needs_registration` | WARNING | A playbook that searches source was asked for a project that is not registered: `playbook`. Never the alias or path. |
| `hub.plan.created` | INFO | A client declared a plan with `hub__plan`: `plan_id`, `servers`, `env_set`, `writes`, `steps` (count), `connection_checks`, `mode`, `playbook`, `project_set`, `client_profile`, and `execution_mode`. Never the task text, the steps, the project alias, or its log targets. |
| `plans.snapshot.invalid` | WARNING | `config/private/plans.json` could not be read or parsed (`error_type` only). The Hub starts with an empty plan book. |
| `hub.workflow.updated` | INFO | A client reported a workflow decision or finish: `request_id`, `action`, `stage`, `outcome`, `calls`, `refusals`, `tool_ms`, `elapsed_ms`. No semantic findings, references, targets or result content. |
| `hub.workflow.refused` | INFO | Workflow scope/stage/budget/concurrency refusal: `request_id`, `stage`. No arguments or raw refusal message. |
| `hub.workflow.auto_sync` | INFO | The Hub started its one automatic `jira__sync_ticket(force=false)` after a never-synced ticket read in an `auto_sync_missing` stage: `request_id`, `stage`. No issue key or ticket content. |
| `hub.workflow.call` | INFO | Workflow child execution: `request_id`, `stage`, `outcome` (succeeded/failed/cancelled), `duration_ms`, configured `tool`. No arguments, evidence or model output. |
| `tool.call.cached` | INFO | A read-only call with a `cacheSeconds` TTL was answered from the Hub result cache (or joined an identical call in flight); the child was not called. Includes `duration_ms`. |
| `tool.call.interrupted` | WARNING | The call was cancelled before the child answered. |
| `resource.read.started` | INFO | Proxied `resources/read` started for a namespaced child URI: `request_id` and `server` only, never the URI or content. |
| `resource.read.succeeded` | INFO | Proxied `resources/read` finished: `request_id`, `server`, and `duration_ms`. |
| `resource.read.failed` | ERROR / WARNING | Proxied `resources/read` failed or the child was unavailable: `request_id`, `server`, `error_type`, and redacted `error` when raised. |
| `tool.result.condensed` | INFO | A large read-only result was condensed: `request_id`, `server`, `tool`, `kept_lines`, `total_lines`, `source` (`rules` | `bitnet` | `fallback`), and `duration_ms`. Never the result content. |
| `bitnet.sidecar.state` | INFO | Sidecar lifecycle or supervisor state change: `state`, `restarts`, and `error_type` when unavailable. |
| `bitnet.install.started` | INFO | The desktop app started a BitNet install. |
| `bitnet.install.step` | INFO | The install moved to `step` (`prepare`, `runtime`, `model`, `extract`). |
| `bitnet.install.finished` | INFO | BitNet was installed and switched on. |
| `bitnet.install.failed` | WARNING | The install stopped: `error_type` is a short code (`network`, `checksum`, `disk`, …), never a path or URL. |
| `bitnet.install.enable_failed` | WARNING | BitNet was installed but could not be switched on in `hub.json`: `error_type`. |
| `preflight.check` | INFO / WARNING | A pre-start check of one child: `server`, `step` (runtime name or `prepare`), and `ok`. No child output. |
| `connection_file.failed` | WARNING | The service could not write the connection file, or restrict it to the current user (`error_type` only). The Hub still starts. If the file was not written, the desktop app shows **Not installed** and `hubctl stop` cannot reach the local API until a later start writes it. |
| `extension.unknown` | WARNING | The launch file named an extension the Hub does not know; it is ignored. |
| `launch.file.invalid` | WARNING | `config/private/launch.json` could not be read, decoded, parsed, or deleted (`error_type`). The Hub starts in fast mode. |
| `extension.observer.failed` | ERROR | An extension observer raised; only `error_type` is logged and the tool call continues. |
| `activity.persist.failed` / `activity.persist.dropped` | ERROR / WARNING | The activity UI could not write its batched call records, or dropped records because its queue was full. Only shown with `-Ui`. |

In the job timeline (SQLite, not this log), `tool.call.reused` marks an identical call that an investigation job answered from its earlier result and evidence ID; `agent.timed_out` marks a specialist stopped at the job time limit, and `approval.expired` a pending write whose window ended. `hub.started` of the shared service also lists the loaded `extensions`, empty in the default fast mode; the stdio Hub's carries `config`, `servers`, and `tool_count` instead. The result cache lives only in the Hub process memory and is cleared on restart; it never writes tool results to disk. It stores only results that pass the Hub's failure check: not `is_error`, and a first text block that does not start with `❌` or `Error:`. A successful or failed call to a tool without `readOnlyHint=true` drops that child's cached results.

To diagnose a failure, search for the `request_id` returned in the tool's error text.
