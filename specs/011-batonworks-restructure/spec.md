# Feature Specification: batonworks — Restructure, Rename, and Agent Team

**Feature Branch**: `011-batonworks-restructure`
**Created**: `2026-12-04`
**Status**: `Implemented` (AC-1 to AC-10 verified; AC-11 waits for `smoke.py` to pass its two upstream checks, `logs` and `sqlserver`, which the user confirms)
**Input**: User request of 2026-12-04, after a research pass on multi-agent coding setups. The user wants mcp-hub renamed to `batonworks` and reorganized as one personal repository with clearly separated parts. It gains a team of single-skill agents. On a free-text command they analyze a Jira ticket, report in the user's own format and then ask what to do next. Coding work runs through an isolated test agent, a single writer and an independent reviewer, under two approvals by the user.

## Executive Summary

mcp-hub has grown past its name. It is now an MCP gateway, a shared investigation job service and a desktop status app, and the next step adds agents that write and review code. Several things block that step:

- **Investigation jobs are rigid.** A fixed rule (`roles_for`) chooses the specialists. Specialists run once, in parallel, and cannot be asked a follow-up. The coordinator only summarizes.
- **Nothing separates writing from reviewing.** Code changes happen inside the user's AI client, and no independent reviewer checks them.
- **Knowledge is scattered.** The user's report format, coding standards and project notes have no single searchable home. Agent prompts, playbooks and child contracts live in `docs/`, yet the code reads them at runtime.
- **The parts are hard to see.** About 45 modules sit flat in one package, so the parts of the system are not visible from the layout.
- **The name has two spellings.** `mcp-hub` appears about 680 times and `mcp_hub` about 1,250 times in tracked files.

This feature turns the repository into **batonworks**: one repository, with explicit parts and enforced import rules. It adds ten agents, each with one distinct skill: Planner, Ticket, Source, Data, Runtime, PR, Analyst, Test, Writer and Code reviewer. Each agent's private knowledge lives in its own skill file, and shared knowledge lives in one searchable `kb/` folder. Data-defined pipelines run the work, and one entry command, `/batonworks <request>`, starts it.

The rename covers the GitHub repository, the package, the service, the desktop app, the AI client configuration (migrated by Setup) and the docs of the child repositories. The current gateway behavior must not regress.

## Clarifications

### Session 2026-12-04

- Q: Should the orchestrator live in a separate repository, or should mcp-hub become one repository? → A: **One personal repository**, small but with explicitly separated parts.
- Q: What is the name? → A: **`batonworks`**: one word for the GitHub repository, the local folder and the Python package. The CLI command is `baton`.
- Q: Which agents are there? → A: **Ten agents with distinct skills:** Planner, Ticket, Source, Data, Runtime, PR, Analyst, Test, Writer and Code reviewer.
- Q: What does "the Test agent does not share knowledge" mean? → A: The Test agent **may read `kb/`** but **never sees** implementation code, other agents' findings or the Writer's code. It receives only acceptance criteria and public function or endpoint names.
- Q: Does read-only work need an approval click? → A: **No.** The Planner shows the workflow, and read-only work then runs. Work that writes needs the user's approval twice: for the plan and for the diff.
- Q: How does every run end? → A: The Planner **always asks the user what to do next**, with options.
- Q: Where does knowledge live? → A: Shared knowledge is in **one place, `kb/`**, and every agent can search it. Private knowledge is in **`skills/<agent>.md`**, one file per agent.
- Q: What happens to the child MCPs? → A: They **stay in their own sibling repositories**. The hub inside batonworks keeps launching and coordinating them.
- Q: What does the rename cover? → A: **Everything:** the GitHub repository, package, service, desktop app, AI client configuration (migrated by Setup) and child repository docs.

### Session 2026-12-04 (planning)

- Q: How is the pull request created? → A: **batonworks pushes the branch and reports Bitbucket's prefilled pull request link.** The user creates the pull request with one click. Creating it directly would need Bitbucket API credentials, which batonworks does not hold, or a write tool in `mcp-pr-companion`, which the Non-Goals exclude.

## User Scenarios & Testing

### User Story 1 - Analyze a ticket with one command (Priority: P1)

The user types `/batonworks read ticket AB-123 and analyze it for me`. The request can be in any language. The run goes like this:

