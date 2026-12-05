# Tasks: batonworks — Restructure, Rename, and Agent Team

**Input**: Design documents in `specs/011-batonworks-restructure/`
**Prerequisites**: `spec.md`, `plan.md`, `research.md`, `data-model.md`, `contracts/` (`tools-and-api.md`, `files.md`, `migration.md`), `quickstart.md`

**Format**: `- [ ] T### [P] [US#] description — files — verify`.
- `[P]` means the task can run in parallel with other `[P]` tasks of the same phase, because they touch different files.
- **Test first.** A task named "Test:" must fail before the implementation task that follows it, and pass after.
- **Order inside each phase**: foundation → core logic → integration → docs and QA.

**Phase gate**, at the end of each phase:
1. `/ponytail` review of the phase's diff.
2. `uv run --no-sync python scripts/package_qc.py`.
3. `uv run --no-sync python scripts/smoke.py`.
4. The phase's acceptance criteria.
5. If the change is one the user will notice, ask the user about the version (AGENTS.md).

Nothing is committed or pushed until the user asks.

**Paths**: Phase A uses `src/mcp_hub/…`. From task T026 on, the package is `src/batonworks/…`.

---

## Phase 0: Setup (Spec Kit)

- [X] T001 Create `specs/011-batonworks-restructure/` (spec, plan, research, data-model, contracts, quickstart, tasks) and point `.specify/feature.json` at it
- [X] T002 User accepts the spec and the plan (2026-12-04, including the planning amendment on pull request links)
- [X] T003 User decided: `research_notes/` and `reports/` moved outside the repository (2026-12-04).

---

## Phase A: Restructure in place under the old name (US4, P1)

**Goal**: The nine parts exist, imports follow FR-003, and runtime files have moved out of `docs/`. There is **no behavior change**: `tools.json`, `routes.json`, `settings.json`, `audit_events.json` and `bench.json` in `tests/contract_baseline/` stay byte-identical. `entry_points.json` records module paths (`mcp_hub.server:main`), so it is regenerated on purpose with `python -m tests.surface_capture` when a moved module appears in it (T011, T016, T017). Its script names stay the same, and `git diff` must show no other baseline file changed.

### Foundation

- [X] T004 [US4] Test: `check_leaks.py` scans an untracked file whose name contains Vietnamese characters, without crashing — `tests/test_check_leaks.py` — fails today (OSError on the quoted path)
- [X] T005 [US4] Fix: list files with `git ls-files -z` and `git ls-files --others --exclude-standard -z`, split on NUL (R16) — `scripts/check_leaks.py` — T004 passes, and `package_qc.py` runs with `research_notes/` present
- [X] T006 [US4] Record the baseline: the number of tests found by `unittest discover tests`, and that `tests/test_surface_contract.py` passes on the current tree. Write the number into this task line. — recorded 2026-12-04: **1519 tests found, 3 skipped, all pass**; `test_surface_contract` passes
- [X] T007 [US4] Test and rule: rewrite `tests/test_module_boundaries.py` to the FR-003 parts table (R12). A temporary `LEGACY_PART` map let the same rules work while modules moved; it was removed at T017 when the flat layout was gone. A unit case shows `violations_for("hub.server", "flow.engine")` naming both modules and `hub -> flow`. Today's 14 violations are in `KNOWN_VIOLATIONS`, keyed by the last name of each module so a `git mv` does not invalidate them. — `tests/test_module_boundaries.py` — 10 tests pass

### Moves (each task: `git mv`, update imports in `src/`, `tests/`, `scripts/` and `packaging/`, fix `Path(__file__).parents[n]` anchors; verify with `package_qc.py` and unchanged baselines)

- [X] T008 [US4] Create the part packages with one-line docstrings — `src/mcp_hub/{core,llm,hub,flow,runners,ops,app}/__init__.py` (`agents/` already exists) — verify: QC passes
- [X] T009 [US4] Move the shared leaves and config to `core/`:
  - `jsonio`, `textnorm`, `clients`, `tool_meta`, `progress`, `process_tree`;
  - `config`, `settings`, `child_requirements`, `client_profiles`, `projects`, `private_templates`;
  - `audit`, `audit_events`, `security/`.

  Fix `HUB_ROOT = parents[2]` → `parents[3]`. — `src/mcp_hub/core/` — verify: QC passes, baselines unchanged
- [X] T010 [US4] Move `agents/providers.py`, `agents/config.py` and `agents/harness.py` to `llm/` — `src/mcp_hub/llm/` — verify: QC passes
- [X] T011 [US4] Move the gateway runtime to `hub/`:
  - `server`, `http`, `bridge`, `bridge_proxy`, `service_config`;
  - `instructions`, `resources`, `schema_rewrite`, `events`, `call_observers`;
  - `extensions`, `hub_settings`, `batch`, `tool_pins`.

  Update the `[project.scripts]` targets, keeping the script names. Regenerate `entry_points.json` on purpose. — `src/mcp_hub/hub/`, `pyproject.toml`, `tests/test_module_boundaries.py` — verify: the regenerated `entry_points.json` has the same script names, no other baseline file differs, QC passes
- [X] T012 [US4] Move `children`, `child_lifecycle`, `child_logs` and `config_sources` to `hub/children/` — `src/mcp_hub/hub/children/` — verify: QC passes
- [X] T013 [P] [US4] Move `planning/` → `hub/planning/` and `results/` → `hub/results/` — verify: QC passes
- [X] T014 [P] [US4] Move `dashboard/` → `hub/admin/`, and `activity_ui/` and `bitnet/` → `hub/ext/`. Update the lazy imports in `service.py` (`install_extensions`). — verify: `routes.json` unchanged, QC passes
- [X] T015 [US4] Move `jobs/*` and `agents/coordinator.py` to `flow/`, keeping their file names. Phase D renames them. — `src/mcp_hub/flow/` — verify: job tests pass
- [X] T016 [P] [US4] Move `preflight` and `update_runner` to `ops/`. Two modules go elsewhere because `hub/admin` imports them and the hub may import only `core`: `control` → `hub/admin/control.py` (only the admin API uses it) and `update_state` → `core/update_state.py` (shared by the admin API and the update runner). Update `python -m mcp_hub.preflight` → `mcp_hub.ops.preflight` and the update runner module path, fix the `__file__` anchor in `test_update_runner.py`, drop the fixed entries from `KNOWN_VIOLATIONS`, and regenerate `entry_points.json` on purpose. — `src/mcp_hub/ops/`, `src/mcp_hub/hub/admin/control.py`, `src/mcp_hub/core/update_state.py`, `scripts/hubctl.ps1`, `scripts/start.ps1`, `scripts/start.sh` — verify: `tests/test_bootstrap_scripts.py` and `tests/test_update_runner.py` pass
- [X] T017 [US4] Move `service` and `bootstrap` to `app/`. `__main__.py` stays at the package root, so `python -m mcp_hub` keeps working; the boundary test counts it as part `app` through a permanent `ROOT_PART` entry. Update the `mcp-hub-service` target and `scripts/service_launcher.pyw`, remove the `LEGACY_PART` mechanism from the boundary test (nothing is left in the flat layout), and regenerate `entry_points.json` on purpose. — `src/mcp_hub/app/` — verify: `tests/test_service*.py` pass, the script names in `entry_points.json` are unchanged
- [X] T018 [US4] Test and implement the `ToolProvider` protocol (R13):
  - `create_mcp_server(runtime, providers=[...])` replaces the `job_runner` parameter;
  - the tool list order stays the same;
  - `app/service.py` passes the job runner as a provider.

  — `src/mcp_hub/hub/extensions.py`, `hub/server.py`, `app/service.py`, `tests/test_server*.py` — verify: `tools.json` unchanged
