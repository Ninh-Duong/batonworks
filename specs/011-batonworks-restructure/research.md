# Research: batonworks — Restructure, Rename, and Agent Team

Phase 0 decisions for [spec.md](spec.md). Each entry lists the decision, why it was chosen, and the alternatives that were rejected. The facts were taken from the code on 2026-12-04 (mcp SDK 2.2.0, package `mcp_hub` 0.11.0).

## R1 — Agents reach the hub through in-process MCP sessions

- **Decision**: The `app` part opens one in-process MCP client session per agent call scope. It uses `mcp.shared.memory.create_client_server_memory_streams`, which ships in mcp 2.2.0, against the hub's own `Server` object. `core/hub_client.py` defines a small `HubClient` protocol (`plan`, `call`, `close`). The `agents` and `flow` parts depend only on that protocol.
- **Rationale**:
  - Every agent call takes the same path as an AI client: `hub__plan`, then policy, allowlist, cache, condensing and audit. This satisfies FR-011, FR-050 and NFR-004.
  - No loopback network is involved, and no bearer token is read from disk.
  - The `hub` part still imports nothing from `agents` or `flow`.
- **Alternatives rejected**:
  - **HTTP loopback to `127.0.0.1:<port>/mcp`.** It works, but it needs the service token inside the process and adds a socket hop to every call.
  - **Keep today's direct `runtime.call_child_tool`.** This path skips `hub__plan`, so agent allowlists would remain prompt-only. That violates FR-011.

## R2 — Internal sessions are marked by construction, not by a claim

- **Decision**: Only `app` can create an in-memory session. `HubRuntime` keeps a registry of these server-side session objects, keyed by run ID and agent name. Inside an internal session, `hub__plan` accepts the Planner's workflow as the confirmation, so no `confirm_token` round-trip is needed, and it tags audit events with `run_id` and `agent`. An HTTP or stdio session can never be in this registry.
- **Rationale**: Read-only runs proceed without an approval click (FR-033), yet no external client can claim to be "the flow" to skip playbook confirmation.
- **Alternatives rejected**:
  - A client-name or header flag. Any client can forge it.
  - A per-start secret passed in request `_meta`. It works, but it is more moving parts than object identity.

## R3 — The writer runs as a headless coding-agent CLI inside the worktree

- **Decision**: The Writer runs through `runners/coding_cli.py`, which supports two CLIs:
  - **`claude-code`**: `claude -p` with the edit and read tools only, and no shell.
  - **`codex`**: `codex exec` in workspace-write sandbox mode with the worktree as its directory.

  Each CLI runs as an `asyncio` subprocess, with the worktree as its working directory and a timeout. The private agent configuration chooses the runner and model (`writer.runner`). The exact CLI flags are checked against the installed versions in Phase E, and they are kept in one constant per runner.