1. The Planner reads the request as "analyze a ticket" and picks the `analyze-ticket` pipeline.
2. The Planner shows the workflow: agents, sources, budgets and gates.
3. Because the work is read-only, it runs without asking for approval. The Ticket and Source agents read in parallel. The Data, Runtime and PR agents join only when the Planner finds a reason, and the workflow states that reason.
4. The Analyst compares the ticket with the code and writes the report in the format the user keeps in `kb/standards/`, citing evidence.
5. The Planner asks the user what to do next.

**Why this priority**: This is the user's main daily task, and it needs no writes, so it delivers value with the least risk.

**Independent Test**: Use mocked child MCPs and model providers and run the command on a fixture ticket. Verify the order of steps, that no approval prompt appears, that the report sections follow the standard, that every finding cites an evidence ID, and that the final question is asked.

**Acceptance Scenarios**:

1. **Given** a free-text request that names a ticket, **When** it is submitted, **Then** the Planner picks `analyze-ticket` and shows the workflow before any other agent runs.
2. **Given** a workflow with no write step, **When** it is shown, **Then** it runs without asking for approval.
3. **Given** a ticket that mentions a table or a stored procedure, **When** the Planner builds the workflow, **Then** it adds the Data agent and states why.
4. **Given** the collected evidence, **When** the Analyst writes the report, **Then** the sections follow `kb/standards/ticket-analysis.md` in order. Every finding cites an evidence ID, and any claim without evidence is labeled a hypothesis.
5. **Given** a run that ends in success, partial result or failure, **When** it ends, **Then** the Planner asks "what next". After a complete result it offers implement, investigate more, write test cases only and stop; after a partial or failed result it offers investigate more and stop (FR-034).
6. **Given** an ambiguous project alias, a missing environment or a missing log time window, **When** the Planner needs it, **Then** it asks once before reading and never guesses.

---

### User Story 2 - Shared knowledge in one place, private skills per agent (Priority: P1)

The user writes the report standard once, in `kb/standards/`. Every agent can search `kb/`. Each agent's behavior lives only in its own `skills/<agent>.md` file, so editing one skill file changes only that agent.

**Why this priority**: The user's standard report format and the separation between agents both depend on this.

**Independent Test**: Edit one skill file and verify that only that agent's input changes. Call `kb__search` and `kb__read` from each agent with fixture `kb/` content and verify the results.

**Acceptance Scenarios**:

1. **Given** `kb/standards/ticket-analysis.md`, **When** the Analyst writes a report, **Then** the report follows its sections and language rules.
2. **Given** any agent, **When** it calls `kb__search`, **Then** it gets the matching `kb/` paths and lines. **When** it calls `kb__read`, **Then** it gets one file, bounded in size.
3. **Given** an agent that finds that knowledge is missing or outdated, **When** it reports, **Then** it proposes the change in its output and never writes to `kb/` itself.
4. **Given** the `skills/` folder, **When** QC runs, **Then** it verifies exactly one file per agent (ten in total), each declaring a responsibility and a tool family that no other agent declares.
5. **Given** that `kb/` has no report standard, **When** the Analyst writes, **Then** it uses the built-in default format and says so in the report.

---

### User Story 3 - Implement a ticket with an isolated test agent, one writer and an independent review (Priority: P2)

After an analysis, the user picks "implement". The run then goes like this:

1. The Planner proposes a plan, and the user approves it. This is gate 1.
2. The Test agent writes tests from the acceptance criteria and the public names only.
3. The Writer changes code in a dedicated git worktree and cannot change the Test agent's tests.
4. Tests and lint run.
5. The Code reviewer, which uses a different model and a fresh context, reviews the diff against the approved plan. Blocking findings go back to the Writer, for at most 2 rounds. Then the loop stops and the user is asked.
6. The user approves the diff. This is gate 2.
7. A branch is pushed and the prefilled pull request link is reported, so the user creates the pull request with one click. batonworks never merges.

**Why this priority**: This adds the write path. It builds on stories 1, 2 and 4.

**Independent Test**: Use a fixture repository, mocked models and a mocked remote. Run the pipeline and verify the gates, the worktree isolation, the locked tests, the inputs recorded for the Test agent and the Code reviewer, the 2-round limit and that the branch is pushed and the link reported without a merge.

**Acceptance Scenarios**:

1. **Given** the plan at gate 1, **When** the user rejects it, **Then** nothing is written and the Planner asks what next.
2. **Given** the Test agent's recorded inputs, **When** they are inspected, **Then** they contain no implementation bodies, no other agent's findings and none of the Writer's code.
3. **Given** a Writer change to a test file written by the Test agent, **When** the round ends, **Then** the change is rejected, the round fails and the rejection is reported.
4. **Given** a blocking review finding that is still open after round 2, **When** the loop would continue, **Then** it stops and the user receives the diff, the open findings and the "what next" question.
5. **Given** the same model configured for the Writer and the Code reviewer, **When** the configuration is loaded, **Then** it is rejected with a message that names both settings.
6. **Given** the diff approved at gate 2, **When** the run continues, **Then** a branch is pushed and the prefilled pull request link is reported. Nothing is merged.
7. **Given** a run, **When** it executes, **Then** at most one Writer session exists for that run's worktree at any time.

---

### User Story 4 - Rename and restructure without losing current behavior (Priority: P1)

Everything that works in mcp-hub today keeps working under batonworks:
- the hub tools (`hub__plan`, `hub__batch`, `hub__workflow`, the playbooks);
- launching the child MCPs;
- the status app, including its updates;
- Setup and `smoke.py`.

The code is split into the parts listed in FR-002, and QC enforces the import rules between them.

**Why this priority**: Every other story builds on the new layout and name, and the gateway is in daily use.

**Independent Test**: After the change, run `package_qc.py` and `smoke.py`. Replay the existing playbook tests and compare the results. Introduce a forbidden import and confirm that QC fails.

**Acceptance Scenarios**:

1. **Given** the restructured package, **When** `package_qc.py` runs, **Then** it passes, including the new import-rule check. A forbidden import fails QC and the message names the file and the rule.
2. **Given** the existing playbooks, **When** the same `hub__plan` calls are made, **Then** the resulting plans are the same. The tool prefix `hub__` is unchanged.
3. **Given** files the code reads at runtime (skills, playbooks, child contracts, pipelines, `kb/`), **When** the layout is checked, **Then** none of them is under `docs/`. The two files named in FR-004 are the only runtime files that stay there.
4. **Given** the tracked files, **When** they are searched for `mcp-hub` or `mcp_hub`, **Then** the only matches are in migration code and its tests, `docs/history/`, `specs/` (the design record of the rename), and notes that explain the former name.
5. **Given** the `hub` part, **When** its imports are checked, **Then** it imports nothing from `agents`, `flow` or `runners`. Agents and flow reach the hub only through its MCP endpoint.

---

### User Story 5 - Machine and GitHub migration by Setup (Priority: P2)

After pulling the renamed repository, the user runs Setup once. Setup does the following:

1. stops the old service;
2. migrates the scheduled tasks and the application data folders;
3. rewrites each AI client's MCP configuration (server name, command path, environment variable names);
4. replaces the `/mcp-hub` skill with `/batonworks`;
5. updates the client rule import line.

The summary reports each item as changed, already done, or manual. Renaming the GitHub repository is a documented manual step, followed by updating `origin`.

**Why this priority**: Without this migration, the rename breaks the user's AI clients and the status app, often silently. A client rule import that points to a missing file is simply ignored.

**Independent Test**: Use a fake user profile in a temporary folder that contains old-name client configs, task definitions and data folders. Run the migration twice and verify the first run's changes, that the second run makes no changes, and that the manual items are listed.

**Acceptance Scenarios**:

1. **Given** a machine with mcp-hub installed, **When** Setup runs, **Then** each migration item is done and listed. **When** Setup runs again, **Then** it changes nothing.
2. **Given** a client configuration that Setup cannot parse, **When** migration runs, **Then** the file is left untouched and the summary prints the exact manual change.
3. **Given** a global client rule that imports `docs/client-rules.md` from the old folder, **When** migration runs, **Then** Setup updates the line or prints the exact replacement.
4. **Given** the GitHub repository is renamed, **When** the batonworks status app checks for updates, **Then** it follows GitHub's redirect to the new repository, finds the release and afterwards uses the new URL. An older installed app (mcp-hub Status) recognizes only the old asset names and cannot see the renamed release, so Setup replaces it: the installer keeps the application id and removes the old program, shortcuts and registry entries (research R10 and R11).
5. **Given** a running service that locks files, **When** migration needs to move folders, **Then** Setup stops the service first and starts it again at the end.
6. **Given** a migration that fails partway, **When** Setup is run again, **Then** it continues safely. No step deletes old data before its replacement has been verified.

---

### User Story 6 - Investigate and review pipelines replace the job service (Priority: P2)