- [X] T019 [US4] Move the runtime files out of `docs/`:
  - `docs/agents/*.md` → `skills/` (keep the file names until T055);
  - `docs/playbooks/` → `playbooks/`;
  - `docs/mcps/` → `contracts/`.

  Update the loaders (`agents/specialists._role_prompt`, `hub/planning/playbooks.py`, `hub/instructions.py`, the `DOCS_ROOT` users), `scripts/check_docs.py`, and every doc link. — verify: `git ls-files docs/agents docs/playbooks docs/mcps` is empty; `check_docs.py`, `test_playbooks` and `test_instructions` pass
- [X] T020 [US4] Mirror `tests/` into parts:
  - create `tests/{core,llm,hub,agents,flow,ops,app,desktop,repo}/__init__.py`;
  - `git mv` each `test_*.py` next to the part it covers, with repo-wide checks going to `tests/repo/`;
  - add `tests/__init__.py` and run discovery as `unittest discover -s tests -t .`, so module names are `tests.<part>.test_x` and a part named `core` or `app` cannot shadow another package (`scripts/package_qc.py`, its test, and the two docs that quote the command);
  - make the hygiene test recurse into subfolders and fix every `Path(__file__)` anchor. The coverage scan in `scripts/check_code_standards.py` already recurses.

  — verify: the discovered test count is unchanged by the move (1532 before and after, which is the T006 count of 1519 plus the 13 tests added in T004–T018), and QC passes
- [X] T021 [US4] Clear the remaining 14 boundary violations, each behavior-neutral (the `KNOWN_VIOLATIONS` list is gone: the test now simply requires none). As done:
  - `server -> bootstrap`: `serve` and `main` moved to `app/stdio.py` (with a unit test); `__main__.py` and the `mcp-hub` script point to it;
  - `routes -> activity_store`: `MAX_ACTIVITY_OFFSET` moved to `core/settings.py`;
  - `extensions` (from `specialists`, `runner`, `investigation`, `preflight`): the whole module moved to `core/extensions.py`, because it holds the contracts shared by several parts;
  - `shape`, `cache`, `merge`: `SUMMARY_REDACTION_MARGIN` moved to `core/audit.py` beside `redact`, `cache_key` to `core/tool_meta.py`, `parse_window` to `core/textnorm.py`;
  - `control` and `update_state`: already fixed by T016; `preflight -> children`: `child_environment` moved to `core/config.py`.

  — verify: `tests/repo/test_module_boundaries.py` passes with no violation and no list, and the baselines other than `entry_points.json` are unchanged

### Docs and gate

- [X] T022 [US4] Docs:
  - rewrite the AGENTS.md "Keep the architecture" bullet and fix the paths in its tables;
  - `docs/architecture.md`: parts table and diagram;
  - `docs/reference.md`: module paths;
  - `README.md`: layout section.

  — verify: `check_docs.py` passes
- [x] T023 **Gate A** (2026-12-05: everything passes except two upstream checks in `smoke.py`; the user confirmed on 2026-12-05 that they are caused by the network):
  - `/ponytail` review done: four findings applied (stale names in `HUB_RUNTIME`, `ROOT_PART`, `patch.multiple` in the stdio test, inlined doc folders); `provider_tools` kept because T018 and plan R13 want a list of providers;
  - `package_qc.py` passes: 1532 tests plus the new ones, coverage 92% (gate 85%), leaks, standards, docs, compile;
  - `smoke.py`: `mcp-hub`, `mcp-jira-sync`, `mcp-pr-companion` and `mcp-read-source` PASS, and the Hub connects 5 of 5 children; `mcp-server-logs` FAIL (organizations `dev` and `prod` fail, `stg` unset) and `mcp-sqlserver` FAIL (`sql__check_connection`). These are upstream connection checks, and no child code or configuration was touched, but they were not compared with `master`;
  - `git diff master -- tests/contract_baseline/` shows only `entry_points.json` (six module-path lines; script names unchanged).

  No user-visible change in behavior, so no version question. After pulling Phase A the user runs `hubctl restart` (or **Update** in the status app) once: the `mcp-hub*.exe` stubs in `.venv/Scripts` still name the old module paths until `uv sync` rewrites them.
---

## Phase B: Rename and machine migration (US4, US5, US7)

**Goal**: Everything is named `batonworks`. Setup migrates an existing installation. The child repository docs follow the rename.

**Status (2026-12-05)**: T024 to T039 are done and checked together; T040 to T043 (the child repositories) are done, committed and pushed in each child repository, and T044 to T047 wait for Gate B and the user.

- T024 to T032 ran as one sweep (a byte-level rename of `mcp_hub`, `mcp-hub`, `MCP_HUB_*` and `hubctl`, outside `specs/` and `docs/history/`), then the path moves with `git mv`. The audit log is now `logs/batonworks.jsonl` and the service error log `logs/batonworks-service.err`. The `bitnet.release_repository` default follows the repository name, so `tests/contract_baseline/settings.json` was regenerated with `entry_points.json`; the other three baselines are unchanged.
- T030: the update client already followed redirects (`urllib.request.build_opener`); the new test serves a real 301 from the old API address on loopback.
- T037: the command is `batonctl migrate` (it also stops the old Hub through its own shutdown request and the old status app, prepares a missing or stale environment, runs `ops/migrate.py`, moves the sign-in task, and prints the GitHub rename step). Setup's install step starts the service and the app (contract step 7).
- T038: the Setup step is step 1 of 7, and the other steps moved down one.
- AC-10 is enforced by `tests/repo/test_old_name_gone.py`: the old name may remain only in the files that implement or explain the move (and in `specs/`, `docs/history/`).
- Added beyond the plan, for the same reason as the rest: Claude Code permission and enabled-server lists (`mcp__mcp-hub__*`), and removal of the old program, shortcuts and registry entries by the installer.

### Rename inside the repository

- [x] T024 [US4] `git mv src/mcp_hub src/batonworks`. Rewrite every `mcp_hub` import and module path in `src/`, `tests/`, `scripts/`, `packaging/desktop/entry.py` and the PyInstaller spec's hidden imports. — verify: QC passes
- [x] T025 [US4] Update `pyproject.toml`:
  - `name = "batonworks"`, and the description;
  - scripts `batonworks`, `batonworks-service`, `batonworks-bridge` (contracts/migration.md).

  Regenerate `uv.lock`, and regenerate `tests/contract_baseline/entry_points.json` on purpose, noting why in the commit message. — verify: `test_surface_contract` passes with the new baseline
