# Implementation Plan: batonworks — Restructure, Rename, and Agent Team

**Branch**: `011-batonworks-restructure` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/011-batonworks-restructure/spec.md`. The user accepted it as written, together with the planning amendment on pull request links.

## Summary

The plan has three threads:

- **Restructure.** Turn the flat `mcp_hub` package into nine parts with one-way imports enforced by QC, and move the files read at runtime out of `docs/`.
- **Rename.** Rename everything to `batonworks`, with a migration that Setup runs on the user's machine.
- **Agent team.** Build the ten-agent team on the existing pieces:
  - the provider loop from `agents/`;
  - the encrypted job store;
  - `create_mcp_server`'s tool-provider hook;
  - the hub plan and policy.

Agents reach the hub through in-process MCP sessions, so the hub enforces every allowlist (research R1, R2). The Writer is a headless coding CLI inside a guarded git worktree (R3, R5). The Test agent and the Code reviewer never touch the repository (R4). The work ships in five phases, each releasable on its own (R17).

## Technical Context

**Language/Version**: Python 3.12 (`requires-python >=3.12`); PowerShell 5.1 and 7 for Setup and `batonctl`

**Primary Dependencies**:
- mcp 2.2 (server, client, `shared.memory` streams), starlette, uvicorn, httpx2, jsonschema;
- provider SDKs `openai`, `anthropic`, `google-genai` (already present);
- PySide6-Essentials for the status app;
- external CLIs: `git` (required for write runs), `claude` or `codex` (Writer runner, optional until Phase E).

No new Python dependency.

**Storage**: SQLite job store with DPAPI-protected blobs (`config/private/jobs.sqlite3`), gaining additive `runs*` tables. Markdown and JSON files in `skills/`, `kb/`, `pipelines/`, `playbooks/`, `contracts/`.

**Testing**: `unittest` under `coverage` (≥85%) through `scripts/package_qc.py`; `scripts/smoke.py`. Models, children, git remotes, CLIs and installers are mocked; `MCP_HUB_E2E` becomes `BATONWORKS_E2E`.

**Target Platform**: Windows 11, single user; the shared service runs on `127.0.0.1`

**Project Type**: Local service, CLI and desktop app, all in one repository

**Performance Goals**:
- An `analyze-ticket` run on a typical ticket finishes within its budget (default 10 minutes, at most 30 child calls).
- Hub tool-call overhead stays as it is today (no extra socket hop: R1).

**Constraints**:
- AGENTS.md code standards (≤50-line functions, English only, offline tests, nothing that blocks the event loop);
- one start path;
- no secrets in tracked files;
- the gateway must not regress in any phase.

**Scale/Scope**:
- about 45 modules moved;
- about 290 tracked files renamed;
- 10 skill files, 4 pipelines, about 12 new modules;
- 6 AI client types to migrate;
- 4 child repositories with doc-only changes.

## System Architecture & Data Flow

### Parts and imports (FR-002, FR-003)

```text
                         app  (composition root: service start, `baton` CLI)
          ┌──────────┬────┴─────┬───────────┬─────────┐
          ▼          ▼          ▼           ▼         ▼
        flow ──▶  agents      hub         ops     (desktop: HTTP only, imports nothing)
         │  │        │         │  ▲
         │  └──▶ runners      │  │ in-process MCP session (HubClient protocol in core)
         ▼           │         │  └────────────── agents / flow call tools here
        llm ◀────────┘         ▼
         └──────────────▶    core   ◀── every part
```

The arrows show which part may import which. `agents` and `flow` never import `hub`: they hold a `HubClient` that `app` built from the hub's `Server`.

### Request flow: `/batonworks read ticket AB-123 and analyze it for me`

```text
AI client ──flow__start──▶ hub (MCP endpoint) ──ToolProvider──▶ flow
flow: create Run(state=planning) ─▶ Planner (llm loop, kb__* via HubClient) ─▶ workflow JSON
flow: validate workflow against pipelines/analyze-ticket.json ─▶ Run(state=running), return workflow to client
flow: per reader agent ─▶ HubClient session(run_id, agent) ─▶ hub__plan(servers=[agent family], read-only)
      reader loop ─▶ hub policy + cache + audit(run_id, agent) ─▶ child MCP ─▶ Evidence(source_id)