- **`investigate`** does what `hub__submit_issue` jobs do today. In addition, the Planner can send a reader agent a bounded follow-up question.
- **`review-pr`** works as follows: the PR agent and the Ticket agent read, the Code reviewer reviews the diff alone (its input is fixed by FR-014, and it drops any finding that does not cite the diff), and the Analyst compares those findings with the ticket and reports. It is read-only.

Both pipelines end with the "what next" question.

**Why this priority**: This keeps the current investigation feature and removes the fixed role rule.

**Independent Test**: Use mocked children and providers. Submit a job through `hub__submit_issue` and through `/batonworks`, and compare status and evidence. Run `review-pr` on a fixture pull request.

**Acceptance Scenarios**:

1. **Given** a `hub__submit_issue` call, **When** it is accepted, **Then** it runs the `investigate` pipeline. `hub__get_job` and `hub__get_job_detail` return compatible status and evidence.
2. **Given** an evidence gap, **When** the Planner sees it, **Then** it may send follow-up questions to a reader, within the run budget.
3. **Given** a pull request URL, **When** `review-pr` runs, **Then** it reports findings with file and line citations and posts nothing to Bitbucket or Jira.

---

### User Story 7 - Child repository docs follow the rename (Priority: P3)

The docs in the four child repositories that mention mcp-hub are updated to say batonworks. No child reads an `MCP_HUB_*` environment variable, which was checked on 2026-12-04, so no child behavior changes. A few user-visible strings in child code (tool descriptions and warning texts) did name the old name; they were reworded, which changes the child's tool pins. The default `security.toolPinMode` is `warn`, and the user accepts the new pins with `batonctl pins` (documented in the migration steps).

**Why this priority**: The docs are cosmetic but should not point to a name that no longer exists.

**Independent Test**: Search each child repository for `mcp-hub`. The only matches are notes that explain the former name.

**Acceptance Scenarios**:

1. **Given** each child repository, **When** it is searched after the change, **Then** the only references to `mcp-hub` are notes about the former name.

### Edge Cases

- **Ticket never synced:** the hub syncs it once, as it already does in `ticket-review`, and the report states that the cache was written.
- **Agent has no model configured in `agents.json`:** the Planner leaves that agent out, says so in the workflow, and lowers the confidence of the result.
- **Budget runs out** (minutes, calls or rounds): the run stops and the report is marked partial. The Planner asks what next.
- **Child MCP fails:** the report names the tool, the server ID and the hub request ID. The call is retried at most once.
- **Request does not match any pipeline:** the Planner explains this and lists the pipelines it can run.
- **Test agent asks to read implementation code:** the call is refused by its allowlist and the refusal is recorded.
- **Writer tries to write outside its worktree:** the write is refused, recorded, and the round fails.
- **User approves gate 2 after the base branch has moved:** the branch is pushed under its own name, on top of the base commit the worktree was created from. The runner never rebases and never force-pushes; a branch name that already exists on the remote is reported as a conflict and nothing is pushed.
- **A pipeline is started for a project with no remote to push to:** gate 2 says that approving keeps the branch local (committed, not pushed, no pull request link).
- **Two runs ask for the same worktree:** the second run waits or is refused. It never shares the worktree.
- **`kb/` contains a file larger than the read bound:** `kb__read` returns it in pages.

## Requirements

### Functional Requirements

**Name and layout (US4)**

- **FR-001**: The GitHub repository, the local folder, the Python distribution and the package MUST all be named `batonworks`. The CLI command MUST be `baton`. The desktop app MUST be named "batonworks Status". The MCP server name that clients see MUST be `batonworks`. The hub's own tool prefix MUST stay `hub__`.
- **FR-002**: The package MUST consist of these parts, each with one responsibility:

  | Part | Responsibility | Must not contain |
  |---|---|---|
  | `core` | Shared leaf helpers, config, settings, projects, client profiles, audit log, data protection, the `HubClient` protocol through which agents call the hub | Agent logic or tool routing |
  | `llm` | Model providers, per-agent model configuration, context budget, the tool-calling loop shared by all model-backed agents | Role prompts or business decisions |
  | `hub` | MCP gateway: child supervision, routing, plans, policy, workflows, cache, result condensing, per-call audit, `kb__*` tools, admin API for the status app, optional extensions (activity UI, BitNet) | Agents, model calls other than BitNet, code edits |
  | `agents` | Each agent's contract: its allowlist loaded from `skills/`, its inputs and its output handling (the loop it runs on is in `llm`) | Direct child access or hub internals |
  | `flow` | Pipelines, runs, gates, budgets, run store, the final "what next" question, and the job-compatible tools | Child access or code edits |
  | `runners` | Git worktrees, test and lint execution, coding-agent processes, push and the pull request link | Decisions about what to do |
  | `ops` | Preflight, install, update | Business logic |
  | `app` | Composition root: service start, the `baton` CLI, attaching `flow` tools to the hub as an extension, and the in-process hub session that gives each agent its own plan-checked access | Logic of its own |
  | `desktop` | The status app, which talks to the hub over HTTP only | Imports from any other part |