- [x] T026 [US4] Rename `MCP_HUB_*` → `BATONWORKS_*` in `src/`, `scripts/`, `tests/`, `docs/` and `.github/workflows/qc.yml` (`BATONWORKS_E2E`). — verify: `git grep MCP_HUB_` is empty
- [x] T027 [US4] Rename the scripts, tasks and folders:
  - `git mv scripts/hubctl.ps1 scripts/batonctl.ps1`;
  - task names `batonworks` and `batonworks-status`;
  - `%LOCALAPPDATA%\batonworks\connection.json` in `hub/service_config.py` and `desktop/connection.py`;
  - `%APPDATA%`/`%LOCALAPPDATA%` `batonworks-status` in `desktop/prefs.py` and `ops/update_state.py`;
  - the references in `Setup.cmd`, `scripts/setup.ps1`, `scripts/setup-common.ps1`, `scripts/start.ps1` and `scripts/start.sh`.

  — verify: `tests/test_bootstrap_scripts.py`, `test_setup_script.py` and the desktop connection tests pass
- [x] T028 [US4] Rename the MCP server and the client templates:
  - the server's `Implementation` name and the instructions text → `batonworks`;
  - `docs/clients/templates/mcp-hub/` → `docs/clients/templates/batonworks/` (`/batonworks`);
  - `docs/clients/*.md`, `docs/connecting-a-client.md`, `agent-rules/`;
  - `docs/client-rules.md`, with a new version line.

  — verify: `check_docs.py` passes, and `tools.json` keeps the `hub__` names
- [x] T029 [US4] Change the desktop identity:
  - app name strings and `locales/en.json` and `vi.json` values;
  - in `packaging/desktop/installer.iss`, **keep `AppGuid`** and change `AppName`, `AppExe`, `DefaultDirName`, `AppMutex`, the shortcuts, `AppUserModelID`, the registry key and `OutputBaseFilename` (R10);
  - `git mv packaging/desktop/mcp-hub-status.spec batonworks-status.spec`;
  - `scripts/build_desktop.py`.

  — verify: `tests/desktop/test_desktop*.py` and the build-script tests pass
- [x] T030 [US4] Test and implement the desktop update client:
  - `UPDATE_REPOSITORY` = `<owner>/batonworks` (read from where it is defined today);
  - the HTTP client follows redirects, and a test with a mocked 301 from the old repository URL proves it (R11).

  — `src/batonworks/desktop/update.py`, `tests/desktop/test_desktop_update.py`
- [x] T031 [P] [US4] Release workflow:
  - asset globs `batonworks-status-setup-*`;
  - release title `batonworks Status <tag>`;
  - `docs/versioning.md` and `docs/packaging-and-qc.md`.

  — `.github/workflows/desktop-release.yml` — verify: `tests/repo/test_package_qc.py` and `check_docs.py` pass
- [x] T032 [US4] Docs sweep:
  - `README.md`, `AGENTS.md`, `docs/*.md`;
  - a "Former name: mcp-hub" note in `README.md`;
  - an entry in `docs/history/`.

  — verify: `git grep -i -E "mcp[-_]hub"` matches only `docs/history/`, the former-name note, and (after T036) `ops/migrate.py` (AC-10)

### Machine migration (Setup)

- [x] T033 [P] [US5] Fake profile builder: it creates every old-name artifact listed in contracts/migration.md and research R9 under a temporary folder:
  - Claude Code JSON (HTTP and stdio-bridge entries, `MCP_HUB_CLIENT_NAME`), the `CLAUDE.md` import line and the skill;
  - Codex `config.toml`, `AGENTS.md` section and skill;
  - Cursor, VS Code, and Gemini/Antigravity configs and rule file;
  - the data folders.

  — `tests/helpers/profile.py`
- [x] T034 [US5] Test: migration on the fake profile:
  - the first run reports each item `changed` and writes a `.mcp-hub.bak` backup;
  - the second run reports everything `already-done`;
  - corrupt JSON or an unknown TOML shape gives `manual` with the exact change;
  - copied data folders are verified and the old ones renamed `.migrated`, never deleted;
  - no report line contains a value, a token or a full path.

  — `tests/ops/test_migrate.py` — fails before T035 and T036
- [x] T035 [US5] Implement the core of `ops/migrate.py`: `MigrationItem`, detection of an old installation, data-folder copy, verify and rename, and the report format — `src/batonworks/ops/migrate.py` — the T034 data-folder and report cases pass
- [x] T036 [US5] Implement the client edits in `ops/migrate.py`:
  - JSON entry rename and path and variable replacement, with atomic writes;
  - the Codex `[mcp_servers.mcp-hub]` table edit;
  - skill folder replacement from the new template;
  - rule files (`CLAUDE.md` import line, Codex `AGENTS.md` section, Antigravity rule file).

  Each edit writes its backup first. — verify: all of T034 passes
- [x] T037 [US5] Test and implement the PowerShell side in `scripts/batonctl.ps1` (`Move-FromMcpHub`):
  1. stop the old task and app;
  2. call `python -m batonworks.ops.migrate`;
  3. register the new tasks and remove the old ones;
  4. print the GitHub rename step and the `git remote set-url` command when `origin` still ends in `/mcp-hub`;
  5. start the service.

  — `scripts/batonctl.ps1`, `tests/repo/test_bootstrap_scripts.py` (dot-source with mocked cmdlets)
- [x] T038 [US5] Add the Setup step "Move from mcp-hub" before the install step, with a summary row and `Why`/`Next` on failure — `scripts/setup.ps1`, `tests/repo/test_setup_script.py`
- [x] T039 [US5] Docs: a "Moving from mcp-hub" section in `docs/manual-setup.md` and `docs/connecting-a-client.md`, including the manual GitHub rename and About description (FR-063) — verify: `check_docs.py` passes

### Child repositories (separate commits in each repository, only when the user asks)

- [x] T040 [P] [US7] `../mcp-jira-sync`: update the docs that mention mcp-hub (8 files) — verify: `git -C ../mcp-jira-sync grep -i mcp-hub` matches only the former-name note
- [x] T041 [P] [US7] `../mcp-pr-companion`: update its docs (22 files) — verify as in T040
- [x] T042 [P] [US7] `../mcp-server-logs`: update its docs (7 files) — verify as in T040
- [x] T043 [P] [US7] `../mcp-sqlserver`: update its docs (17 files) — verify as in T040

  Done 2026-12-05 for T040 to T043 with one script (`mcp-hub` to `batonworks`, `hubctl` to `batonctl`, `docs/mcps/` to `contracts/`), a one-line "Former name" note in each README, and a check of every changed line. The change is committed and pushed in each child repository (2026-12-05). Their own tests pass: `mcp-jira-sync` 50, `mcp-pr-companion` 26 files, `mcp-server-logs` (build and coverage gates), `mcp-sqlserver` 338 (4 skipped: they need a database).
  - The `mcp-sqlserver` docs tests find the hub by its sibling folder name, so they skip until the hub folder is named `batonworks`; they were run once through a temporary link and passed.
  - The tool descriptions of `mcp-server-logs` (`list_log_providers`, `config_status`) and `mcp-sqlserver` (`config_status`) changed, so the Hub flags those three definitions until the user runs `batonctl pins` (T047).

