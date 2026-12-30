# Usage policy: `hub__plan`

## Why

The rules in [client-rules.md](client-rules.md) are text. Each client decides whether to load and follow them, and some do not. Antigravity, for example, does not show MCP prompts as commands, so a child's contract is never loaded there. Agents then call tools without a plan, switch environments, repeat calls, and run connection checks as a warm-up.

The Hub therefore enforces the rules it can check. Before any child tool runs, a client declares a plan with `hub__plan`. The Hub returns the plan's rules and then refuses calls that break them. This applies to every client in the same way, whatever it does with server instructions, rules, or skills.

## Flow

1. **Declare the plan.** The client calls `hub__plan`:

   ```json
   {
     "task": "Why did order 123 fail in stg?",
     "servers": ["mcp-server-logs", "mcp-jira-sync"],
     "env": "stg",
     "steps": [
       "hub__batch: jira__read_ticket + logs__list_ai_context_snapshots",
       "logs__query_logs for the trace ID"
     ]
   }
   ```

2. **Read the answer.** The Hub returns:
   - a `hub_plan_id`;
   - the tools allowed for each planned child;
   - each child's rules and skills (`contracts/<server-id>/rules.md` then `skills.md`, whole), plus any configured log targets and SQL database hints. With a playbook workflow these rules and an included playbook come in parts ([Staged guidance](#staged-guidance)). The child's MCP prompt returns the same text; the setup docs (`setup.md`) are for people and are never sent.
3. **Pass the ID.** Every later call of the task carries `"hub_plan_id": "<id>"`, including `hub__batch`, where it goes at the top level beside `calls`. The Hub adds this argument to every tool schema it publishes and removes it before the call reaches the child.
4. **Plan again to change scope.** For a new task, another child, or another environment the user named, the client calls `hub__plan` again and uses the new ID.

The plan travels as an argument, not as MCP session state, because current MCP protocol versions give the server no lasting session identity per client.

## Playbook confirmation

With `policy.confirmPlaybook` set to `session` (the default), the first `hub__plan` of a client session plans nothing and asks one question, with a `confirm_token`: `auto` or `plan`. The agent asks the user and calls `hub__plan` again with the same task, `confirm_mode`, and the token. The Hub remembers the answer for that session (`hub.plan.confirm_requested` with `mode: "session"`): its `mcp-session-id`, or else its client name, because a stateless (2026-07-28) client sends no session ID and stdio has one client. It forgets the answer after 30 minutes without a plan, or when the Hub restarts. In `auto`, each later plan of the session runs without a question: the playbook the agent passes, or else the one playbook whose wording matches the task, and the client profile's default models; the Hub still offers the playbooks when none or several match and the agent declared no servers. In `plan`, every plan confirms the playbook and the models as `always` does. `confirm_mode` without a token asks the user again, so the user can switch at any time. Writes, refresh permissions and log windows are asked as before. The rest of this section describes `always`.

With `policy.confirmPlaybook` set to `always`, `hub__plan` without a `confirm_token` plans nothing: it returns every playbook, best match first, each with what it is for, a choice of no playbook, and a `confirm_token`. The agent asks the user which one to use, then calls `hub__plan` again with the same task, the chosen playbook (or none), and the token. A token is single use, bound to that task text and the offered choices, and expires after `policy.confirmTokenSeconds`. A refused token is a `Policy:` error, and the agent asks the user again. A chosen playbook, or a confirmed choice of no playbook, skips the BitNet planner; so does the plan of a flow agent's own session. A `continue_from` call never asks for the playbook again: the plan it continues already holds it. `ambiguous` offers only when no single playbook matches the task; `off` never offers.

## Session execution confirmation

Curated per-client execution profiles live in `config/client_profiles.example.json` (covering Antigravity, Claude Code, Codex, Cursor, GitHub Copilot, and Gemini CLI, plus a single-choice `default` fallback), with optional local overrides in `config/private/client_profiles.json` (no secrets; inspect with `uv run python scripts/private_config.py client-status`).