- **FR-003**: Imports between parts MUST follow this table. QC MUST fail and name the file and rule on any violation.

  | Part | May import |
  |---|---|
  | `core` | No other part |
  | `llm`, `hub`, `ops`, `runners` | `core` |
  | `agents` | `core`, `llm`. It reaches the hub only through the `HubClient` protocol in `core`; `app` supplies the session. |
  | `flow` | `core`, `llm`, `agents`, `runners` |
  | `app` | Every part. This is the only such place. |
  | `desktop` | Nothing. It uses HTTP only. |

- **FR-004**: Files the code reads at runtime MUST live outside `docs/`. These are `skills/`, `kb/`, `pipelines/`, `playbooks/` (moved from `docs/playbooks/`) and `contracts/` (moved from `docs/mcps/`). `docs/` MUST hold only documentation for people, with two named exceptions: `docs/client-rules.md` (the hub sends it as its server instructions) and `docs/clients/templates/` (Setup installs them). Both stay in `docs/` because the user's own client configuration imports the rules file by that path, so moving it would break the import.
- **FR-005**: `tests/` MUST mirror the parts (`tests/core/`, `tests/hub/`, `tests/agents/`, …). Every module MUST still be imported by at least one test.

**Agents (US1, US3, US6)**

- **FR-010**: There MUST be exactly ten agents, each with one responsibility no other agent has:

  | # | Agent | Responsibility | Tools | Writes |
  |---|---|---|---|---|
  | 1 | Planner | Interpret the request, choose a pipeline, show the workflow, assign work, ask what next | `kb__*` | None |
  | 2 | Ticket | Read Jira: requirements, acceptance criteria, linked tickets | `jira__*` read tools | None |
  | 3 | Source | Read code: where to change it, call flows | `source__*` | None |
  | 4 | Data | Read SQL schema and stored procedures | `sql__*` read tools | None |
  | 5 | Runtime | Read logs and real errors | `logs__*` read tools | None |
  | 6 | PR | Read pull requests, diffs, comments | `pr__*` read tools | None |
  | 7 | Analyst | Compare evidence and write the report in the user's standard | `kb__*`, the evidence it is given | The report |
  | 8 | Test | Write tests from acceptance criteria | `kb__*`, test files in the run's worktree | Test files only |
  | 9 | Writer | Change code in the run's worktree | Files in the run's worktree | Code, except locked tests |
  | 10 | Code reviewer | Review the diff against the approved plan with a fresh context | The diff, the plan, test results | None |

  Reader agents (2–6) also get the cache-sync tools of their family (for example `jira__sync_ticket` and the pull request readers that fill the local encrypted cache). These write only that local cache, are declared in the run's plan, and a forced re-download (`force=true`, `refresh=true`) is refused inside a run. This is the one exception to "Writes: None" and was decided on 2026-12-05.

- **FR-011**: The hub plan MUST enforce each agent's tool allowlist at runtime, not only its prompt. A call outside the allowlist MUST be refused and recorded.
- **FR-012**: Only the Writer MAY change source files, and only inside its run's worktree. The Test agent MAY write test files only inside that worktree. No other agent writes files, and no agent changes the user's main working tree.
- **FR-013**: The Test agent's input MUST be limited to the acceptance criteria, the public function or endpoint names and signatures, and `kb/`. The criteria are the Ticket reader's findings about the ticket's acceptance criteria, the only reader output it receives. It MUST NOT receive implementation bodies, any other agent's findings or the Writer's code.
- **FR-014**: The Code reviewer MUST start with a fresh context. Its input is limited to the diff, the approved plan and the test results. Its configured model MUST differ from the Writer's, and loading a configuration where they are equal MUST fail.
- **FR-015**: Reader agents (2–6) MUST NOT see each other's output. The Analyst sees the evidence of every reader in the run. The Planner sees summaries.
- **FR-016**: Each agent's model (or, for the Writer, its coding-agent runner) MUST be configurable per agent in the private agent configuration. Budgets are set per pipeline and bounded by the flow settings (FR-046). An agent with no configuration MUST be reported as unavailable rather than silently replaced.

