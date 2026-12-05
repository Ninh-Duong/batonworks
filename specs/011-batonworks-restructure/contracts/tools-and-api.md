# Contract: MCP tools, admin API, and CLI

These are the interfaces that AI clients, the status app and the `baton` CLI use. The knowledge tools pass through the hub's plan gate and audit like any other tool. The `flow__*` tools do not: they only read and write the run store, and the run's state changes are audited as `flow.run.state` events. Every read an agent makes inside a run does go through the hub under that run's own plan (FR-050).

## Knowledge tools (served by `hub/kb.py`, read-only)

| Tool | Arguments | Result |
|---|---|---|
| `kb__search` | `query` (string, 2–200 chars), `area` (optional: `standards` \| `decisions` \| `private`), `limit` (1–20, default 10) | `{matches: [{path, line, text}], truncated: bool}`. `path` is relative to `kb/`, `text` is at most 300 chars. |
| `kb__read` | `path` (relative to `kb/`, no `..`), `offset` (line, default 1), `limit` (lines, 1–400, default 200) | `{path, offset, lines: [..], next_offset: int \| null}` |

- **Annotations**: `readOnlyHint: true`.
- **Availability**: these tools may appear in any plan. They do not count toward a child's `limit`.
- **Errors**: a path outside `kb/`, or a path to a file that is not Markdown, returns a tool error (`error_type: invalid_path`).

## Flow tools (provided by `flow`, attached by `app` as a ToolProvider)

| Tool | Arguments | Result | Writes |
|---|---|---|---|
| `flow__start` | `request` (string, as typed), `project` (optional), `env` (optional) | `{run_id, state, workflow}`. `workflow` is the Planner output shown to the user. | Run store only |
| `flow__status` | `run_id` | `{run_id, state, step_states, partial, failed, gate?: {gate, digest, how_to_approve}, question?: {text, choices}, pr_link?}`. `gate` is present only while the run is `awaiting_gate`. | No |
| `flow__detail` | `run_id`, `part` (`report` \| `evidence` \| `diff` \| `workflow`), `source_ids` (optional, at most 8), `offset` and `limit` (optional, characters) | The requested part: `{part, offset, limit, content, next_offset}` for the report, `{part, items}` for evidence (a list without content, or one page for each source ID) | No |
| `flow__answer` | `run_id`, `choice` (one of the offered choice IDs) **or** `input` (`{project?, env?, window_start?, window_end?}`) | `{run_id, state}`. A choice that starts a pipeline returns the new `run_id`. | Run store only |
| `flow__cancel` | `run_id` | `{run_id, state: "cancelled"}` | Run store only |

- `flow__answer` **cannot approve a gate.** Choosing "implement" starts `ticket-to-pr`, which then waits at gate 1 for approval through the status app or the CLI (FR-047).
- **Compatible job tools** keep their current schemas and map onto `investigate` runs: `hub__submit_issue`, `hub__get_job`, `hub__get_job_detail`, `hub__provide_job_input` and `hub__cancel_job`. A `job_id` is accepted wherever a `run_id` is.

## Admin API (bearer admin token, local only; used by the status app and `baton`)

The admin token is enforced only for paths under `/dashboard/` (`LocalBearerMiddleware`), so the run routes live there: a client token, which every MCP client holds, can never approve a gate (FR-047). Every decision names its channel in the header `X-Batonworks-Channel` (`status-app` or `cli`); a missing or unknown value is refused.

| Method and route | Body / result |
|---|---|
| `GET /dashboard/api/runs?state=awaiting_gate` | `{runs: [{run_id, pipeline, gate, digest, summary}]}` |
| `GET /dashboard/api/runs/{run_id}/gates/{gate}?offset=&limit=` | `{gate, digest, state, subject, next_offset}`. `subject` is one page of the plan text or the diff. |
| `POST /dashboard/api/runs/{run_id}/gates/{gate}` | `{action: "approve" \| "reject", digest}` → `{state}`. It is refused if `digest` is not the pending subject's digest (409 for a gate already decided or expired, 404 for an unknown gate, 400 for a bad action, digest or channel). |
| `POST /dashboard/api/runs/{run_id}/worktree/remove` | `{removed, path}` |

The existing pending-write approval routes stay unchanged.

## CLI `baton` (the `app` part; talks to the running service over HTTP)

| Command | Uses |
|---|---|
| `baton "<request>"` / `baton run "<request>"` | `flow__start` through the MCP endpoint, then `flow__status` until the run reaches a waiting or final state |
| `baton status [<run_id>]` | `flow__status` for one run; with no ID, the runs waiting at a gate (admin gate routes) |
| `baton answer <run_id> <choice>` | `flow__answer` |
| `baton approve <run_id> plan\|diff` / `baton reject …` | Admin API gate route (shows the subject, asks y/N) |
| `baton worktree remove <run_id>` | Admin API |

## Client skill `/batonworks`

The template `docs/clients/templates/batonworks/SKILL.md` replaces `mcp-hub/SKILL.md`:
- `/batonworks <request>` → `flow__start` with the request text unchanged (FR-030). The client then shows the workflow and polls `flow__status`.
- It shows `question.choices` to the user and sends the user's pick back with `flow__answer`.
- For a gate, it shows `how_to_approve` and never calls an approval itself.
- `/batonworks <server-id> <task>` keeps today's `/mcp-hub <server-id> <task>` behavior for direct child calls.