- With `policy.confirmExecution` set to `always` (the default), `hub__plan` combines playbook confirmation and session execution confirmation (`execution_mode`, `orchestrate_model`, `execute_model`) into a single `confirm_token` offer whenever the detected client (from MCP `clientInfo` or the optional `client` argument) has selectable choices. Setting `policy.confirmExecution` to `off` applies the profile defaults without prompting.
- `multi_agent` is offered only on the shared service (so subagents share the in-memory `PlanBook` and `hub_plan_id`); isolated stdio restricts sessions to `single_agent`.
- Confirmed execution choices lock onto the plan and are inherited across `continue_from` continuations without re-prompting; changing them mid-continuation is refused.
- Workflow stages in `hub__workflow` report `active_tier` (`orchestrate` for missing inputs, `interaction` nodes, and terminal `ready`; `execute` for bounded tool-collection nodes, or an explicit optional node `tier`) and an `execution` object with `recommended_model` and `delegate_stage` (`false` whenever `required_writes` is non-empty).

## Playbooks

A plan can name a playbook (`playbooks/<id>.md`, [list](../playbooks/README.md)): a recipe for one kind of input, such as an rcid, a Jira key, a service, or a PR. The `hub__plan` description lists each playbook with its `when` line, so every client can choose one.

```json
{"task": "Why did request 0HN7ABC fail?", "playbook": "log-errors", "project": "orders", "env": "stg", "rcid": "0HN7ABC"}
```

A plan with a playbook:

- **Children:** takes its `servers` from the playbook. A plan that names `servers` may name only the playbook's. A plan without `servers` is refused while one of the playbook's children is not connected; plan again with the connected ones. `pr-review` uses three children (PR, Jira, source); with only `mcp-pr-companion` it still reviews the diff and skips its optional ticket and impact stages.
- **Log targets:** for a playbook that `needs: [logs]`, the plan must name a `project` and an `env` that has log targets in `config/private/projects.json` ([shared-agent-hub.md](operations/shared-agent-hub.md)). The env defaults to the project's `default_env`. Without targets the plan is accepted, but its log stages stay blocked and `hub__workflow` `status` lists `log_target` in `missing_inputs`; the agent asks the user to add them. It never discovers them.
- **Answer:** returns the playbook's steps, followed once by the shared playbook standard (`playbooks/shared/playbook-standard.md`: evidence, outcomes, confidence, severity and answer shapes), and the targets to pass: `organization`, `stream`, `field` (the request-ID field), and `project` for source tools.
- **Enforcement:** the plan may call only the playbook's tools, with a `limit` (a number, or a string that holds one) no larger than its `max_limit`, and with exactly those targets.

## Enforced rules

The Hub checks a call against the rules below in this order, and the first rule it breaks is reported.

| Rule (`reason` in the audit log) | Refused when |
|---|---|
| `policy:no_plan` / `policy:unknown_plan` | The call has no `hub_plan_id`, or the ID is unknown. An ID becomes unknown when the plan was dropped after `settings.policy.maxPlans` newer plans, when the Hub restarted more than 2 hours after the plan was made, or when a saved plan's workflow stage no longer exists in its playbook after an update (plan again). |
| `policy:server` | The tool belongs to a child the plan does not name. |
| `policy:playbook_tool` | The plan has a playbook that does not list the tool. |
| `policy:limit` | The plan has a playbook and the call's `limit` is above its `max_limit`. |
| `policy:env` | The plan names an `env`, the tool takes `env`, and the call omits it or passes another one. The one exception is an `env` the child's manifest declares as the `branch` entity on a `code.*` capability (a source reader picks a git branch with it): the call may name another environment that its `project` allows in `config/private/projects.json`, such as the target and baseline branches of a review, and a raw `branch` argument is refused (the branch is named by its environment). This rule holds in every plan, with or without an environment, and checks each call's own project; a path found on one branch may be read on another, which is how a review compares the target with the baseline, and each receipt records the environment it read. |
| `policy:target` | The call passes an `organization`, `stream`, `field`, or `project` other than the plan's targets. |
| `policy:write` | The tool may write (its child does not mark it `readOnlyHint: true`), and the plan does not list it in `writes`. `writes` is meant for writes the user explicitly asked for. |
| `policy:health_check` | The tool is a connection check (`settings.policy.healthCheckTools`), no call of the plan has failed yet, and the plan does not set `connection_checks: true`. That flag is meant for when the user asked to check connections. |
| `policy:repeat` | The same tool already succeeded with the same arguments in this plan. Within one `hub__batch`, it is also refused when the same call appears twice. `settings.policy.repeatAfterSeconds` (default `0`, which refuses every repeat) lets an identical successful call run again once that many seconds have passed. A repeat that runs and fails counts as a failed attempt, so `policy:retry` applies to it. The call is reserved before it reaches the child: an identical call that arrives while it runs is refused too, and a call that is cancelled or cut at the batch limit counts as a failed attempt. A standalone `hub__get_full_result` follows the same rule as inside `hub__batch`. |
| `policy:retry` | The same call already failed twice. |