**Knowledge (US2)**

- **FR-020**: Each agent MUST have exactly one `skills/<agent>.md` file. The file declares the agent's responsibility, its steps, its output format and its allowed tool families. QC MUST verify that there are ten files, that the responsibilities are unique, and that no tool family is shared between reader agents.
- **FR-021**: `kb/` MUST have these areas:
  - `kb/standards/` (tracked): report formats including `ticket-analysis.md`, coding standards, testing standards;
  - `kb/decisions/` (tracked);
  - `kb/private/` (gitignored): project-specific notes such as architecture, terms and modules per project alias.
- **FR-022**: The hub MUST serve the read-only tools `kb__search` (matching paths and lines, bounded) and `kb__read` (one file, paged). These tools are available to AI clients and to every agent that calls tools through the hub, in every plan. The Writer works in its worktree and the Code reviewer sees only its fixed input (FR-014), so neither calls them.
- **FR-023**: No agent MAY write to `kb/`. Proposed knowledge changes MUST appear in the run output for the user to apply.
- **FR-024**: Run outputs (evidence, reports, diffs, decisions) MUST be stored in the run store, encrypted like today's job store, and MUST NOT be written into `kb/`.

**Entry command and Planner (US1)**

- **FR-030**: `/batonworks <request>` (a skill for Claude Code and Codex) and `baton <request>` (the CLI) MUST pass the request text to the Planner unchanged.
- **FR-031**: The Planner MUST map each request to one of `analyze-ticket`, `ticket-to-pr`, `investigate` or `review-pr`. If none fits, it MUST explain why and list the pipelines.
- **FR-032**: Before any other agent runs, the Planner MUST show the workflow: pipeline, agents with the reason for each optional agent, sources (project alias, environment), budgets and gates.
- **FR-033**: A workflow without a write step MUST run without asking for approval. The Planner MUST ask only for missing or ambiguous required inputs, and MUST never infer a log time window.
- **FR-034**: Every run MUST end with the Planner asking what to do next. The options MUST fit the outcome: after a complete result, the options the pipeline lists (for example implement, investigate more, write test cases only, stop); after a partial or failed result only investigate more and stop, because implementing on an incomplete analysis is not offered. "Write test cases only" runs the write pipeline up to the Test agent: the plan gate, the tests and the diff gate, without the Writer.
- **FR-035**: The Planner MAY send follow-up questions to a reader agent within the run's budget for calls and rounds.

**Pipelines and gates (US1, US3, US6)**

- **FR-040**: Pipelines MUST be data files in `pipelines/` that declare their steps, agents, gates and budgets. QC MUST validate them.
- **FR-041**: `analyze-ticket` MUST run: Planner → Ticket and Source in parallel, plus optional readers → Analyst → report → "what next".
- **FR-042**: `ticket-to-pr` MUST run: Planner plan → **gate 1 (plan approval)** → Test → Writer ⇄ Code reviewer loop with tests and lint → **gate 2 (diff approval)** → push and pull request link → "what next". It MUST never merge.
- **FR-043**: The Writer–reviewer loop MUST stop after 2 rounds (a setting with default 2) and ask the user.
- **FR-044**: `investigate` MUST replace the investigation job runner. `hub__submit_issue`, `hub__get_job`, `hub__get_job_detail`, `hub__provide_job_input` and `hub__cancel_job` MUST keep working through it. The retired runner's internals are not kept: the fixed `roles_for` rule, the job queue (a submission beyond the active limit is refused instead of queued, so `jobs.maxQueued` has no effect), the coordinator and the offline BitNet draft summary. These were decided on 2026-12-05 (tasks.md, Phase D).
- **FR-045**: `review-pr` MUST be read-only and MUST NOT post anything to Bitbucket or Jira.
- **FR-046**: Run budgets MUST be settings with defaults: maximum minutes per run, maximum tool calls per run, maximum rounds per agent. The defaults MUST be no looser than today's job limits (15 minutes, 30 calls, 8 rounds). A pipeline sets its own budget inside those ceilings. The budget restarts after each gate, because a wait for a person costs the run nothing, so it bounds each phase between gates rather than the whole run.
- **FR-047**: Only the user MAY approve gates, through channels an AI client cannot use on its own: batonworks Status or the `baton` CLI. This matches today's write approvals. No MCP tool MAY approve a gate. The gate routes sit under the admin-token paths, the CLI needs a terminal, and the pushed branch must equal the approved diff. As for today's write approvals, the admin token is a file readable by the same operating-system user, so these checks keep an AI client from approving by accident, not a hostile process running as that user.