- **Rationale**: Editing code across many files is what these CLIs do well. They also use the user's existing subscriptions, so batonworks does not need to reimplement a code editor loop.
- **Verified** (2026-12-05, checked in `runners/coding_cli.py`; each runner's flags are one constant, `RUNNERS`):
  - **`claude-code`** (Claude Code 2.1.153, from `claude --version` and `claude --help`; `verified=True`):
    - `-p`/`--print`: non-interactive run. The prompt is sent on stdin, because the help lists `[prompt]` as optional and describes `-p` as useful for pipes. A real run was not done here, since it edits files and uses the subscription.
    - `--tools Read,Edit,Write,Glob,Grep`: limits the built-in tools to read and edit tools, so there is no `Bash`. The list is one comma-separated value, so it cannot swallow the prompt.
    - `--permission-mode acceptEdits`: one of the listed choices. Edits are accepted without asking and stay inside the working directory.
    - `--no-session-persistence`: no session file is saved (works only with `--print`).
    - `--strict-mcp-config` with no `--mcp-config`: no MCP server is loaded, so the Writer cannot reach this gateway or any other tool.
    - `--setting-sources user` (added after the Phase E security review; checked 2026-12-05 in `claude --help` of 2.1.153, which lists `--setting-sources <sources>` as "Comma-separated list of setting sources to load (user, project, local)"): only the user's own settings are loaded, so the repository's or the Writer's own `.claude/settings.json` and `.claude/settings.local.json` (hooks, permissions) are never read. The value is one comma-separated token, so it cannot swallow the prompt. The flag is checked against the help text only; no real run was done.
    - `--model <model>`: added only when a model is configured.
    - Never used: `--dangerously-skip-permissions`, `--allow-dangerously-skip-permissions`, `--permission-mode bypassPermissions`.
  - **`codex`** (`verified=False`): `codex` is not installed on the machine where this was written, so none of its flags could be checked against `--help`. The constant uses the documented non-interactive form: `codex exec --sandbox workspace-write`, `--model <model>` when a model is configured, the prompt read from stdin when no prompt argument is given, and the worktree as the process working directory. Check it against `codex exec --help` before relying on it. When the executable is missing, the runner reports itself unavailable and nothing is started.
- **Alternatives rejected**:
  - **Our own file-edit tool loop on the `llm` providers.** It gives full control but weaker editing quality and much more code.
  - **Running the Writer through the user's interactive AI client.** That gives no isolation and no budget.

## R4 — Test agent and Code reviewer use the provider loop and never touch the repository

- **Decision**: The Test agent and the Code reviewer run on the `llm` provider loop, the existing harness moved from `agents/`.
  - **Test agent**: its tools are `kb__search` and `kb__read` only. Its input is the acceptance criteria and the public signatures that the Planner extracts from Source evidence: names and parameters, no bodies. It returns test files as structured output (`path`, `content`). `runners/worktree.py` writes those files and locks them.
  - **Code reviewer**: it has no tools. Its input is the diff, the approved plan and the test results. It returns findings as structured output, and each finding must cite a diff hunk. Findings that cite nothing are dropped before reporting. This step replaces the old separate filter agent.
- **Rationale**: Isolation (FR-013, FR-014) is enforced by what the process can reach, not by prompt wording. An agent running inside the worktree could read implementation code.
- **Alternatives rejected**: Running these agents as coding CLIs with "do not read src/" instructions. That cannot be enforced.

## R5 — Worktree guard after every Writer round

- **Decision**: After each Writer round, `runners/worktree.py` performs these checks:
  1. It compares `git status --porcelain` in the worktree with the locked test paths and the worktree root.
  2. It reverts any change to a locked test (`git checkout -- <path>`), marks the round failed, and records the event.
  3. It verifies that the user's main working tree did not change, by checking that its `HEAD` and `git status` are the same before and after.

  Tests and lint run in `runners/checks.py` with the project's configured commands, never through the Writer.
- **Rationale**: The guard is a second, independent check on top of the CLI's own sandbox, which may change between CLI versions.
- **Alternative rejected**: Trusting the CLI permission flags alone.

## R6 — Push plus a prefilled pull request link

- **Decision**: After gate 2, `runners/remote.py` pushes the branch with the user's git credentials and parses Bitbucket's "Create pull request" URL from the push output. If the URL is missing, it builds the URL from the remote and branch. The spec was amended (Clarifications, planning session).
- **Rationale**: No new credentials and no child code changes are needed (Non-Goals), and the user keeps the pull request decision.
- **Alternatives rejected**:
  - A Bitbucket API token in batonworks private config. This adds a new secret.
  - A write tool in `mcp-pr-companion`. The child code change is out of scope.
  - Reading the git credential manager. This reads secrets.

## R7 — Knowledge search in pure Python

- **Decision**: The hub serves `kb__search` and `kb__read` from `hub/kb.py`:
  - **Search** walks `kb/` for `*.md` files, folds the text and the query with `textnorm` (lower case, no diacritics), and returns up to `limit` matches as `path`, `line` and `text`. Files over a size bound are skipped.
  - **Read** returns pages of a bounded number of lines.

  Both run in `asyncio.to_thread`. The bounds are settings.
- **Rationale**: The user's knowledge base is tens to hundreds of Markdown files, which needs no index and no dependency.
- **Alternatives rejected**:
  - Registering `kb/` as a repository in `mcp-read-source`. That couples the knowledge base to a child and mixes up the Source agent's responsibility.
  - Embeddings or a vector store. YAGNI at this size.

## R8 — Run store: new tables added to the existing encrypted store

- **Decision**: The existing `JobStore` file (`config/private/jobs.sqlite3`, DPAPI blobs) gains the tables `runs`, `run_steps`, `run_gates` and `run_evidence`. The `investigate` pipeline writes runs. The `jobs` table stays readable for history until it reaches its retention limit. The `hub__get_job` family maps a job ID to a run ID (see [data-model.md](data-model.md)).
- **Rationale**: One encryption path, one retention job, and no migration of existing rows. This satisfies NFR-005 of spec 010, which said "no schema migration of `jobs.sqlite3`": the change only adds tables.
- **Alternative rejected**: A second database file. It would need a second key and a second retention job.

## R9 — Client migration: structured edits with a backup

- **Decision**: `ops/migrate.py` (Python, called from Setup) handles one target type per detected client:

  | Target | Method |
  |---|---|
  | JSON configs: Claude Code `~/.claude.json`, Cursor, VS Code, Gemini/Antigravity `mcp_config.json` | Load JSON, rename the server key `mcp-hub` → `batonworks`, replace the old repository path and `MCP_HUB_*` names in that entry, write atomically |
  | Codex `~/.codex/config.toml` | Line-based edit of the `[mcp_servers.mcp-hub]` table header and of the path and variable lines inside that table only |
  | Skill folders | Rename `skills/mcp-hub/` → `skills/batonworks/` from the new template |
  | Rule files | Replace the import line in `~/.claude/CLAUDE.md`, the `# mcp-hub` section in `~/.codex/AGENTS.md`, and the Antigravity rule file name |

  Every file is copied to `<file>.mcp-hub.bak` before it is written. A file that fails to parse, or that has an unexpected shape, is reported as **manual** together with the exact change.
- **Rationale**: FR-061 and FR-062 require the edit to be safe to repeat, never to lose data, and to report each item. The backups make every edit reversible.
- **Alternatives rejected**:
  - Asking the user to paste the "refresh" prompt into each client. It works, but it is the manual path that the spec wants to avoid. It stays as the fallback for manual items.
  - A TOML library. That adds a dependency, and the `tomllib` standard module reads but does not write.

## R10 — Installer identity: keep the Inno Setup AppId

- **Decision**: Keep the `AppGuid` (the AppId) and change `AppName`, `AppExe`, `DefaultDirName`, `AppMutex`, the shortcuts, the registry key and `OutputBaseFilename` to their batonworks names. Installing the new version upgrades the old app in place, and the uninstall entry is replaced.
- **Rationale**: The user's machine is left with no orphaned "mcp-hub Status" install.
- **Alternative rejected**: A new AppId plus an uninstall step. That is more steps and a failure point.

## R11 — Status app update across the GitHub rename

- **Decision**: The new app sets `UPDATE_REPOSITORY = "<owner>/batonworks"`, and the release assets become `batonworks-status-setup-*`. GitHub redirects API and download URLs from a renamed repository. The app's HTTP client must follow redirects: this is verified in Phase B and turned on if needed. Setup always installs the latest release, so an old app that cannot follow the redirect is replaced by Setup anyway.
- **Rationale**: This keeps FR-063 true even if the old app's client does not follow redirects.

## R12 — Import-layer rule in the existing boundary test

- **Decision**: Rewrite `tests/test_module_boundaries.py` to use the parts table from FR-003 (part → allowed parts). The test already parses imports with `ast`, already reports `importer -> target`, and already runs in `package_qc.py`. While Phase A moves code it tolerates a short list of known violations (keyed by the last name of each module, so a `git mv` does not invalidate it); T021 removes the list and the test requires none.
- **Rationale**: Reuses existing code, adds no new tool, and gives a tolerated stage during the moves (FR-003).
- **Alternatives rejected**:
  - A new `LAYERS` check in `scripts/check_code_standards.py`. That would duplicate the boundary test.
  - `import-linter`. It is a new dependency and configuration format for one rule.

## R13 — Flow tools attach to the hub through a ToolProvider protocol

- **Decision**: `create_mcp_server(runtime, job_runner)` already accepts a duck-typed provider with `tool_definitions()` and `call_tool()`. That becomes a named `ToolProvider` protocol in `core/extensions.py` (the module of contracts between parts, moved from `hub/` so that `flow`, `agents` and `ops` can import it), with a list of providers. The `flow` part implements it with `flow__*` tools plus the compatible `hub__*` job tools. `app` passes it at start.
- **Rationale**: The hub stays unaware of `flow` (FR-002, FR-003), and the change is minimal.

## R14 — The Planner's workflow is validated data, not free text

- **Decision**: The Planner (provider loop with `kb__*` tools) returns a workflow as JSON with these fields:
  - `pipeline`
  - `project`, `env`
  - `optional_agents`, each with a reason
  - `inputs`
  - `questions`

  `flow/planner_contract.py` validates the JSON against the chosen pipeline file. An invalid workflow is retried once with the validation error. If it fails again, the run ends with an explanation and the "what next" question. An explicit Jira key or PR URL in the request is pre-parsed and passed to the Planner as a hint.
- **Rationale**: Free text is routed by the model, while gates, agents and budgets stay deterministic and testable (FR-031, FR-032, FR-040).

## R15 — Environment variables renamed with no fallback

- **Decision**: `MCP_HUB_*` → `BATONWORKS_*`. No child reads them (checked 2026-12-04). AI client entries that set `MCP_HUB_CLIENT_NAME` are rewritten by the migration (R9).
- **Rationale**: This follows the spec's Non-Goals. A fallback would keep the old name alive in the code for no user benefit.

## R16 — Fix `check_leaks.py` on non-ASCII paths

- **Decision**: List files with `git ls-files -z` (plus `--others --exclude-standard`) and split on NUL, so that quoted non-ASCII names such as Vietnamese file names do not crash the scan. This is a Phase A task.
- **Rationale**: The bug exists today. It makes `package_qc.py` fail whenever an untracked file has a non-ASCII name.

## R17 — Phase order keeps every step releasable

- **Decision**: The phases are:
  - **A.** Restructure under the old name.
  - **B.** Rename and migration.
  - **C.** Knowledge base, skills, Planner and `analyze-ticket`.
  - **D.** `investigate` and `review-pr`.
  - **E.** `ticket-to-pr`.

  `package_qc.py` and `smoke.py` pass at the end of each phase. Phase A changes no behavior. Phase B changes only names and adds the migration.
- **Rationale**: Each phase can be reverted on its own, and the gateway the user relies on daily is never left broken across phases.