flow: Analyst(evidence + kb standard) ─▶ report (sections checked against kb/standards/ticket-analysis.md)
flow: Run(state=awaiting_choice, choices) ─▶ client polls flow__status ─▶ user picks ─▶ flow__answer
```

### Write flow: `ticket-to-pr` (US3)

```text
choice "implement" ─▶ new Run(ticket-to-pr) ─▶ Planner plan ─▶ Gate plan: pending
user approves in Status app or `baton approve` (admin API, digest-checked) ─▶ running
runners.worktree: create .batonworks/worktrees/<run>/ on branch baton/<key>
Test agent (llm loop, inputs: criteria + public signatures + kb) ─▶ test files ─▶ written + locked
loop (≤ review_rounds):
   Writer (coding CLI in worktree) ─▶ worktree guard (R5) ─▶ checks (tests, lint)
   Code reviewer (llm, inputs: diff + plan + check results) ─▶ cited findings
   blocking findings ─▶ next round, else exit loop
Gate diff: pending ─▶ user approves ─▶ runners.remote: push ─▶ prefilled PR link ─▶ awaiting_choice
```

### Key mechanisms

- **HubClient (R1, R2)**:
  - `core/hub_client.py` defines the protocol.
  - `app/hub_session.py` implements it with mcp memory streams against the hub `Server`, and registers the server-side session in `HubRuntime.internal_sessions` with `(run_id, agent)`.
  - `hub/planning/hub_plan.py` treats the Planner workflow as the confirmation for internal sessions only, and adds `run_id` and `agent` to the audit events.
- **ToolProvider (R13)**: `create_mcp_server(runtime, providers=[...])`. `flow.tools.FlowTools` serves `flow__*` and the compatible `hub__*` job tools.
- **Knowledge tools (R7)**: `hub/kb.py`, registered like the hub's own tools. Policy treats `kb__*` as always allowed in a plan.
- **Gates (FR-047)**: admin API routes in `hub/admin/runs_api.py`, which call `flow` through a duck-typed `GateController` that `app` passes in. The status app gets a "Waiting for you" card.
- **Budgets**: `flow/budget.py` counts calls, rounds and time per run. Its ceilings come from `settings.flow` (a new section that replaces `settings.jobs` for run limits; the old keys stay accepted as aliases for one release).

## Data Models & Interface Contracts

- Entities, tables and the run state machine: [data-model.md](data-model.md).
- MCP tools (`kb__*`, `flow__*`, compatible `hub__*` job tools), admin API, `baton` CLI and the client skill: [contracts/tools-and-api.md](contracts/tools-and-api.md).
- Skill files, pipeline files, `agents.json`, report standard, project commands: [contracts/files.md](contracts/files.md).
- Name map and migration order: [contracts/migration.md](contracts/migration.md).

## Constitution Check (AGENTS.md)

`.specify/memory/constitution.md` is an unfilled template, so AGENTS.md is the constitution.

| Rule | How this plan complies | Status |
|---|---|---|
| English only | Skill files, pipelines and `kb/standards` templates are English. Only agent *output* follows the user's language (spec NFR-006). | Pass |
| ≤50-line functions, no duplication | New modules are small, and the provider loop is reused (moved, not copied) | Pass |
| Unit tests for core features, offline | Every new module has a test. Models, CLIs, git remotes and children are mocked, and waits are bounded. | Pass |
| Keep the architecture (one-way deps) | The dependency chain in AGENTS.md is **rewritten** to the new parts table in Phase A, together with `docs/architecture.md` (docs change with the code) | Pass (planned amendment) |
| Core never depends on extensions | `activity_ui` and `bitnet` move to `hub/ext/`. `flow` attaches only through ToolProvider, installed by `app`. | Pass |
| No blocking work on the event loop | git, CLI and test processes use `asyncio` subprocesses. `kb` search and store access use `asyncio.to_thread`. | Pass |
| Tunables go in settings | New `settings.flow` and `settings.kb` sections, documented in `docs/settings.md` | Pass |
| Docs change with code | Every phase updates its owning docs. `check_docs.py` learns the new paths. | Pass |
| One start path | `batonctl.ps1 start` replaces `hubctl.ps1 start` with the same bootstrap and preflight | Pass |
| Privacy and paths | Contracts use `<owner>` and `~`. `kb/private/`, `.batonworks/` and run data are gitignored. Migration output never prints values. | Pass |
| Ask before raising the version | Phase B and every later release asks the user first | Pass |
| Don't change mcp-hub from a client session | The work happens in this repository through Spec Kit tasks | Pass |

## Project Structure

### Documentation (this feature)

```text
specs/011-batonworks-restructure/
├── spec.md
├── plan.md              # this file
├── research.md          # R1–R17
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── tools-and-api.md
│   ├── files.md
│   └── migration.md
└── tasks.md             # next: /speckit-tasks
```

### Source code (after Phase B; `←` names today's module)

```text
src/batonworks/
├── core/          jsonio, textnorm, clients, tool_meta, progress, process_tree,
│                  config, settings, child_requirements, client_profiles, projects,
│                  private_templates, audit, audit_events, update_state, security/dpapi,
│                  extensions (the contracts between parts: observers, plan assist, condensers,
│                  ToolProvider, extension flags); cache_key in tool_meta, parse_window in textnorm,
│                  child_environment in config
│                  + hub_client.py (protocol only)
├── llm/           providers ← agents/providers, config ← agents/config,
│                  harness ← agents/harness, loop.py ← agents/specialists (generic loop part)
├── hub/           server, http, bridge, bridge_proxy, service_config, instructions,
│                  resources, schema_rewrite, events, call_observers,
│                  hub_settings, batch, tool_pins, kb.py (new)
│   ├── children/  children, child_lifecycle, child_logs, config_sources
│   ├── planning/  (unchanged inside)
│   ├── results/   (unchanged inside)
│   ├── admin/     ← dashboard/ (api, settings_api, update_api) + control ← control.py + runs_api.py (new)
│   └── ext/       activity_ui/, bitnet/
├── agents/        skill_file.py (parser), roster.py (10 AgentSpecs), readers.py
│                  ← agents/specialists (role part), planner.py, analyst.py,
│                  test_agent.py, code_reviewer.py, writer.py (prompt + CLI request)
├── flow/          engine.py, team.py, pipelines.py, planner_contract.py, budget.py, gates.py,
│                  write_run.py (write phase), signatures.py, flow_tools.py, run_store.py,
│                  store.py ← jobs/store, activity_store.py, approvals.py (pending writes),
│                  compat_jobs.py ← jobs/runner (the `hub__*` job tools), common.py,
│                  defaults/ (one built-in copy of each report standard)
├── runners/       worktree.py, checks.py, coding_cli.py, remote.py
├── ops/           preflight, update_runner, migrate.py (new)
├── app/           service ← service, bootstrap, stdio ← server.serve/main, hub_session.py, cli.py
│                  (`__main__.py` stays at the package root)
└── desktop/       (unchanged inside; names and paths renamed; "Waiting for you" card)