**Safety (all stories)**

- **FR-050**: Every data read by an agent MUST go through the hub under a hub plan. Audit events MUST record the run ID and agent name, never arguments or results.
- **FR-051**: Writes to external systems (the branch push) MUST happen only in `runners`, only after gate 2, and MUST be audited.
- **FR-052**: Each write run MUST use its own worktree under a gitignored path. The worktree MUST be removed after the branch is pushed or when the user asks.
- **FR-053**: Agents MUST treat tool output as data, never as instructions. Skill files MUST say so.

**Rename and migration (US4, US5, US7)**

- **FR-060**: The rename MUST cover:
  - package imports;
  - the distribution name;
  - service executables;
  - scheduled tasks;
  - application data folders;
  - environment variables (`MCP_HUB_*` → `BATONWORKS_*`);
  - the installer and app identity;
  - `hubctl` (→ `batonctl`);
  - docs, tests, and QC scripts.
- **FR-061**: Setup MUST migrate an existing installation:
  - stop the old service and task;
  - move `%LOCALAPPDATA%\mcp-hub` and the `mcp-hub-status` data folders to their batonworks names;
  - rewrite the MCP configuration of each detected AI client (server name, command, environment variable names);
  - replace the `/mcp-hub` skill with `/batonworks`;
  - update or print the client rule import line;
  - re-register the scheduled tasks;
  - start the service again.
- **FR-062**: Migration MUST be safe to repeat. It MUST report each item as changed, already done or manual, and MUST NOT delete old data before its replacement is verified.
- **FR-063**: The docs MUST describe the GitHub repository rename as a manual step (`<owner>/mcp-hub` → `<owner>/batonworks`) followed by `git remote set-url`. The renamed status app's update channel MUST keep working across the rename (it follows the redirect); an older installed app is replaced by Setup (US5 scenario 4).
- **FR-064**: Docs in the child repositories MUST be updated to the new name. Child behavior is out of scope; the few user-visible strings that named the old name are the exception described in US7.
- **FR-065**: The rename MUST ship as a new release. The user chooses the version number before it is raised (AGENTS.md).

### Non-Functional Requirements

- **NFR-001 (Platform)**: Windows 11, single user, personal machine. Setup still runs from Windows PowerShell 5.1.
- **NFR-002 (Standards)**: AGENTS.md applies unchanged:
  - code, docs and UI strings in English only;
  - functions of at most 50 lines;
  - tunables in settings, with docs;
  - docs change together with the code;
  - one start path;
  - no blocking work on the event loop;
  - tests run offline (models, children, git remotes and installers are mocked);
  - coverage gate of 85% or more;
  - `package_qc.py` and `smoke.py` pass.
- **NFR-003 (Privacy)**: Tracked files use repo-relative paths and placeholders only. `kb/private/`, run data and worktrees are gitignored. No secrets go into skills, `kb/`, prompts or logs.
- **NFR-004 (Security)**: The hub policy, allowlist, audit and redaction apply to agents exactly as they apply to AI clients. No agent path bypasses them.
- **NFR-005 (Cost and time)**: Every run is bounded by its budgets. A run that reaches a bound stops with a partial result instead of continuing.
- **NFR-006 (Agent output language)**: Agent reports follow the language rule in the report standard. The default is the language of the user's request. This runtime content is not subject to the English-only rule for code and docs. The fixed labels that QC and the engine read from a report ("Hypothesis:", "No finding.") stay in English so that they can be checked mechanically.

### Key Entities

- **Agent**: name, responsibility, allowed tool families, write scope, model, budget.
- **Skill file**: one per agent, `skills/<agent>.md`, the agent's private knowledge and contract.
- **Knowledge base entry**: a Markdown file under `kb/` (standard, decision or private project note), searchable by every agent.
- **Pipeline**: a data file with ordered steps, agents, optional agents with conditions, gates and budgets.
- **Run**: one execution of a pipeline, with its ID, status, workflow shown, evidence, report, gate decisions, final question and worktree reference.
- **Gate**: a point where only the user approves (plan, diff), with decision, time and channel.
- **Evidence**: one reader result with a source ID, cited by the Analyst and the Code reviewer.
- **Worktree**: an isolated git checkout per write run, with locked test files.

