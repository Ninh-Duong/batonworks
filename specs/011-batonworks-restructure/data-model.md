# Data Model: batonworks — Restructure, Rename, and Agent Team

The entities come from [spec.md](spec.md) (Key Entities) and the storage decisions in [research.md](research.md) (R8). Run data lives in the existing encrypted store, `config/private/jobs.sqlite3`. In every table below, a field marked *(blob)* is stored as a DPAPI-protected blob.

## AgentSpec (loaded from `skills/<agent>.md` and the private agent config)

| Field | Type | Source | Rule |
|---|---|---|---|
| `name` | enum of 10 | Skill front matter | `planner`, `ticket`, `source`, `data`, `runtime`, `pr`, `analyst`, `test`, `writer`, `code-reviewer` |
| `responsibility` | string | Skill front matter | Unique across all ten (QC) |
| `tool_families` | list of prefixes | Skill front matter | Reader agents: exactly one child prefix, not shared with another reader (QC) |
| `writes` | `none` \| `report` \| `tests` \| `code` | Skill front matter | Only `analyst`=report, `test`=tests, `writer`=code |
| `inputs` | list of input kinds | Skill front matter | `test` may not list `evidence`, `diff` or `code` |
| `output` | schema name | Skill front matter | Validated after each run step |
| `provider`, `model`, `base_url` | strings | `config/private/agents.json` | `code-reviewer.model` ≠ `writer.model` |
| `runner` | `claude-code` \| `codex` | `config/private/agents.json` | Writer only |
| `max_rounds`, `max_seconds` | int | `agents.json`, falling back to settings | Bounded by the run budget |

An agent that lacks `provider` and `model` (or `runner`, for the Writer) is **unavailable**. The Planner reports it and does not use it (FR-016).

## Pipeline (file `pipelines/<id>.json`)

| Field | Type | Rule |
|---|---|---|
| `id` | `analyze-ticket` \| `ticket-to-pr` \| `investigate` \| `review-pr` | Matches the file name |
| `writes` | bool | `true` only for `ticket-to-pr` |
| `steps` | ordered list of Step | At least one step |
| `optional_agents` | list of `{agent, when}` | `when` is a short condition the Planner must justify |
| `gates` | list of `plan` \| `diff` | Must be `[plan, diff]` when `writes` is true, otherwise empty |
| `budget` | `{max_seconds, max_calls, max_rounds_per_agent, review_rounds}` | Each value must be at or below its settings ceiling |
| `final_choices` | list of choice IDs | Shown in the "what next" question |

**Step**: `{id, agent | runner, parallel_group?, needs: [step ids], input: [kinds]}`. Steps run in dependency order, and steps that share a `parallel_group` run in parallel.

## Run (table `runs`)

| Column | Type | Notes |
|---|---|---|
| `run_id` | text PK | `run_<uuid>` |
| `pipeline` | text | Pipeline `id`; empty until the Planner has chosen it (a run starts before that) |
| `job_id` | text null | Set when the run was started through `hub__submit_issue` (compatibility) |
| `state` | text | See the state machine below |
| `request` | blob | The user's request text *(blob)* |
| `workflow` | blob | The validated Planner workflow *(blob)* |
| `project`, `env` | text | Validated against `projects.json` |
| `report` | blob null | The Analyst's report *(blob)* |
| `choices` | text | JSON list of final choice IDs |
| `worktree` | text null | Repository-relative worktree path (write runs only) |
| `pr_link` | text null | Prefilled pull request URL after the push |
| `question` | blob null | The question the run asks now: `{text, choices}` or `{text, fields}` *(blob)* |
| `partial`, `failed` | int | Set when the run ended at a budget, or after an agent failed twice |
| `created_at`, `updated_at`, `expires_at` | text (ISO) | Like the existing job tables; retention uses the existing `jobs.retention_days` setting |

### State machine