### Gate and rollout

- [x] T044 **Gate B** (closed 2026-12-05: the user confirmed that the two upstream smoke failures are caused by the network; the version was chosen by the user):
  - `/ponytail`, `package_qc.py`, `smoke.py`;
  - AC-9, AC-10, AC-11;
  - **ask the user for the version number**, then raise it in `pyproject.toml` and `uv.lock`.

  Status (2026-12-05): the version is `0.12.0` (`pyproject.toml`, `uv.lock`) and the timing test below is stabilised (it ran in debug mode and was compared with a fixed 1.5 s; it now runs as the Hub does and is compared with the run time, and a control that runs the search on the loop still fails it). `package_qc.py` is now green (1568 tests, coverage 93%). At that time `smoke.py` still failed two upstream checks, below. Done: `/ponytail` (applied), AC-9 (19 tests), AC-10 (`test_old_name_gone`), coverage 93% (gate 85%), ruff, leaks, code standards, docs, compile. `smoke.py`: the Hub and 3 children pass; `mcp-server-logs` and `mcp-sqlserver` fail their upstream connection check, as in Phase A. Before the fix, `FullResultLoopTest.test_the_loop_stays_responsive_while_a_slow_regex_runs` failed (2.1 to 3.3 s against 1.5 s), the same way on a clean HEAD worktree on this machine. The user then confirmed the two upstream checks.
- [x] T045 User: merge to `master`. The release workflow publishes `batonworks-status-setup-<version>.exe`. — verify: the release exists (checked 2026-12-05: release `v0.15.2` exists)
- [x] T046 User: rename the GitHub repository and update its About description, then run `git remote set-url origin https://github.com/<owner>/batonworks.git`. If `gh` is installed and the user asks, the agent may run `gh repo rename batonworks` instead. — verify: `git remote -v`

  Done (2026-12-05): the repository is renamed, `origin` points at `batonworks`, and the About description on GitHub equals the `description` in `pyproject.toml` (checked through the public API and the repository page). The description is edited with the gear next to About on the repository page, not in Settings > General. The agent has no GitHub credentials and no `gh`, so the rename and the description were the user's steps.
- [x] T047 User (done 2026-12-05):
  1. stop the old Hub and the old Status app with the old `hubctl.ps1 stop` (before the pull, which removes that script);
  2. `git pull`;
  3. rename the GitHub repository and run `git remote set-url` (T046), then rename the folder `mcp-hub` → `batonworks`;
  4. run `Setup.cmd` (step 1 moves the old installation; it holds the path rewrite of the client files as `manual` until the folder is named `batonworks`);
  5. apply any `manual` items;
  6. accept the reworded tool definitions of the child MCPs with `batonctl pins`;
  7. restart the AI clients.

  — verify: quickstart §B checks (`batonctl.ps1 status`, `/mcp` lists `batonworks`)

  Result (2026-12-05): `batonctl status` reports the task running and the Hub healthy; `hub__status` shows 5 of 5 children connected and no pin waiting; the tools of `batonworks` are listed in Claude Code. The three pins named above and the two of `mcp-jira-sync` (its own earlier attachment change, not the rename) were accepted. Two points found on this machine: the private child config `config/private/mcps/mcp-jira-sync.json` kept `command = "../mcp-hub/.venv/Scripts/python.exe"`, so that child could not start until the key was set to the `batonworks` folder with `scripts/private_config.py set` (the migration now covers it: T104); and the Claude Code and Codex per-project entries for the old folder path stay in `~/.claude.json` and `~/.codex/config.toml` (harmless, not server settings).

---

## Phase C: Knowledge, skills, Planner and `analyze-ticket` (US2, US1, P1)

**Goal**: `/batonworks read ticket AB-123 and analyze it for me` works end to end with read-only agents, the shared `kb/`, and the "what next" question.

**Status (2026-12-05)**: T048 to T076 are built and checked together; T077 (Gate C) is closed.

- The kb tools, the ten skill files, the roster and `check_agents.py`, the agent configuration, in-process hub sessions, pipelines, the run tables, the engine and budget, the shared model loop (`llm/loop.py`), the readers, the Planner, the Analyst, the `flow__*` tools, the `baton` CLI, the client skill and the docs are done. The end-to-end test (`tests/flow/test_analyze_ticket_e2e.py`) runs AC-1 on the real hub policy, sessions, skill files and engine, with fake children and models.
- Differences from the plan: sessions mark an agent with a context variable that the hub honors only for a session its own registry issued (research R2 asked for a registry of session objects; the effect is the same and an outside client cannot claim it); a registered session may also plan with `servers: []` (the Planner and the Analyst use only `kb__*`); pipelines gained the optional keys `description`, `requires` and an optional agent's `requires`, so the engine asks for missing input instead of guessing; `flow__detail` pages with `offset` and `limit`; `FlowTools` lives in `flow/flow_tools.py` (the old `flow/tools.py` still holds the job tools); the run store is `flow/run_store.py`, a mixin of `JobStore`; `jira` is also an old role name (`ticket`). `baton status` needs a run ID until the admin API lists runs (Phase E).
- Baselines regenerated on purpose: `settings.json` (the `kb` and `flow` sections), `tools.json` (`kb__*`, and the `flow__*` provider tools, which the capture now includes), `audit_events.json` (three events), `entry_points.json` (`baton`).

### Foundation: settings, knowledge, skills, agent config

- [x] T048 [US2] Test and implement the settings sections:
  - `settings.kb`: `max_file_bytes`, `search_limit`, `read_lines`;
  - `settings.flow`: `max_seconds`, `max_calls`, `max_rounds_per_agent`, `review_rounds` = 2, `gate_wait_minutes`;
  - the old `jobs.*` keys are accepted as aliases for one release.

  — `src/batonworks/core/settings.py`, `docs/settings.md`, `tests/core/test_settings*.py`
- [x] T049 [US2] Test: knowledge tools:
  - search folds diacritics and supports the area filter, the limit and truncation;
  - files over the size bound are skipped;
  - `..` paths and non-Markdown files are refused;
  - `kb__read` pages.

  — `tests/hub/test_kb.py` — fails before T050
- [x] T050 [US2] Implement `hub/kb.py` (`kb__search`, `kb__read`, `readOnlyHint`, `asyncio.to_thread`). Register them as hub tools, and let policy allow `kb__*` in every plan (`hub/planning/policy.py`). Regenerate `tools.json` on purpose. — verify: T049 passes
- [x] T051 [P] [US2] Create the starter knowledge base:
  - `kb/standards/ticket-analysis.md` (a `language:` line plus ordered `##` sections), `kb/standards/coding.md`, `kb/standards/testing.md`;
  - `kb/decisions/README.md`;
  - `.gitignore` entries for `kb/private/` and `.batonworks/`.

  — verify: `check_leaks.py` and `check_docs.py` pass
