# Reference: environment variables and HTTP routes

This is the one list of both. `scripts/check_docs.py` (part of `package_qc.py`) fails when the code has an environment variable or a route that is not listed here, or this page lists one the code no longer has.

## Environment variables

| Variable | Read by | Effect |
|---|---|---|
| `BATONWORKS_CONFIG` | `core/config.py` | Use this Hub config file instead of merging `config/private/hub.json` with the defaults. It must be inside `config/private/`, and every server in it must be `"enabled": true`. The desktop app and the settings API then show the settings read-only. |
| `BATONWORKS_PRIVATE_DIR` | `core/config.py`, `hub/service_config.py`, `batonctl.ps1`, `desktop/connection.py` | Move `config/private/` (tests and tools). The connection file then lives in that folder, so tests never replace the real one. |
| `BATONWORKS_LOG_DIR` | `core/audit.py` | Move `logs/` (the audit log and child stderr logs; tests and tools). |
| `BATONWORKS_SETUP_LOG` | `setup-common.ps1`, `setup.ps1`, `batonctl.ps1` | Path of the active Setup log (`logs/setup-<time>.log`). Setup sets it for itself and for the `batonctl` it starts, so both write one file; unset, `batonctl install` starts its own. Not a setting to change. |
| `BATONWORKS_SETUP_STEP` | `setup-common.ps1`, `setup.ps1`, `batonctl.ps1` | The step number of the running Setup (`1` to `6`), the first part of the `[<step>/<sub-step>]` context of a Setup log line. Setup sets it so the `batonctl` it starts logs under the same step; unset, the step shows as `-`. Not a setting to change. |
| `BATONWORKS_CONNECTION_FILE` | `hub/service_config.py`, `batonctl.ps1`, `desktop/connection.py` | Path of the connection file (default `%LOCALAPPDATA%\batonworks\connection.json`). |
| `BATONWORKS_CLIENT_NAME` | `hub/bridge.py` | The AI client's name the stdio bridge reports; `start.ps1 -Bridge -ClientName <name>` sets it. Default `unknown`. |
| `BATONWORKS_E2E` | `tests/app/test_stdio.py` | `1` runs the launcher test that needs the network (CI sets it). |
| `BATONWORKS_STATUS_ICON` | `scripts/build_desktop.py`, `packaging/desktop/batonworks-status.spec` | Build only: the drawn app icon passed to PyInstaller. |

## HTTP routes

The shared service listens on `127.0.0.1` and `settings.http.port` (default 8765). `LocalBearerMiddleware` (`hub/http.py`) checks the token before a route runs:

- **Client token:** the AI clients' token in `service.json`.
- **Admin token:** new at every start; it is in the connection file only, for the desktop app and local Hub controls.

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/health` | anyone | `{"ok": true}` only |
| GET, POST, DELETE | `/mcp` | client token | The MCP Streamable HTTP endpoint |
| GET | `/dashboard/api/status` | admin token | Hub and child states, plus activity and extension state when enabled |
| POST | `/dashboard/api/control/{command}` | admin token | `restart` or `stop` through `batonctl` in the background (404 for another command, 503 off Windows) |
| POST | `/dashboard/api/service/shutdown` | admin token | Graceful stop; `batonctl stop` uses it |
| POST | `/dashboard/api/security/pins/accept` | admin token only | `{"server_id"?: str}`: accept changed tool definitions for one or all connected children |
| GET | `/dashboard/api/settings` | admin token only | Children on/off, tracking, BitNet on/off, and whether the config is editable: booleans, IDs, and per child a `state` (`unchecked` for an enabled child that has gaps in its Hub file but never reports through `baton_health`, else `checked`) and `access` (its groups with their switches, `switches: null` for one it does not support; `null` while the child is not connected) |
| POST | `/dashboard/api/settings/tracking` | admin token only | `{"enabled": bool}`: the activity UI at the next start |
| POST | `/dashboard/api/settings/bitnet` | admin token only | `{"enabled": bool}`: the BitNet extension at the next start |
| POST | `/dashboard/api/bitnet/install` | admin token only | Start the BitNet install in the background (`202` with the `bitnet` status block; `409` when installed); see [bitnet.md](bitnet.md#install-from-the-desktop-app) |
| GET | `/dashboard/api/bitnet/processing/stream` | admin token | BitNet only: transient processing events and last-three snapshots over SSE; see [bitnet.md](bitnet.md#processing-stream) |
| POST | `/dashboard/api/settings/servers/{server_id}` | admin token only | `{"enabled": bool}` for one child; saves `hub.json` and live-reloads that child (`reloaded` flag; 404 unknown, 409 with `BATONWORKS_CONFIG`) |
| POST | `/dashboard/api/settings/servers/{server_id}/access` | admin token only | `{"group", "env", "enabled"}` for one access switch (`env` is `dev`, `stg`, `prod`, or `all` for a group without environments); saves `servers.<id>.access` in `hub.json` and applies at once (404 for a switch the child does not have, 409 with `BATONWORKS_CONFIG` or when saving fails) |
| POST | `/dashboard/api/settings/servers/{server_id}/config-file` | admin token only | Create the child's private config from its template if missing; returns `{"path"}` (404 unknown, 409 with `BATONWORKS_CONFIG`, 500 when the file cannot be written) |
| POST | `/dashboard/api/settings/files/{name}` | admin token only | Create `projects` or `agents` in `config/private/` from its template if missing; returns `{"path"}` (404 for another name, 500 when the file cannot be created) |
| GET, POST | `/dashboard/api/settings/autostart` | admin token only | The Hub's sign-in task, `{"hub": bool}` (503 when `batonctl` fails) |
| GET | `/dashboard/api/update` | admin token only | Current bounded update state and sanitized component events |
| POST | `/dashboard/api/update/check` | admin token only | Start asynchronous update discovery; returns update state |
| POST | `/dashboard/api/update` | admin token only | Start the full update; 409 while another update is running |
| POST | `/dashboard/api/update/retry` | admin token only | `{"components": [id, ...]}`: retry failed components from the latest run |
| POST | `/dashboard/api/chat/mode` | admin token only | `{"mode": "auto"\|"plan", "new_question": bool}`: how the Hub plans for the Chat page, until the Hub stops; a new question drops every older write request and approval |
| GET | `/dashboard/api/chat/approvals` | admin token only | Writes that wait for the user: `{"approvals": [{id, tool, server, arguments}]}` |
| POST | `/dashboard/api/chat/approvals/{request_id}` | admin token only | `{"action": "approve"\|"reject"}`; 409 when it was decided or expired |
| GET | `/dashboard/api/activity` | admin token | Activity UI only: one day's calls (`date`, `limit`, `offset`, filters) |
| GET | `/dashboard/api/activity/stream` | admin token | Activity UI only: live call events (server-sent events, keep-alive every 15 s) |

The client token gets `403` on every `/dashboard` API route. Job inspection remains an MCP job feature; no browser interface is provided.

### Gate routes

The approval gates of a `ticket-to-pr` run have four more admin routes (`hub/admin/runs_api.py`, behind `flow/gates.py`). They are served only when the flow is on, so they are not rows of the table above (`scripts/check_docs.py` compares that table with the routes of a Hub without a flow). Admin token only: the client token gets `403`, so an AI client can never approve a gate, and no MCP tool does.

- `GET /dashboard/api/runs?state=awaiting_gate`: `{"runs": [{run_id, pipeline, gate, digest, summary}]}`, oldest first, each with a one-line `summary` (the first 200 characters of what is to be approved). Any other `state` is a `400`.
- `GET /dashboard/api/runs/{run_id}/gates/{gate}?offset=&limit=`: one page of what the gate asks you to approve, `{gate, digest, state, subject, next_offset}`. `gate` is `plan` or `diff`; `limit` is 1 to 10000 characters (default 4000); `next_offset` is `null` on the last page. `digest` is the SHA-256 of the whole subject, and `state` is `pending`, `approved`, `rejected` or `expired`.
- `POST /dashboard/api/runs/{run_id}/gates/{gate}` with `{"action": "approve" | "reject", "digest": "<the digest that was shown>"}`: decides a pending gate and answers `{"state": "approved" | "rejected"}`. The header `X-Batonworks-Channel` is required and names the channel of the decision: `status-app` (batonworks Status) or `cli` (`baton approve`, `baton reject`); any other value or none is a `400`. A digest that is not the current subject's is a `400`, a gate that is no longer pending is a `409`, and an unknown run or gate is a `404`. Each refusal is a JSON `{"error": "<sentence>"}`.
- `POST /dashboard/api/runs/{run_id}/worktree/remove`: delete the worktree of a write run (`baton worktree remove`); answers `{"removed": bool, "path"}`, and a pushed branch stays. An unknown run is a `404`.


## MCP tools

| Tool | Who | What |
|---|---|---|
| `hub__status` | client token | Show detected child MCPs, connected count, per-child state, `result_cache` stats, and any changed tool pins. |
| `hub__plan` | client token | Declare or confirm a scoped task plan (or playbook) and session execution profile; returns `hub_plan_id`, allowed tools, targets, and concise runtime child contracts. |
| `hub__batch` | client token | Run 2 to `settings.batch.maxCalls` independent read-only tool calls in parallel under one `hub_plan_id`. |
| `hub__workflow` | client token | Inspect or advance a playbook workflow (`status`, `provide_input`, `report`, `finish`) for a given `hub_plan_id`. |
| `hub__get_full_result` | client token | Retrieve full or filtered (`contains`, `regex`, `fields`) pages from condensed results by `result_id` or `result_ids`, or the next page of a compliant child's cut result by its `f-` `result_id` (one per call, through the child's `baton_fetch`; [child protocol](child-protocol.md#4-result-envelope)) (default raw text, or `format="json"`; works standalone and in `hub__batch`; in `enforce` mode a standalone call needs a `hub_plan_id` like a batch item, and an identical repeat in the plan is refused; the search runs on a worker thread and a `regex` is refused when it is longer than `results.fullResultMaxRegexChars` or has nested quantifiers such as `(a+)+`; a line or row longer than `results.fullResultMaxRegexLineChars` is matched on its start only and the answer says so. The nested-quantifier check is a heuristic, not a full guarantee against slow patterns). |
| `kb__search` | client token | Search the shared knowledge base (`kb/`) for a word or phrase (case and diacritics ignored): `{matches: [{path, line, text}], truncated}`. Read-only, allowed in every plan, and takes a `hub_plan_id` like any call. Bounds: `settings.kb`. See [agents-and-pipelines.md](agents-and-pipelines.md#the-knowledge-base). |
| `kb__read` | client token | Read one Markdown file of `kb/`, a page of lines at a time: `{path, offset, lines, next_offset}`. A path with `..`, an absolute path, a non-Markdown file or a link out of `kb/` is a tool error (`invalid_path`). |
| `flow__start` | client token (shared service) | Start a run from a request typed as is; returns `{run_id, state, workflow}` after the Planner chose the pipeline. A read-only run then goes on by itself. |
| `flow__status` | client token (shared service) | A run's state, `step_states`, `partial` and `failed` flags, the `question` it asks (`text`, `choices` or `fields`), a waiting `gate` with how to approve it, and `pr_link` once a write run pushed its branch. |
| `flow__detail` | client token (shared service) | One part of a run, paged with `offset` and `limit`: `report`, `evidence` (a list, or the pages of some `source_ids`), `workflow`, or `diff` (the diff of the diff gate of a `ticket-to-pr` run, a page at a time; an error until the Writer finished). |
| `flow__answer` | client token (shared service) | Answer the run's question: a `choice` it offered, or the missing `input`. A choice that starts another pipeline returns its new `run_id`. It cannot approve a gate. |
| `flow__cancel` | client token (shared service) | Cancel a run that has not finished. |
| `hub__list_projects` | client token (shared service) | List registered project aliases, allowed environments, default environment, and optional SQL database hints, without local roots and without the code-change keys of a project (`repo`, the commands). |
| `hub__submit_issue` | client token (shared service) | Start an asynchronous investigation: a run of the `investigate` pipeline, in which the Planner chooses the readers it needs (logs and source always; Jira, PR and SQL when the request needs them) and the Analyst writes the report. Returns the `job_id` (the run ID). At most `jobs.maxActive` investigations run at once; more are refused (`The investigation queue is full: ...`), and there is no queue. |
| `hub__get_job` | client token (shared service) | Get investigation state, summary, evidence references, agent status, and timeline events. |
| `hub__get_job_detail` | client token (shared service) | Read one bounded page of an encrypted stored tool result by `job_id` and `source_id`. |
| `hub__provide_job_input` | client token (shared service) | Supply a validated environment to an investigation job waiting in `awaiting_input`. |
| `hub__cancel_job` | client token (shared service) | Cancel a queued, waiting, or running investigation job. |