```text
planning ──▶ running ──▶ awaiting_choice ──▶ done
   │            │  ▲             │
   │            ▼  │             └─(choice starts a new run)─▶ new Run
   │      awaiting_input   (missing project/env/time window; answered via flow__answer)
   │            │
   │            ▼
   │      awaiting_gate ──(approve via Status/CLI)──▶ running
   │            └──(reject)──▶ awaiting_choice
   └──(invalid workflow twice / no pipeline fits)──▶ awaiting_choice
any state ──▶ cancelled (flow__cancel)      running ──(budget hit)──▶ awaiting_choice (partial=true)
running ──(child or model failure, retried once)──▶ awaiting_choice (failed=true)
```

**Every terminal path passes through `awaiting_choice`**, so the "what next" question is always asked (FR-034). `done` is set only after the user answers or after the choice times out at retention.

## RunStep (table `run_steps`)

| Column | Type | Notes |
|---|---|---|
| `run_id`, `step_id`, `round` | text, text, int; PK | One row for each round of a step |
| `agent` | text | Agent name or runner name |
| `round` | int | Part of the key. Starts at 1 and increases with each follow-up question or review round |
| `state` | text | `queued`, `running`, `ok`, `failed`, `refused`, `skipped` |
| `input_digest` | text | SHA-256 of the exact input given to the agent. It lets a test prove Test-agent isolation (AC-4) without storing the input twice. |
| `input` | blob | The recorded input *(blob)*, kept only for the run's retention |
| `output` | blob null | Structured output *(blob)* |
| `calls`, `duration_ms` | int | Feed the budget accounting |

## Evidence (table `run_evidence`)

| Column | Type | Notes |
|---|---|---|
| `run_id`, `source_id` | text PK | `source_id` = `<agent>-<8 hex digits>`, cited in the report. A `seq` column keeps the order of collection |
| `agent` | text | The reader that produced it |
| `tool` | text | Child tool name |
| `summary` | blob | Condensed result *(blob)* |
| `result_id` | text null | The hub's `result_id` for the full result, when one was condensed |

## Gate (table `run_gates`)

| Column | Type | Notes |
|---|---|---|
| `run_id`, `gate` | text PK | `plan` or `diff` |
| `subject` | blob | The plan text or the diff that was shown *(blob)* |
| `created_at` | text | When the gate opened; a gate older than `settings.flow.gateWaitMinutes` expires |
| `state` | text | `pending`, `approved`, `rejected`, `expired` |
| `subject_digest` | text | SHA-256 of the plan or diff that was shown. Approval is valid only for that exact digest. |
| `decided_at` | int null | |
| `channel` | text null | `status-app` or `cli`. Never an MCP tool (FR-047). |

A gate expires after a settings-defined wait. An expired gate moves the run to `awaiting_choice`.

## Worktree (filesystem plus `runs.worktree`)

| Item | Rule |
|---|---|
| Path | `.batonworks/worktrees/<run_id>/`, gitignored, one per write run |
| Branch | `baton/<ticket-key-or-run-id>` |
| Locked paths | The test files written by the Test agent, stored in the `run_steps.output` of the `test` step |
| Removal | After the push, on `baton worktree remove <run_id>`, or at retention |

## Knowledge base entry (files under `kb/`)

| Area | Tracked | Content |
|---|---|---|
| `kb/standards/` | Yes | Report formats (`ticket-analysis.md` with ordered `##` sections), coding standards, testing standards |
| `kb/decisions/` | Yes | One decision per file |
| `kb/private/<alias>/` | No (gitignored) | Project notes: architecture, terms, modules |

## Migration item (report of `ops/migrate.py`)

| Field | Values |
|---|---|
| `item` | `service-task`, `status-task`, `data-folder:<name>`, `client:<client>:config`, `client:<client>:skill`, `client:<client>:rules`, `git-remote` |
| `status` | `changed`, `already-done`, `manual`, `failed` |
| `detail` | Plain-language text: for `manual`, the exact change; for `failed`, Why and Next. Never a configuration value. |
| `backup` | The backup path, when a file was changed |