- [x] T052 [US2] Test: skill files:
  - the front-matter parser;
  - the QC rules from contracts/files.md (ten files, unique responsibilities, unique reader families, the writes table, the Test-agent input exclusions, the tool-output sentence), checked against good and bad fixtures.

  — `tests/agents/test_skill_file.py`, `tests/repo/test_check_agents.py` — fails before T053
- [x] T053 [US2] Implement `agents/skill_file.py`, `agents/roster.py` (`AgentSpec`) and `scripts/check_agents.py`, and call the check from `scripts/package_qc.py` — verify: T052 passes
- [x] T054 [US2] Test and implement the agent configuration:
  - `config/agents.example.json` lists the ten agents;
  - `llm/config.py` keeps the aliases (`coordinator` → `analyst`, `logs` → `runtime`, `sql` → `data`), adds `writer.runner`, and refuses a Writer model equal to the Code reviewer model;
  - `scripts/private_config.py agent-status` reports the ten agents and the conflict without printing values.

  — `tests/llm/test_agent_config.py`
- [x] T055 [US2] Write the ten skill files with front matter:
  - rename `logs.md` → `runtime.md`, `sql.md` → `data.md`, `coordinator.md` → `analyst.md`;
  - add `planner.md`, `test.md`, `writer.md` and `code-reviewer.md`.

  — `skills/*.md` — verify: `check_agents.py` passes

### Core logic: hub sessions, engine, agents

- [x] T056 [US1] Test: in-process hub sessions:
  - `plan` and `call` reach a fake child through policy;
  - audit events carry `run_id` and `agent`;
  - a tool outside the plan is refused;
  - an HTTP session that sends the same plan does **not** get the internal confirmation (R2).

  — `tests/app/test_hub_session.py`, `tests/hub/test_internal_sessions.py` — fails before T057 and T058
- [x] T057 [US1] Implement `core/hub_client.py` (the protocol) and `app/hub_session.py` (mcp memory streams, open and close, registration) — verify: the session-level cases of T056 pass
- [x] T058 [US1] Implement `HubRuntime.internal_sessions`, the internal confirmation in `hub/planning/hub_plan.py`, and the audit fields. Document the events in `docs/security-and-logging.md`. — verify: all of T056 passes, `audit_events.json` is regenerated on purpose
- [x] T059 [US1] Test: pipeline file validation, using the contracts/files.md example and invalid variants — `tests/flow/test_pipelines.py` — fails before T060
- [x] T060 [US1] Implement `flow/pipelines.py`, `pipelines/analyze-ticket.json`, and pipeline validation in `scripts/check_agents.py` — verify: T059 passes
- [x] T061 [US1] Test: run store. The tables `runs`, `run_steps`, `run_evidence` and `run_gates` are created on an existing job database, blob columns are encrypted, retention applies, and the existing job tests still pass. — `tests/flow/test_run_store.py` — fails before T062
- [x] T062 [US1] Implement the additive tables and their accessors in `flow/store.py`, off the event loop — verify: T061 passes
- [x] T063 [US1] Test: engine state machine with fake agents (data-model.md):
  - dependency order and parallel groups;
  - a budget hit leads to `awaiting_choice` with `partial`;
  - a failure is retried once and then leads to `awaiting_choice` with `failed`;
  - every terminal path passes through `awaiting_choice`;
  - cancel works.

  — `tests/flow/test_engine.py` — fails before T064
- [x] T064 [US1] Implement `flow/engine.py` and `flow/budget.py` — verify: T063 passes
- [x] T065 [US1] Test and move the generic provider loop from `agents/specialists.py` to `llm/loop.py`, and adapt the existing specialist tests — `tests/llm/test_loop.py`
- [x] T066 [US1] Test and implement `agents/readers.py`: the reader agents on the HubClient, with the skill prompt and one tool family each, and no access to other readers' output (FR-015) — `tests/agents/test_readers.py`
- [x] T067 [US1] Test: the Planner:
  - it returns a valid workflow, and an optional agent needs a reason;
  - an invalid workflow twice leads to an explanation and the "what next" question;
  - a Jira key or PR URL is pre-parsed as a hint;
  - a missing project, environment or time window leads to `awaiting_input` and is never guessed.

  — `tests/flow/test_planner_contract.py`, `tests/agents/test_planner.py` — fails before T068
- [x] T068 [US1] Implement `flow/planner_contract.py` and `agents/planner.py` (R14) — verify: T067 passes
- [x] T069 [US1] Test: the Analyst:
  - its sections follow the kb standard in order, and it honors the `language:` line;
  - when the standard is missing, it uses the built-in default and says so;
  - an uncited finding is labeled a hypothesis.

  — `tests/agents/test_analyst.py` — fails before T070
- [x] T070 [US1] Implement `agents/analyst.py` and `flow/defaults/ticket-analysis.md` — verify: T069 passes

### Integration: tools, CLI, client skill

- [x] T071 [US1] Test: the `flow__start|status|detail|answer|cancel` contracts (contracts/tools-and-api.md):
  - schemas and states;
  - a choice that starts a pipeline returns a new `run_id`;
  - `flow__answer` cannot approve a gate.

  — `tests/flow/test_flow_tools.py` — fails before T072
- [x] T072 [US1] Implement `flow/tools.py` (`FlowTools` as a ToolProvider) and attach it in `app/service.py`. Regenerate `tools.json` on purpose. — verify: T071 passes
- [x] T073 [US1] Test and implement the `baton` CLI commands `run`, `status` and `answer` (HTTP to the running service through the connection file, mocked in the tests), and add the `baton` script to `pyproject.toml` — `src/batonworks/app/cli.py`, `tests/app/test_cli.py`
- [x] T074 [US1] Client skill:
  - template `docs/clients/templates/batonworks/SKILL.md` for `/batonworks <request>`, plus the direct `/batonworks <server-id> <task>` form;
  - install lines in `docs/clients/*.md`;
  - a flow section and a new version line in `docs/client-rules.md`.

  — verify: `check_docs.py` passes
- [x] T075 [US1] End-to-end test for AC-1: with fake children and fake providers, a fixture ticket goes through `flow__start`, the shown workflow, Ticket and Source with no gate, the report with evidence IDs, and ends at `awaiting_choice` with the four choices — `tests/flow/test_analyze_ticket_e2e.py`

### Docs and gate

- [x] T076 [US2] Docs:
  - new owning doc `docs/agents-and-pipelines.md` (agents, skills, kb, pipelines, budgets);
  - `docs/architecture.md`;
  - `docs/reference.md` (tools `kb__*` and `flow__*`);
  - `README.md` quick use.

  — verify: `check_docs.py` passes