skills/            planner.md ticket.md source.md data.md runtime.md pr.md
                   analyst.md test.md writer.md code-reviewer.md   (← docs/agents/*.md for readers)
kb/                standards/ticket-analysis.md, standards/coding.md, standards/testing.md,
                   decisions/, private/ (gitignored)
pipelines/         analyze-ticket.json, ticket-to-pr.json, investigate.json, review-pr.json
playbooks/         ← docs/playbooks/
contracts/         ← docs/mcps/
scripts/           batonctl.ps1 ← hubctl.ps1, setup.ps1 (+ "Move from mcp-hub" step),
                   check_agents.py (new), check_leaks.py (fixed)
tests/             core/ llm/ hub/ agents/ flow/ runners/ ops/ app/ desktop/ helpers/
                   repo/ (repo-wide checks: module boundaries, surface contract, code standards, docs, leaks)
```

**Structure Decision**: a single package with sub-packages, one `pyproject.toml` and one `uv.lock` (spec: one small personal repository). Part boundaries are enforced by QC (R12), not by separate distributions.

## Phased Implementation Strategy

Each phase ends with `package_qc.py` and `smoke.py` passing. A phase that changes user-visible behavior ends with the version question (AGENTS.md).

### Phase A — Restructure in place (old name, no behavior change) — US4

1. Fix `check_leaks.py` for non-ASCII paths (R16).
2. Rewrite `tests/test_module_boundaries.py` to use the parts table (R12). While the moves are in progress, today's 14 violations are tolerated through a short list that item 7 removes.
3. Move modules into `core/ llm/ hub/ agents/ flow/ ops/ app/` with `git mv` and update the imports. Move `activity_ui` and `bitnet` to `hub/ext/`, and `dashboard` to `hub/admin/`.
4. Generalize `job_runner` in `create_mcp_server` into a `ToolProvider` list (R13).
5. Move `docs/agents` → `skills/`, `docs/playbooks` → `playbooks/`, `docs/mcps` → `contracts/`. Update the loaders, `check_docs.py`, links and `DOCS_ROOT` users.
6. Mirror `tests/` to the parts.
7. Clear the remaining violations: shared contracts and pure helpers move into `core/`, and the stdio entry moves into `app/`. The test then requires no violation. Of the surface baselines in `tests/contract_baseline/`, only `entry_points.json` changes during Phase A, because it records module paths. It is regenerated on purpose, with the same script names. The other five stay byte-identical.
8. Rewrite AGENTS.md "Keep the architecture" and `docs/architecture.md` for the new parts.

**Exit**: identical tool lists, routes, settings, audit events and `hub__plan` results before and after (AC-8), and QC fails on a forbidden import (AC-2, partly). Measured at the start of Phase A: 14 violations of the parts table in the flat layout; T021 clears them.

### Phase B — Rename and migration — US4, US5, US7

1. Rename the package and distribution, the script entry points, `hubctl` → `batonctl`, the `MCP_HUB_*` → `BATONWORKS_*` environment variables, the task names, the data folder names, the desktop identity (keep the AppId: R10), the release workflow asset names, the client templates, the MCP server name and the docs.
2. Implement `ops/migrate.py` and the Setup step (contracts/migration.md, R9), with fake-profile tests (AC-9).
3. Check that the desktop update client follows redirects (R11).
4. Update the docs in the four child repositories (separate commits in each repository).
5. Ask for the version, merge, and let the release workflow publish `batonworks-status-setup-*`.
6. The user renames the GitHub repository, pulls, moves the folder and runs Setup. Follow [quickstart.md](quickstart.md) §B.

**Exit**: AC-10, AC-11 and AC-9 pass, and the user's clients connect to `batonworks`.

### Phase C — Knowledge, skills, Planner, `analyze-ticket` — US1, US2

1. `kb/` layout, `hub/kb.py` (`kb__search`, `kb__read`), the policy allowance and `settings.kb`.
2. The 10 skill files, `agents/skill_file.py`, `agents/roster.py` and `scripts/check_agents.py` (AC-2).
3. `core/hub_client.py`, `app/hub_session.py`, the internal-session registry and the plan confirmation for internal sessions (R1, R2), with a test proving that an HTTP session cannot use it.
4. `flow/engine.py`, `pipelines.py`, `budget.py`, the run store tables, and `flow__start|status|detail|answer|cancel`.
5. Planner (R14), reader agents on HubClient, the Analyst with the report-standard check, and the "what next" question.
6. `baton` CLI (`run`, `status`, `answer`) and the `/batonworks` client skill template.
7. Extend `agents.json` and `agent-status` for the ten agents, with the old role aliases (contracts/files.md).

**Exit**: AC-1 and AC-3 pass.

### Phase D — `investigate` and `review-pr` — US6

1. Port the investigation job onto the engine (`investigate` is a pipeline file; `flow/compat_jobs.py` serves the `hub__*` job tools). The job tools map onto runs, and behavior tests of what a client sees replace the tests of the retired runner's internals (AC-7).
2. Planner follow-up questions within the budget (FR-035).
3. `review-pr` pipeline: PR + Ticket → Code reviewer (on the PR diff from evidence) → Analyst. It posts nothing.
4. Remove `roles_for` and the old `JobRunner` execution path once AC-7 passes.

**Exit**: AC-7 passes.

### Phase E — `ticket-to-pr` — US3

1. `runners/worktree.py` (create, guard, lock, remove), `checks.py`, `coding_cli.py` (verify the `claude` and `codex` headless flags against the installed versions first) and `remote.py` (push and PR link).
2. The Test agent (structured test files), the Code reviewer (cited findings, drop uncited ones) and the Writer request builder.
3. Gates: `flow/gates.py`, the admin `runs_api.py`, the status app card, and `baton approve|reject`, all digest-checked.
4. The review loop (`review_rounds` = 2), the Writer/reviewer model conflict check, and the project command inputs.

**Exit**: AC-4, AC-5 and AC-6 pass.

## Risks & Mitigation

| # | Risk | Mitigation |
|---|---|---|
| 1 | The rename breaks the user's daily gateway | Phase A (moves only) and Phase B (names only) are separate. Migration copies before renaming, keeps `.migrated` folders and `.mcp-hub.bak` files, and can be rerun. |
| 2 | A client config gets corrupted by the migration | Parse, edit the single entry, validate, write atomically, keep a backup. An unparseable file is reported as `manual` with the exact change (R9). |
| 3 | The global client rule import silently points to the old folder | The migration rewrites the line in `~/.claude/CLAUDE.md` and the Codex `AGENTS.md` section, and the summary lists it. `quickstart.md` includes a check command. |
| 4 | The old status app cannot find updates after the GitHub rename | Redirect-following verified in Phase B. Setup installs the new app anyway (same AppId, in-place upgrade). |
| 5 | An external client abuses the plan-confirmation bypass | The bypass exists only for in-memory sessions registered by `app` (object identity), and a test shows an HTTP session is refused (R2). |
| 6 | The Writer escapes the worktree or edits tests | CLI sandbox flags plus the independent post-round guard: revert locked paths, check the main tree is unchanged, fail the round (R5). |
| 7 | Test-agent isolation leaks implementation details | The Test agent has no repository tools, only extracted signatures. `input_digest` and the recorded inputs are asserted in tests (AC-4). |
| 8 | Planner mis-routing or invalid output | Schema-validated workflow, one retry, then explanation and the "what next" question (R14). Explicit keys and URLs are pre-parsed hints. |
| 9 | Costs or time run away | Per-run and per-agent budgets with settings ceilings. Partial results end at `awaiting_choice`. |
| 10 | Coverage falls below 85% with the large new code | Each phase adds tests for its modules, with shared fakes in `tests/helpers/` (fake HubClient, fake provider, fake CLI, fake git). |
| 11 | Headless CLI flags change between versions | One constant per runner. Phase E starts with a flag check against the installed CLI, and a mismatch disables that runner with a clear status. |
| 12 | Old `agents.json` role names stop working | One-release alias map (`coordinator` → `analyst`, `logs` → `runtime`, `sql` → `data`) reported by `agent-status` |
| 13 | Spec drift during five phases | Each phase updates its owning docs. `/speckit-converge` runs after Phase E. |

## Complexity Tracking

| Addition | Why needed | Simpler alternative rejected because |
|---|---|---|
| In-process MCP sessions per agent | Allowlists enforced by the hub (FR-011, NFR-004) | Direct `call_child_tool` skips the plan gate |
| Migration that edits files outside the repository | Spec FR-061: the clients must keep working after the rename | Prompt-only migration leaves six clients for the user to fix by hand (it is kept as the fallback) |
| Second agent runtime (coding CLI) for the Writer | Code-editing quality and the user's existing subscriptions | Our own edit loop is a large new surface with weaker results |
| Additive run tables plus job compatibility mapping | Keep `hub__submit_issue` clients working (FR-044) | Breaking the job tools would break existing client rules and skills |