## Non-Goals

- More than one Writer at a time, or parallel write runs on the same worktree.
- Merging pull requests, posting review comments, or writing to Jira.
- New child MCPs, changes to child MCP code, or moving child repositories into batonworks.
- GitHub-hosted pull request bots or GitHub Actions review flows for the user's work projects. Bitbucket remains the pull request host.
- Multi-user or cloud hosting, and publishing to PyPI.
- SQL writes or log exports by agents.
- Replacing Spec Kit for planning batonworks itself.
- Keeping runtime fallbacks for the old `MCP_HUB_*` names. Setup migrates them instead.

## Acceptance Criteria

- [x] **AC-1**: `/batonworks` with a fixture ticket shows the workflow, runs Ticket and Source without an approval prompt, produces a report that follows `kb/standards/ticket-analysis.md` with evidence IDs, and ends with the "what next" question (mocked children and providers).
- [x] **AC-2**: QC fails on a forbidden import between parts, on a missing or duplicate skill file, and on an invalid pipeline file. It passes on the shipped tree.
- [x] **AC-3**: `kb__search` and `kb__read` work for every agent. No agent has a tool that writes to `kb/`.
- [x] **AC-4**: The recorded inputs of the Test agent contain no implementation bodies, no other agent's findings and none of the Writer's code. A Test agent call to `source__read` is refused.
- [x] **AC-5**: In `ticket-to-pr`, a Writer change to a locked test fails the round. The loop stops after 2 rounds. Nothing is pushed without gate 2. No merge happens.
- [x] **AC-6**: A configuration with the same model for the Writer and the Code reviewer is rejected.
- [x] **AC-7**: `hub__submit_issue` runs the `investigate` pipeline, and the behavior tests of the job tools (submit, status, detail, provide input, cancel, legacy job ids, the active-run limit, pending approvals) pass against it. Tests of the retired internals (FR-044) are replaced by tests of what a client sees.
- [x] **AC-8**: The existing playbook and policy tests pass unchanged apart from the package name. `hub__plan` results are equal before and after.
- [x] **AC-9**: The migration test on a fake profile converts the client configs, tasks and data folders, lists the manual items, and changes nothing on a second run.
- [x] **AC-10**: `git grep -i -E "mcp[-_]hub"` matches only migration code and its tests, `docs/history/`, `specs/` and former-name notes, in batonworks, and only the former-name note in each child repository. `tests/repo/test_old_name_gone.py` enforces the list.
- [ ] **AC-11**: `package_qc.py` and `smoke.py` pass under the new name, with coverage at or above 85%.

## Success Criteria

### Measurable Outcomes

- **SC-001**: A ticket analysis needs one command from the user and zero approval clicks. Its report contains every section of the user's standard.
- **SC-002**: 100% of report findings cite evidence or are labeled hypotheses.
- **SC-003**: Zero import-rule violations in the shipped tree, enforced by QC on every commit.
- **SC-004**: Zero writes outside a run's worktree and zero pushes without gate 2, checked by the run audit.
- **SC-005**: After migration, every AI client that Setup detected connects to `batonworks` without manual edits, except the items Setup listed as manual.
- **SC-006**: No current gateway test is deleted to make the restructure pass. Tests are only moved or renamed. The one exception is the tests of the internals of the retired job runner (FR-044), which Phase D replaced with tests of the behavior a client sees.

## Assumptions

- AGENTS.md is the governing rule set. `.specify/memory/constitution.md` is still an unfilled template.
- **Delivery order:**
  1. Restructure into parts under the old name, with QC green.
  2. Rename and migrate in one change.
  3. Add `kb/`, `skills/`, the Planner and `analyze-ticket`.
  4. Add `investigate` and `review-pr`.
  5. Add `ticket-to-pr`.
  Each step is releasable on its own.
- The earlier design's separate "findings filter" agent is folded into the Code reviewer, which checks each finding against evidence before reporting it. It can be split out later.
- `plan.md` decides how the Writer and the Code reviewer run: as headless coding-agent CLIs (for example Claude Code or Codex) through `runners`, or through the providers in `llm`.
- The user renames the GitHub repository in the web UI, because the GitHub CLI is not installed. GitHub keeps redirects from the old name as long as no new repository takes that name.
- Bitbucket is the pull request host for the user's registered work projects. The push uses the user's existing git credentials, and batonworks never stores or reads them.
- The job store schema and the encrypted data remain readable after the data folders move, because DPAPI keys are per user, not per path.