- [x] T077 **Gate C**: `/ponytail`, `package_qc.py`, `smoke.py`, AC-1, AC-2, AC-3, then the version question

  Closed 2026-12-05: the user confirmed that the two upstream smoke failures (`logs` dev and prod, `sqlserver`) are caused by the network.
  - 2026-12-05: everything passes except the version question (still to ask the user) and two upstream checks in `smoke.py` that the user must confirm (logs dev and prod, and sqlserver; the same two as Gate A).
  - `/ponytail`: the reviewed modules are cut where nothing used the code (a duplicate constant, two dead `except CancelledError` branches, the unused `closing_agents`, `Team(default_standard)` and `AgentSpec.is_reader`). Left for the user: the gate methods of the run store have no caller before Phase E (about 60 lines and their tests), and the "join the text blocks of a result" helper exists in four places.
  - `package_qc.py` passes at version 0.13.0 (raised by the user's decision): 1871 tests, coverage 93%, leaks, standards, docs, agents, compile.
  - `smoke.py`: Hub, jira, pr and source pass. `mcp-pr-companion` failed once on a start-up race (smoke lists the children before a slow one connects) and passed on the next run.
  - AC-1: `tests/flow/test_analyze_ticket_e2e.py`. AC-2: `tests/repo/test_module_boundaries.py` (forbidden import), `tests/repo/test_check_agents.py` (missing, extra or duplicate skill, invalid pipeline file). AC-3: `tests/hub/test_kb.py` (both tools read-only) and `tests/app/test_hub_session.py` (the knowledge base is open to every plan, including an agent with no child family).

---

## Phase D: `investigate` and `review-pr` (US6, P2)

**Goal**: The job service runs on the engine, the fixed role rule is gone, and pull request review is read-only.

**Status (2026-12-05)**: T078 to T084 are built and checked together; T085 (Gate D) is closed.

- Decisions of the user, taken before this phase was built: (1) readers may use the cache-sync tools (`CACHE_SYNC_TOOLS` in `core/tool_meta.py`: the Jira ticket sync and the PR context, search, diff, file and comment readers); their plan declares them in `writes`, a forced re-download (`force`, `refresh`) is refused, and bulk syncs, probes, exports and anything that posts are never offered; (2) the pending-write approvals keep their store, admin API and Status card, but nothing makes a new one (agents only read).
- Differences from the plan: `flow/investigate.py` was not needed (the investigation is `pipelines/investigate.json` plus the `Team`), `flow/compat_jobs.py` holds `CompatJobs`, and the old job tests were not ported line by line: the ones for the retired internals (`roles_for`, the deterministic specialists and the offline BitNet summary, `SpecialistExecutor`, the coordinator, the queue, the live approval waits) were removed, and every behavior a client sees has a test in `tests/flow/test_compat_jobs.py`, `test_pending_approvals.py`, `test_job_platform.py`, `test_team_limits.py` and `tests/app/test_flow_wiring.py`.
- There is no queue now: a new run is refused when `jobs.maxActive` runs work (`jobs.maxQueued` was removed in the cleanup of 2026-12-05 and is a retired setting: accepted, ignored and logged). `flow/coordinator.py` was deleted, not renamed (the Analyst replaced it), and so were `flow/runner.py`, `flow/investigation.py`, `flow/policy.py` and `agents/specialists.py`; `AGENT_ROLES` and the old-name aliases of `load_agent_configs` went with them.
- Found while porting: Phase C had not wired several `settings.jobs` tunables into the new agents (context, token and result sizes, prompt cache, provider timeout, the closing report time) and had dropped the masking of configured agent keys. `Team` and `build_flow` now pass them on, with tests.
- The BitNet draft summarizer and the `job_plan` and `local_summary` operation codes were left in place here and removed in the cleanup of 2026-12-05 (Phase Final).
- New pipeline keys `report_standard` and `follow_ups`; new standards `kb/standards/investigation.md` and `pr-review.md` (with built-in defaults); `scripts/check_agents.py` also checks that each pipeline's standard has a default.

- [x] T078 [US6] Test: port the existing job tests so that `hub__submit_issue`, `hub__get_job`, `hub__get_job_detail`, `hub__provide_job_input` and `hub__cancel_job` run against the `investigate` pipeline — `tests/flow/test_job_*.py` — fails before T079
- [x] T079 [US6] Implement:
  - `pipelines/investigate.json`;
  - `flow/investigate.py` (from `investigation.py`);
  - `flow/compat_jobs.py` (maps `job_id` to `run_id`, from `runner.py`);
  - the Planner chooses the readers instead of `roles_for`.

  — verify: T078 passes (AC-7)
- [x] T080 [US6] Test and implement Planner follow-up questions to a reader within the run budget (FR-035) — `flow/engine.py`, `tests/flow/test_follow_up.py`
- [x] T081 [US6] Test: `review-pr`:
  - PR and Ticket readers run, then the Code reviewer on the PR diff evidence, then the Analyst;
  - the report cites files and lines;
  - no plan in the run contains a write tool, and nothing is posted.

  — `tests/flow/test_review_pr.py` — fails before T082
- [x] T082 [US6] Implement `pipelines/review-pr.json` and `agents/code_reviewer.py`: provider loop, no tools, structured findings, and uncited findings dropped (R4) — verify: T081 passes
- [x] T083 [US6] Remove `roles_for`, the old `JobRunner` execution path and the leftovers of `flow/coordinator.py`, keeping the pending-write approvals. Rename `coordinator.py` → `synthesis.py` if it is still used. — verify: QC passes, `test_module_boundaries` passes
- [x] T084 [US6] Docs: `docs/operations/shared-agent-hub.md` now describes the `investigate` pipeline; update the investigation section of `docs/client-rules.md` — verify: `check_docs.py` passes
- [x] T085 **Gate D**: `/ponytail`, `package_qc.py`, `smoke.py`, AC-7, then the version question

  Closed 2026-12-05: the user confirmed that the two upstream smoke failures (`logs` dev and prod, `sqlserver`) are caused by the network.
  - 2026-12-05: everything passes except the same two upstream checks in `smoke.py` as before (logs dev and prod, sqlserver), which the user must confirm. The version was raised to 0.14.0 by the user's decision (the job tools lose their queue and the offline BitNet draft, and `job_id` becomes a run ID).
  - `package_qc.py` passes: 1906 tests, coverage 93%, leaks, standards, docs, agents, compile. `smoke.py`: Hub, jira, pr and source pass.
  - AC-7: `tests/flow/test_compat_jobs.py` runs the six `hub__*` job tools against the real hub, sessions, skill files, `investigate` pipeline and engine (fake children and models).
  - Independent review (two agents that did not build the code): the correctness review confirmed seven defects, all fixed with regression tests: the Planner overriding the caller's project and environment, parallel starts passing the run cap, a long question making the hub refuse every reader's plan, redaction cutting the Planner's input to 6000 characters, a failed follow-up failing the run, the Code reviewer crashing on an odd JSON shape or accepting a weak citation and silently dropping pages that did not fit, and a start cancelled while planning leaving a stuck run. It also led to: a job waiting for something other than the environment, the closing report timing out with a step left `running`, sibling steps not cancelled when one raised, and a choice losing the run's inputs. The ponytail review's safe cuts were applied (`json_object` shared helper, simpler Code reviewer, follow-up pairs as tuples, two unused store methods, the redaction wiring).
  - Left for later, not applied: `store_call` is `asyncio.to_thread` (48 calls in 5 files); the text join of a result exists in five places; `AgentSpec.responsibility`, `writes`, `inputs` and `output` are read nowhere; the BitNet draft summarizer, the `DraftSummarizer` protocol, the three `bitnet.summary*` settings, the `job_plan` and `local_summary` codes, and the settings `jobs.maxQueued`, `approvalCodeMinutes` and `coordinatorSummaryChars` were read by nothing and are removed in the Phase Final cleanup (the loader keeps a table of retired settings, so an existing `hub.json` that still holds one loads and gets a warning); `get_job` cannot show a run whose report cannot be decrypted (the old job returned `summary_unavailable`).

---

## Phase E: `ticket-to-pr` (US3, P2)

**Goal**: An isolated Test agent, one Writer in a guarded worktree, an independent Code reviewer, two gates approved only by the user, then a push and a prefilled pull request link.

**Status (2026-12-05)**: T086 to T100 are built and checked together. Gate E ran at version 0.15.0 (the user's decision): `package_qc.py` passed (2227 tests, 4 skipped, coverage 94%) and `smoke.py` gave the same result as at Gate A to D (Hub, `jira`, `pr`, `source` pass; `logs` dev and prod and `sqlserver` fail their upstream checks). The user then confirmed that those two upstream failures are caused by the network, so T077, T085 and T101 are ticked.

- Built by parallel agents with disjoint files (runners, Test agent and signatures, gates and CLI, Status card, docs) and integrated by the owner; two review agents then checked the result and every confirmed defect was fixed with a test.
- Differences from the plan: the gate routes live under `/dashboard/api/runs...` (the admin token is enforced only for `/dashboard/` paths, so a client token can never decide a gate); a project without `repo` and `test_command` ends in the question "what next" with a plain explanation instead of `awaiting_input`, because a command typed in a chat would run on the machine (the keys come only from `config/private/projects.json`); the write phase is `flow/write_run.py`, a mixin of `FlowEngine`; the report standard of the plan is `implementation-plan`; the Test agent's criteria are the Ticket reader's summary; the budget restarts after each gate and the wait for the single Writer session costs the run nothing; the "Write test cases only" choice still starts the whole `ticket-to-pr`.
- Defects found by the independent review and fixed: `baton approve` needed a terminal (a piped `y` decided), the pushed branch had to be exactly the approved diff, hooks of the repository ran at commit and push (now skipped), the Code reviewer saw too little of a long diff and did not say so, a deciding call on a cancelled run, the Test agent's path rule (new test files only, no device names, no overwrite), `.gitignore` dropping locked tests, a local branch of a run that never pushed blocking the next run, control characters in the subject and in the link, the repository's own `.claude` settings.
- Not verified here: the `codex` runner (not installed; its constant is marked `verified=False`) and a real `claude -p` run (no run was made on purpose). A process the project's own tests leave running could still edit the worktree before the push; the digest check refuses such a push.
- Left for later, not applied: the process runners of `worktree.py` and `checks.py` still repeat a bounded subprocess helper; `CliResult` repeats `ProcessOutcome`; the `executable`, `limit`, `tail_chars` and `remote` parameters are used only by tests; the Go reader of `signatures.py`; the `AdminClient` of the CLI re-implements the desktop `request_json`.

### Foundation: runners

- [x] T086 [US3] Check the headless flags of the installed `claude` and `codex` CLIs. Record them as one constant per runner, and note the versions in research.md R3. A CLI that is missing marks its runner as unavailable. — `src/batonworks/runners/coding_cli.py` — verify: the `--help` output contains each flag that is used
- [x] T087 [US3] Test: worktree handling on temporary git repositories:
  - create, branch `baton/<key>`, lock tests, remove;
  - the guard reverts a change to a locked test and fails the round;
  - a write outside the worktree is detected;
  - a change to the main tree is detected.

  — `tests/runners/test_worktree.py` — fails before T088
- [x] T088 [US3] Implement `runners/worktree.py` (R5) — verify: T087 passes
- [x] T089 [P] [US3] Test and implement `runners/checks.py`: project test and lint commands from `projects.json`, `asyncio` subprocess, timeout, output tail — `tests/runners/test_checks.py`
- [x] T090 [P] [US3] Test and implement `runners/coding_cli.py`: fake CLI executable, working directory = worktree, timeout, captured result — `tests/runners/test_coding_cli.py`
- [x] T091 [P] [US3] Test and implement `runners/remote.py`:
  - push to a local bare remote;
  - parse the PR link from fake Bitbucket push output, with a fallback URL;
  - never force-push;
  - report conflicts.

  — `tests/runners/test_remote.py`

### Core logic: agents and gates

- [x] T092 [US3] Test: Test-agent isolation (AC-4):
  - its recorded inputs hold only the criteria, signatures and kb content (checked through `input_digest` and the stored input);
  - a `source__read` call is refused;
  - its output is structured test files.

  — `tests/agents/test_test_agent.py` — fails before T093
- [x] T093 [US3] Implement `agents/test_agent.py` and extract public signatures from Source evidence (`flow/signatures.py`) — verify: T092 passes
- [x] T094 [US3] Test and implement `agents/writer.py`, which builds the request from the plan, the report and the locked test names, and never includes the Test agent's inputs — `tests/agents/test_writer.py`
- [x] T095 [US3] Test: gates:
  - approve and reject through the admin API are digest-checked, and the channel is recorded;
  - `flow__answer` cannot approve;
  - an expired gate leads to `awaiting_choice`.

  — `tests/flow/test_gates.py`, `tests/hub/test_runs_api.py` — fails before T096
- [x] T096 [US3] Implement `flow/gates.py`, `hub/admin/runs_api.py` (a `GateController` injected by `app`) and the CLI commands `baton approve|reject|worktree remove`. Regenerate `routes.json` on purpose. — verify: T095 passes
- [x] T097 [US3] Add a "Waiting for you" card to the status app: it lists pending gates, shows the plan or diff in pages, and offers approve and reject. Add `en` and `vi` locale keys. — `src/batonworks/desktop/…`, `tests/desktop/test_desktop_gates.py`

### Integration and gate

- [x] T098 [US3] Test: `ticket-to-pr` end to end (AC-5, AC-6):
  - a rejected plan gate writes nothing;
  - after approval, tests are locked, the Writer rounds run, and the review loop stops at 2;
  - the diff gate, the push to a bare remote and the PR link follow, with no merge;
  - only one Writer session runs at a time;
  - a Writer model equal to the reviewer model is refused.

  — `tests/flow/test_ticket_to_pr_e2e.py` — fails before T099
- [x] T099 [US3] Implement:
  - `pipelines/ticket-to-pr.json` and the engine loop wiring;
  - the project command keys (`repo`, `test_command`, `lint_command`, `base_branch`) in `core/projects.py` and `config/projects.example.json`;
  - `awaiting_input` when those keys are missing.

  — verify: T098 passes
- [x] T100 [US3] Docs:
  - the write path in `docs/agents-and-pipelines.md`;
  - the gates card in `docs/desktop-app.md`;
  - `docs/settings.md`;
  - the push audit event in `docs/security-and-logging.md`;
  - `README.md`.

  — verify: `check_docs.py` passes
- [x] T101 **Gate E**: `/ponytail`, `package_qc.py`, `smoke.py`, AC-4, AC-5, AC-6, then the version question

  Closed 2026-12-05: the user confirmed that the two upstream smoke failures (`logs` dev and prod, `sqlserver`) are caused by the network.

---

## Phase Final: Convergence

**Status (2026-12-05)**: five independent read-only audits ran against spec 011 (name and layout; agents, knowledge base and Planner; pipelines, gates and the write path; migration and the child repositories; documents against code). All five found drift and none found a blocking defect. There is no `checklist.md` in this folder, so the acceptance criteria of `spec.md` were the checklist.

- Fixed in code, each with a test that fails without the fix:
  - `flow` no longer calls the child path: the approved-write executor is injected by `app`; the model providers moved from `flow/tools.py` to `llm/providers.py`; the boundary test now checks that every module sits in a part and runs the real import check on a temporary tree; a gitignore test covers `.batonworks/` and `kb/private/`.
  - Planner: an environment is asked for when the project has no default; a time window the Planner returns is kept only if it is absolute, has a time zone and its dates appear in the request; the shown workflow lists the agents, budget, gates and unavailable optional agents; the Analyst is told which optional readers were missing.
  - Agents: a Test-agent call outside its allowlist reaches the hub, which denies and audits it, and agents of a run are enforced in every policy mode; every claim in a report (not only bullets) cites evidence or is labeled a hypothesis; a failed reader call and a ticket sync become limitations; skill texts, front matter and the Writer's pipeline inputs say what the code does.
  - Write path: earlier rejection notes stay in the gate 2 subject; gate 2 says when there is no remote and approving then keeps the branch local; a budget stop in the write phase marks the run `partial`; new audit event `flow.worktree.guard`; "write test cases only" is a real tests-only mode (no Writer, no checks, no review loop) that needs only the Test agent.
  - Migration: a data file is copied through `<name>.part` and checked before it takes its name; an unwritable or missing client file becomes a `manual` line; client paths are held as `manual` until the repository folder is named `batonworks`; the second run is proved to change nothing; the old Status app stop is tested.
- Fixed in the spec, contracts and documents: FR-002 to FR-004, FR-010, FR-013, FR-016, FR-022, FR-034, FR-044, FR-046, FR-047, FR-064, US1 scenario 5, US5 scenario 4, US6, US7, the edge cases (base branch moved, no remote), AC-7, AC-10, SC-006, NFR-006; `contracts/files.md`, `tools-and-api.md`, `data-model.md`, `plan.md`; the Setup step numbers, stale code comments, README and the former-name wording, the order of the migration steps and the tool-pin step (T047).
- Decided not to change (recorded in the spec): budgets are per pipeline and restart after each gate, not per agent; the Test agent's criteria are the Ticket reader's findings; the Code reviewer sees the diff only; the retired job runner's queue, coordinator and offline draft summary are gone; the admin token is a file readable by the same user, so the gate checks stop an AI client by accident, not a hostile process of that user; the migration keeps a file that already exists in the new data folder (it may be the new Hub's own `connection.json`).
- Dead code that no caller read, removed on 2026-12-05 at the user's request (each deletion was checked with `git grep` over `src/`): `ObservedCondenser`, `DraftSummarizer` and `BitnetDraftSummarizer` (with `hub/ext/bitnet/summarize.py`), the `bitnet.summary*` settings, the `job_plan` and `local_summary` operation codes and their locale keys, the settings `jobs.maxQueued`, `jobs.approvalCodeMinutes` and `jobs.coordinatorSummaryChars`, the `JobStore` methods only tests called (`create_job`, `list_jobs`, `count_jobs_by_state`, `get_request`, `create_pending_call`; tests now insert legacy rows through `tests/helpers/legacy_jobs.py`), `RunnerSpec.verified`, and the `report` parameter of `build_writer_request`. The six settings are listed in the loader's table of retired settings (`RETIRED_SETTINGS` in `core/settings.py`): a `hub.json` that still holds one loads, and a warning names the key. Released as 0.15.2 (the user's decision); `package_qc.py` passed on this tree before the version line changed (2319 tests, 4 skipped, coverage 94%). Still left: a worktree is not removed at retention (it stays until the user removes it).
- [x] T102 Run `/speckit-converge` against spec 011 and fix any drift between the spec, the plan, the docs and the code — verify: `package_qc.py` passes at the end of this phase

  Done at version 0.15.1 (the user's decision): `package_qc.py` passed (2318 tests, 4 skipped, coverage 94%); `smoke.py` gave the same result as at every gate (Hub, `jira`, `pr`, `source` pass; `logs` dev and prod and `sqlserver` fail their upstream checks).
- [x] T103 Tick AC-1 to AC-11 in `spec.md`, and set its status to `Implemented`

  Status: AC-1 to AC-10 were ticked after the audits checked each against code and tests. AC-11 was ticked on 2026-12-05 when the user confirmed that the two upstream `smoke.py` failures (`logs` dev and prod, `sqlserver`) are caused by the network; `package_qc.py` passes with coverage 94%.
- [x] T104 Migrate the private child configs: `ops/migrate.py` renames the old folder name in the path keys of `config/private/mcps/<id>.json` (item `child-config:<id>`), found on the user's machine at T047 (a `command` of `../mcp-hub/.venv/...` kept a child from starting) — verify: `tests/ops/test_migrate.py` (account values and key order kept, held as `manual` until the folder is renamed, second run changes nothing) and `package_qc.py`

  Done at version 0.15.3 (the user's decision): `package_qc.py` passed (2324 tests, 4 skipped, coverage 94%; its leak check first caught a drive-letter path in the new test data, which is now relative). On the user's machine the new step also rewrote the `args` and `env` paths of four child configs that the first fix by hand had not shown.

---

## Dependencies

- **Phase order is strict**: A → B → C → D → E. Each phase ends releasable (R17).
- **Phase A**: T004–T007 come before any move. Moves T009 → T011 → T012 run in order. T013, T014 and T016 can run in parallel after T011. T018 needs T011 and T017. T020 runs after all moves. T021 runs after T020.
- **Phase B**: T024 → T025 → T026 → T027 → T028 come first. T029–T032 can follow in parallel where they touch different files. T033 → T034 → T035 → T036 → T037 → T038. T040–T043 can run at any time in Phase B. T044 comes before the rollout tasks T045 → T046 → T047.
- **Phase C**:
  - T048 and T049–T050 come before T051.
  - T052 → T053 → T055, and T054 runs alongside.
  - T056 → T057 → T058 come before any agent work.
  - T059–T064 (engine) run before T066–T070 (agents).
  - T071–T075 run last.
- **Phase D**: T078 → T079 → T083. T080–T082 need T079.
- **Phase E**: T086 comes first. T087–T091 are runners (T089–T091 in parallel). T092–T097 are agents and gates. Then T098 → T099.

## Parallel examples

- **Phase A**: T013 (`planning/` and `results/`), T014 (admin and ext) and T016 (ops) once T011 is done.
- **Phase B**: T040–T043 (child repositories) alongside T033–T038 (migration).
- **Phase C**: T051 (starter kb content) alongside T052–T053 (skill parser).
- **Phase E**: T089 (checks), T090 (coding CLI) and T091 (remote) after T088.