An invalid `hub__plan` is refused with `policy:plan`. That covers an unknown server ID, empty `steps`, or a `writes` entry that is read-only or belongs to another child.

Two exceptions apply to the rules above. The read-only knowledge-base tools `kb__search` and `kb__read` are allowed in every plan and do not count toward a child's `limit`. An internal session, which gives one agent of a run its own plan inside the service (never reachable over HTTP), may plan with `servers: []` when the agent has no child tools, such as the Planner and the Analyst; it then has the knowledge-base tools only. Calls made by an agent of a run (an internal session) are always checked against the plan as in `enforce` mode, whatever `policy.mode` is; a violation is denied and audited as `tool.call.denied` with the run and the agent. An outside client keeps the configured mode.

A refused call returns `Policy: <what to do>` to the client and never reaches the child. A `hub__batch` with one refused call is refused as a whole, with the call's index.

## Access switches

The user decides in batonworks Status (Settings > MCPs) what each child may do in DEV, STG and PROD ([desktop-app.md → Access switches](desktop-app.md#access-switches)). This is separate from the plan and holds in every [mode](#modes), `off` included, for direct calls, batches, workflows and the agents of a run, before the result cache.

- **A call that needs something turned off** is refused with a message that names the child, the group, the environment and where the user turns it on (`tool.call.denied` with `reason=access:<group>`). A workflow then ends `blocked`. The agent tells the user and does not try another environment, tool or child to get the same data (COMMON-R12).
- **The environment must be named.** While a group is off in one environment, a call of that group without `env`, or with an unknown one, is refused, so a child's own default cannot be used instead.
- **`hub__plan`** lists what is off for the plan's children in its environment, and refuses a plan when everything it needs from a child is off (`reason=access:plan`). `hub__status` shows `access_off`.
- **Stored results** are forgotten when something is turned off, so the rest of an earlier answer cannot be read either.
- **A child that answers no manifest** (`legacy`) has two groups: its `readOnlyHint` tools are Read, all others are Execute, which is off until the user turns it on.

## Writes from the Chat page

The Chat page of batonworks Status connects as the client `batonworks Chat`, and the user is not beside an IDE's approval prompt there. So the Hub itself asks: a call of any tool that may write (its annotations do not say `readOnlyHint: true`, `flow__start` included) that passed the plan is refused with a `Policy:` message, and waits in batonworks Status with its tool and arguments. After the user approves it, the agent repeats the identical call and it runs once. An approval covers that exact tool and those arguments, and expires after `policy.writeApprovalSeconds`. A rejected call stays refused for the same time. The user's next question ends every older request, approval and rejection. Only the admin token decides, so no agent can.

- The plan's `writes`, the access switches and the other rules still apply.
- The Hub's own one-time sync of a never-synced Jira ticket inside a read is not asked for.
- The page's plan choice, `auto` or `plan`, answers the [session question](#playbook-confirmation), and `auto` also skips the execution question, and the playbook question unless the agent declared no servers and no single playbook matches, whatever the settings say; a `confirm_mode` from this client is ignored.
- Every other client is unchanged. The client name is a label, not a credential: this protects the user from the page's agent, not from another program that holds the client token.

## Plan IDs and argument checks

A plan ID is 128 bits, so it cannot be guessed. The Hub adds `hub_plan_id` to each published schema without changing the child's own keywords: the argument is added to the root `properties`, or, for a root that uses `allOf`, `anyOf`, `oneOf` or `$ref`, the root is wrapped so the argument is valid there too.

Known gap: a root that is a `$ref` to a definition with `additionalProperties: false` still refuses `hub_plan_id` when a client validates the call against the published schema. The Hub itself removes the argument before the child call, so calls work; a client that validates strictly must omit `hub_plan_id` for that tool. This is not fixed in this release.

Arguments are checked against the child's input schema (`protocol.validateArguments`). In `warn` mode (default), a mismatch writes `tool.arguments.invalid` with the field paths (never the values) and runs the call; in `enforce` mode, the call is refused before reaching the child. Batch items get the same check. With `protocol.toolExposure` set to `planned`, `tools/list` initially exposes only Hub coordination tools and unlocks child tools from active `hub__plan` servers via `notifications/tools/list_changed`.

## What the Hub cannot check

- **Whether the user asked for a write.** The Hub only makes the agent declare the write up front. The declaration is visible in `hub.plan.created` (`writes`).
- **Whether the steps are a good plan.** Outside the workflows below, `steps` documents intent without enforcing order.
- **Cache coverage and sync-only-when-stale.** These depend on evidence interpretation. Workflows record them as client-reported decisions, never verified facts.

## Client workflow harness

All shipped playbooks have a client-controlled workflow in policy enforce mode. The client chooses actions; the Hub checks scope, dependencies, permissions and progress. No Hub model loop is added. Each playbook owns a validated JSON graph in a fenced `workflow` block; see [writing a playbook](../playbooks/README.md#writing-a-playbook). `includes` merges tools/prose only; Jira explicitly references the log-errors subflow. Graph tools, inputs, targets, references and cycles are checked at startup. Arbitrary scripts/conditions are not executed.

### Context and missing inputs

`hub__plan` accepts project/env plus rcid, issue_key, service, pr_url, query, glob or path as appropriate. Multi-source review playbooks (`ticket-review`, `change-review`) additionally accept `be_project`/`db_project`/`fe_project`, selected `related_issue_keys`, `ticket-review`'s `baseline_env` (like the roles, it can be corrected until `sources_confirmed` and never added after; every selected alias must allow it and the plan's environment), and (for `change-review`) comma-separated relative `changed_paths`. `since` and `until` are absolute timezone-qualified timestamps. No time window is inferred. Missing context returns stage `awaiting_input`, `active_stage`, `missing_inputs` and the available next operations. Ask the user for missing log times before reading logs. The project's existing default environment remains visible in the plan when used.

Use `hub__workflow` action `provide_input` with `inputs` to fill missing context. Values are bounded strings and may only be filled once; provide since/until together. Targets are resolved only from registered project configuration, never from caller-supplied organization/stream values. Jira may read its ticket before log targets exist; logs stay blocked until targets and times are available. Unknown projects/access errors cannot be bypassed. An environment or other locked value cannot change through provide_input or continue_from.

### Workflow operations

`hub__workflow` requires hub_plan_id and action:

| Action | Input and behavior |
|---|---|
| `status` | Returns stage/active_stage, missing_inputs, allowed_tools, required_writes, report_options, scope, busy, receipts, decisions, revision, counters (`calls_left` is the remaining call budget), timings and limitations. Only this action returns `scope`, `busy`, `revision`, the counters, `receipts` and `decisions` (without internal or empty fields), and `execution` for a single-agent session; the plan and the other answers carry only what the next step needs. |
| `provide_input` | `inputs` object with project, env, rcid, issue_key, service, pr_url, query, glob, path, since, until, related_issue_keys, changed_paths, baseline_env, be_project, db_project or fe_project. Ask the user or identify evidence provenance before supplying a missing value. Existing values stay locked. |
| `report` | `decision` from report_options and optional `refs` from this stage's actual receipts (`r1`, `r2`, ...). Omitted refs cite the stage's successful calls, or all of its calls when none succeeded or the decision is `access_blocked`. `findings` plus needs_source true/false is shorthand for need_source/sufficient. Decisions are explicitly client-reported, not verified conclusions. |
| `finish` | outcome supported/insufficient/blocked and optional same-plan refs (omitted: the plan's successful calls). Supported requires ready stage and successful relevant evidence. A blocked workflow can finish only blocked. |

A recognized access/configuration failure immediately blocks the workflow; finish blocked. A failed call does not complete a stage. Only a recognized missing-cache error allows the Jira cache_missing/cache_stale transition; an access/configuration error never does. For an unclassified failure, retry within policy limits or report access_blocked with a failed receipt and stop. Semantic grouping, snapshot coverage, reported freshness and root cause remain client assertions, not automatic truth inferred from arbitrary text.

### Staged guidance

The plan answer carries the playbook, the shared standard and the rules of the children its first stage uses. When an answer of `hub__workflow` enters a stage that uses another child or an included playbook, a second text block carries that child's rules or that playbook; at `ready` it carries the report standard the playbook's `report` key names. Each part is sent once: a continuation or a Hub restart does not repeat it. Only the Hub reads the workflow graph, so it is not sent. A plan of your own, and any plan while `policy.mode` is not `enforce`, gets everything at once.

### Refresh permissions and continuation

Jira sync and many PR readers are annotated readOnlyHint=false because they can refresh encrypted local storage. In particular, pr__get_pr_sync_status is not a read-only freshness probe. Ask permission at the first required write-capable operation; declare each permitted tool in writes. required_writes lists current stage tools that still need permission. No bulk PR sync is part of review.

After the user agrees, call hub__plan with continue_from, the same task/playbook and all scope values from status, and writes containing the existing permissions plus the exact added refresh tools. The playbook and the execution setup are not asked again. A continuation requires an idle unfinished non-blocked workflow, identical scope and a nonempty addition of allowed cache-refresh writes. It copies receipts, progress, counters and call history without executing tools, then supersedes the predecessor. Invalid/busy continuation leaves the predecessor unchanged. An explicitly permitted Jira sync allows one intentional read of the new ticket revision; copying a plan never replays completed calls.

The Hub enforces declarations and scope but cannot independently authenticate whether a chat user really granted permission. Clients must wait for the user's answer. Forced refresh (force=true or refresh=true) requires an explicit separate request and a custom scoped plan; the normal workflows do not infer that permission.

### Execution and evidence

Each child call carries workflow metadata at `_meta["batonworks/workflow"]` with plan/receipt IDs, stage and allowed tools. Batch metadata maps item indexes under items to their receipts. A client that hides metadata can call status to obtain receipt IDs as ordinary text. Child schemas, structured content, non-text blocks and existing metadata are preserved. Condensed/packed receipts link to full result_id references; hub__get_full_result pages/searches them. Expiry never automatically replays an upstream call.

Scope is checked before execution. A batch is validated as a whole; it cannot cross stages or include a dependent call before its prerequisite evidence. Write-capable tools cannot be batched. One request owns the plan lock at a time; concurrent requests queue cleanly up to `policy.workflowLockTimeoutSeconds` (default 180 s, long on purpose: stage checks, prerequisites and the receipt budget assume ordered calls, and a holder may run up to a batch deadline) before refusal. A refusal because a call is running says `busy` and `Retry after 5 s.`; `hub__workflow` `status` is never blocked and shows `busy`. Cancellation records a cancelled receipt and releases the lock. Receipt count and input size are bounded by policy settings; bounded plan metadata (never raw tool results or secrets) is persisted atomically to `config/private/plans.json` with a 2-hour TTL so active plans survive Hub restarts, while evicted or expired plans require a new plan.

Source reads use paths returned by a search, an entry lookup or a symbol read, or a relative path explicitly supplied by the user; `source__trace` text unlocks no path. Text search is substring matching over a bounded set of files (the child sets `truncated` when it stops early), so counts cannot be claimed as complete repository-wide totals. `source__find_entry` and `source__search` need a non-empty `query`, which may differ from call to call; a `glob` given to the plan binds every search. `logs__list_openobserve_services` must use the plan's exact `from`/`to`, like the other log searches. Result truncation and unknown completeness remain visible. PR context reads follow diff evidence for the same file. When the child reports a source commit/revision, a changed revision blocks further calls rather than mixing revisions; no revision means unknown, not a guaranteed stable view.

Use scripts/call_report.py for aggregate workflow calls/refusals/finishes and tool time, and status for per-plan evidence and progress. Workflow audit events store bounded metadata, not task text, arguments or result content. These metrics do not measure the client's internal token usage or certify its answer.

## Modes

`settings.policy.mode` sets how the Hub applies these rules. Its keys are in [settings.md](settings.md).

| Mode | Effect |
|---|---|
| `enforce` (default) | Refuse calls that break the plan. |
| `warn` | Run them. The result starts with a `Policy warning: …` block, and the Hub logs `tool.call.policy_warned`. Use it to try the policy with a client before you enforce it. |
| `off` | No plan needed. `hub_plan_id` is still accepted and removed. |

Investigation jobs are runs of the agent team, not client plans. Each agent reaches the hub through an in-process session that declares its own plan (its tool family, the project's targets and, for a reader, the cache-sync tools in `writes`), so these checks apply to its calls too. The run adds its own limits: the pipeline budget and, for a forced re-download, a refusal before the call reaches the hub ([shared-agent-hub.md](operations/shared-agent-hub.md), [agents-and-pipelines.md](agents-and-pipelines.md#how-agents-reach-the-hub)).

## Ticket requirements review

Select ticket-review to review requirements and their reverse impact before coding rather than investigate a runtime bug. Read the primary Jira ticket first and list its requirements with their latest source, then ask only the question groups whose signals appear. Gate 1 asks once for the BE/database/optional FE registered aliases, any related ticket keys, and the baseline environment (`baseline_env`, prod unless the user says otherwise); the target is the plan's environment, and every selected alias must allow both. A plan without an environment gets its target at this gate: `env` is required before `sources_confirmed`, so the branch rules below always have a target. A request that already names them gets one yes/no question. No source or related-ticket call is allowed before the interaction-only sources_confirmed decision. `map_current` needs a read in every confirmed alias on the plan's (target) environment; `impact` needs a read of its own in every confirmed alias and is the only stage that may read the baseline branch; when the plan has an environment, `impact_analyzed` also needs a read of every alias on another branch than the plan's, on the confirmed `baseline_env` when there is one (another branch is then refused in `impact`), and only `baseline_skipped` (the target is the baseline, an alias has no such branch, or the user declined) passes without it, so the reverse-impact step and the hotfix comparison cannot be skipped silently; gate 2 (`confirm_findings`) shows the blocking questions and risks and continues when the user answers or skips. At least one source is required for comparison; declining can still return useful ticket questions with an insufficient outcome.

Role aliases must exist in Hub project configuration and in the source child's registration. status lists aliases without roots. A folder mentioned by the user is not authority to read the filesystem or register it silently. Selections may be corrected/cleared before confirmation. After confirmation, adding/replacing a role or related key requires a new scoped task; refresh continuation must preserve the complete selection.

The definition opts into multi_source/multi_ticket; existing playbooks keep their original restrictions. Source calls use only selected aliases. Search receipts carry project, so a path found in BE cannot unlock the same path in DB/FE. Related Jira calls use only selected keys and receipts carry issue_key; attachments and refresh prerequisites must belong to that issue. The primary ticket key stays locked. No transitive issue discovery is implicit.

Read each selected related ticket, refreshing its missing/stale cache only after permission and an actual read attempt. If a related cache remains missing, record it as a limitation and continue useful source analysis; a supported finish requires successful referenced reads for every selected related ticket and source. Empty/bounded source searches never prove an implementation is absent. A recognized access failure blocks instead of triggering another route.

Source reads name their branch by environment: the target environment for the current code and the baseline environment to see another ticket's unreleased changes, each one the alias's project allows (`policy:env`). DB repository files are the primary SP/schema evidence; the report says the live database was not compared. Live DB reads require a separate explicit request and scoped environment/database. The default review does not execute SQL, modify code, comment on Jira or implement proposed API/SP changes. The report follows `kb/standards/ticket-review.md`: a verdict with written rules (Ready, Needs confirmation, Insufficient), the requirement trace, one table of questions with owners, scope and what must not change, candidate changes with impact, cross-ticket risks, the test and regression matrix, and limitations. Project knowledge in `kb/private/<alias>/` (glossary, invariants, pitfalls) is read when present. FE source omitted means FE implementation claims are unverified. Review completion is distinct from implementation readiness.
