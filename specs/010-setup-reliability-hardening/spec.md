# Feature Specification: Setup Reliability & Runtime Hardening

**Feature Branch**: `010-setup-reliability-hardening`
**Created**: `2026-12-02`
**Status**: `In Verification`
**Input**: Repository review of 2026-12-02 (Spec Kit feature review for bottlenecks and latent bugs, plus a `/ponytail` over-engineering audit). The user reported that installing mcp-hub on another Windows PC often fails or appears frozen, that a non-technical user cannot tell from the Setup output what is happening or what to do next, and that configuration files must always exist after installation so the user only fills in values.

## Executive Summary

Installing mcp-hub on a fresh Windows PC is unreliable: Setup can stop at step 2 until the user closes the status app, runs long silent downloads that look like a hang, fails with messages such as `exit code 1`, and leaves the user to create several private configuration files by hand. Separately, the review found that the job approval flow has an unreachable code path and two races that can report a write as approved when it never ran, that some redaction and policy checks have gaps, and that several large-result operations block the Hub's event loop.

This feature makes Setup predictable and self-explanatory for a non-technical user, provisions every configuration file from templates so the user only fills values in one place, makes the installed footprint smaller, fixes the job approval, redaction and policy defects, removes event-loop bottlenecks, deletes dead code, and realigns specs and docs with the code.

## Clarifications

### Session 2026-12-02

- Q: The one-time approval code for `hub__approve_job` is created but never delivered to anyone. Show it to the admin, or delete the path? → A: **Delete the one-time code path.** The admin channel (mcp-hub Status, `hubctl approvals`) is the only way to approve or reject.
- Q: Which fix groups are in scope? → A: **All four**: correctness bugs, event-loop bottlenecks, ponytail cleanup, spec/docs drift — plus the later-added setup/packaging, configuration provisioning and Setup logging work.
- Q: Where does the user fill in account values? → A: **One place: the Hub-side files** in `config/private/`. Setup never creates `.env` or `dbconfig.json` inside child repositories (an empty child-local file would take priority over the Hub file). The only child-side file created is the source child's `projects.json`, because the Hub has no equivalent section.
- Q: Remove developer tools and Qt from the end-user Hub environment? → A: **Yes.** The status app ships as its own installer; the Hub environment installs only what the service needs.
- Q: Language of Setup output? → A: English, in plain non-technical wording (AGENTS.md: English only for UI and log strings).

## User Scenarios & Testing

### User Story 1 - Setup never looks frozen and always says what to do next (Priority: P1)

A non-technical user double-clicks `Setup.cmd` on a fresh PC. Every step and sub-step prints what it is doing, how long it usually takes, and its result. Long operations show live output or a "still working" line at least every 20 seconds. A failure shows a plain-language cause ("Why") and a concrete action ("Next"), never a PowerShell stack trace. The whole run is saved to a log file whose path is printed at the start and the end. The status app installer does not block Setup.

**Why this priority**: This is the failure the user hits today; without it every other install fix is invisible to the user.

**Independent Test**: Run `Setup.cmd` in a clean Windows Sandbox (no Git, uv or Python). Observe that step 2 completes without closing the app, that step 3 prints sub-steps with durations, that the console never stays silent for more than 20 seconds, and that `logs/setup-<timestamp>.log` holds the output of uv, winget, npm and dotnet.

**Acceptance Scenarios**:

1. **Given** a first install where the status app installer offers to launch the app, **When** Setup runs step 2, **Then** the installer runs silently, Setup continues to step 3 without waiting for the app to exit, and Setup opens the app itself at the end.
2. **Given** a long-running sub-step (uv sync, winget install, npm build, dotnet publish), **When** no output line arrives for 20 seconds, **Then** Setup prints `... still working: <sub-step> (<elapsed>)` with the usual duration and "do not close this window".
3. **Given** a known failure (no network or TLS error, missing winget, no administrator rights for a runtime, a drive without ACL support, files locked by a running AI client, GitHub rate limit), **When** the sub-step fails, **Then** Setup prints `FAILED`, a `Why:` line, a `Next:` line and the log path, and continues with independent steps where safe.
4. **Given** an unknown failure, **When** the sub-step fails, **Then** Setup prints the last 10 lines of that sub-step's output and the log path.
5. **Given** Setup finishes, **When** the summary prints, **Then** it lists each of the 6 steps as `OK`, `WARN` or `FAILED` with its duration, followed by a numbered "What to do now" list.

---

### User Story 2 - Configuration files always exist; the user only fills values in one place (Priority: P1)

After Setup (or `hubctl install`), every private configuration file the Hub reads exists, created from its tracked template with every key present and empty values. Setup and the status app list exactly which files to fill and in what order. Running Setup again never overwrites a file the user already filled.

**Why this priority**: Users currently have to discover and hand-create `projects.json`, `agents.json` and per-child files; the desktop button that creates child files only works while the Hub runs.

**Independent Test**: Run the provisioning command against a temporary private directory: all target files appear with the template's keys; fill one value, run it again, and confirm the file is byte-for-byte unchanged.

**Acceptance Scenarios**:

1. **Given** a fresh checkout, **When** Setup or `hubctl install` runs, **Then** `config/private/mcps/<id>.json` exists for every child listed in `config/hub.example.json`, plus `config/private/projects.json` and `config/private/agents.json`, and the source child's `config/private/projects.json`.
2. **Given** a target file already exists, **When** provisioning runs again, **Then** the file is not opened, read or modified.
3. **Given** a template, **When** it is compared with the keys the code reads, **Then** no key the code reads is missing (including the `mssql` timeouts and masking keys and the OpenCode `base_url`).
4. **Given** the status app's Config tab, **When** the Hub is stopped, **Then** each file can still be opened, and the tab lists `projects.json` and `agents.json` next to the child files and states that a child-local file, if present, takes priority.
5. **Given** a child without a `config_status` tool (for example Jira), **When** the Config tab shows it, **Then** it shows "cannot be checked" instead of a false "Missing".

---

### User Story 3 - A smaller, sturdier install on any Windows PC (Priority: P1)

Setup works on PCs without winget, with an old uv on PATH, with Windows PowerShell 5.1 or PowerShell 7, from a ZIP download, on a standard (non-admin) account, and on drives without ACL support, and it downloads only what the Hub service needs.

**Why this priority**: Each of these conditions currently stops Setup or leaves it half-installed on some machines.

**Independent Test**: In a clean sandbox, run Setup once per condition (winget removed, old uv on PATH, ZIP download, non-admin account) and confirm it either succeeds or ends with a `Why`/`Next` message, never an unhandled error. Confirm the Hub `.venv` contains no `pytest`, `ruff`, `coverage` or `PySide6`.

**Acceptance Scenarios**:

1. **Given** winget is missing, **When** Setup needs Git, **Then** it prints how to install Git or App Installer and stops cleanly.
2. **Given** a uv older than the pinned version is on PATH, **When** the environment is prepared, **Then** the pinned uv is downloaded and used.
3. **Given** a shell where `Get-FileHash` is unavailable, **When** uv is downloaded, **Then** its SHA-256 is still verified.
4. **Given** a download fails transiently, **When** Setup downloads uv or the app installer, **Then** it retries up to 3 times with TLS 1.2 enabled and the progress bar hidden; an HTTP 403 rate limit is reported as such, not as "private repository".
5. **Given** a ZIP download without `.git`, **When** the app is installed, **Then** the release repository comes from a tracked default and Setup states that Hub updates require a Git clone.
6. **Given** the follow-up commands Setup prints, **When** the user copies them into a fresh terminal, **Then** they run (full path to uv when it is not on PATH; `powershell -ExecutionPolicy Bypass -File ...` for scripts).
7. **Given** a Hub update started from the status app, **When** `hubctl restart` stops processes that use `.venv`, **Then** the running update process is not stopped.
8. **Given** the status app is hidden or in mini-bar mode, **When** Setup must close it, **Then** Setup closes it without asking the user.

---

### User Story 4 - Job approvals are correct and cannot report a write that never ran (Priority: P1)

An operator approving or rejecting a pending write from the admin channel sees an outcome that matches what happened: an approved write runs exactly once or the approval is refused; a rejection stops the job's remaining work and keeps the rejection summary; waiting for approval never lets more jobs run than `max_active`.

**Why this priority**: The current flow can show `applied: true` while the write never runs, and `hub__approve_job` can never succeed because its code is never delivered.

**Independent Test**: With fake children and providers, drive a job into `awaiting_approval`, cancel the waiting specialist at the job deadline, approve in that window, and confirm the approval is refused or the write runs; reject a pending write and confirm the job task is cancelled and the summary is kept.

**Acceptance Scenarios**:

1. **Given** the MCP tool list, **When** a client lists tools, **Then** `hub__approve_job` is absent and no approval code is created or stored in memory.
2. **Given** a job whose waiting specialist was cancelled but whose task still runs, **When** the admin approves, **Then** the approval is refused (`applied: false`) or the stored write runs; it is never reported as applied without running.
3. **Given** a pending write, **When** the admin rejects it, **Then** the job task is cancelled, no further model or child calls start, and the job's final summary is the rejection summary.
4. **Given** `max_active` jobs, **When** one job waits for approval, **Then** no additional job starts because of that wait.
5. **Given** a failure while a job is `awaiting_approval`, **When** the job fails, **Then** it is settled immediately rather than at the next restart.

---

### User Story 5 - Redaction and plan policy have no bypasses (Priority: P2)

Secrets are redacted from every part of a child result, every Hub tool that reads stored results requires a plan, and the plan's repeat, retry and limit rules hold under concurrency and string-typed arguments.

**Why this priority**: These are latent security and correctness gaps that do not affect setup but weaken the Hub's guarantees.

**Independent Test**: Unit tests with fake children: a secret inside `structuredContent` and inside an embedded resource is redacted; `hub__get_full_result` without a plan is refused; two identical concurrent calls on one plan yield one success and one policy refusal; `"limit": "5000"` above the playbook limit is refused.

**Acceptance Scenarios**:

1. **Given** a child result whose `structuredContent` or embedded resource text contains a configured secret, **When** it is returned or cached, **Then** the secret is redacted.
2. **Given** a direct `hub__get_full_result` call without a valid plan, **When** policy is `enforce`, **Then** it is refused the same way it is inside `hub__batch`, and a refused or failed call is audited as failed, not succeeded.
3. **Given** two identical calls on one plan in flight at the same time, **When** both are checked, **Then** the second is treated as a repeat; a cancelled or timed-out batch item counts as an attempt.
4. **Given** a string `limit` above the playbook's maximum, **When** the call is checked, **Then** it is refused.
5. **Given** a batch item that raises an exception, **When** the batch returns, **Then** that item reports an error type (not "Timed out") and the error is audited.
6. **Given** routes or config are being reloaded, **When** a call or a warn-mode policy note looks up its route, **Then** no `KeyError` reaches the client.

---

### User Story 6 - Large results never stall the Hub (Priority: P2)

Operations on large results (full-result search with a client regex, redaction, cache copies, condensing, plan snapshots, job detail paging, specialist input minimization) never block the event loop, so other clients' calls stay responsive.

**Why this priority**: A single large or adversarial result currently freezes every client of the shared Hub.

**Independent Test**: While `hub__get_full_result` runs a catastrophic regex over a large stored result, a concurrent `hub__status` call returns within 1 second.

**Acceptance Scenarios**:

1. **Given** a full-result search with a client regex, **When** it runs, **Then** it runs off the event loop and the regex length is bounded.
2. **Given** a batch item whose condensing already gave up, **When** the batch packs results, **Then** it is not condensed again on the event loop.
3. **Given** a result above the large-result threshold, **When** it is redacted, cached and observed, **Then** that work runs in one worker-thread step.
4. **Given** several workflow calls in quick succession, **When** plan snapshots are saved, **Then** writes are coalesced to the latest snapshot and a write failure is audited.
5. **Given** a subprocess timeout on Windows in preflight or the updater, **When** the timeout fires, **Then** the whole process tree is stopped and the call returns.
6. **Given** a large job result, **When** its detail is paged, **Then** each page does not decrypt the whole blob again.

---

### User Story 7 - Less code to maintain (Priority: P3)

Dead code, test-only helpers, a stateless policy class, duplicate time parsers and duplicate defaults are removed without behavior change.

**Why this priority**: Lower risk and value than the fixes above, but reduces the surface the other stories touch.

**Independent Test**: The full QC suite passes after removal and `git grep` finds no remaining references.

**Acceptance Scenarios**:

1. **Given** the listed dead and test-only symbols, **When** the cleanup lands, **Then** they no longer exist and tests exercise the real code paths instead.
2. **Given** core time parsing, **When** an ISO timestamp is parsed, **Then** one shared leaf helper does it.

---

### User Story 8 - Specs and docs match the code (Priority: P3)

Docs list OpenCode as a provider, spec 007 records that `source__callers` is temporarily withdrawn, spec 003 records the current playbook count, and every doc reflects the removal of `hub__approve_job` and the new provisioning command.

**Why this priority**: Documentation drift misleads users and agents but does not break running systems.

**Independent Test**: `scripts/check_docs.py` passes and a grep for `hub__approve_job` and "one-time code" returns only history files.

**Acceptance Scenarios**:

1. **Given** the provider docs, **When** a reader looks for supported agent providers, **Then** OpenCode is listed with its `base_url`.
2. **Given** spec 007, **When** a reader checks `source__callers`, **Then** an amendment states it is withdrawn until mcp-read-source provides it.

### Edge Cases

- Setup run a second time after a partial failure: completed steps are skipped and filled config files are untouched.
- Setup run while the Hub service and AI clients hold `.venv` files open: the user sees a `Why`/`Next` message naming the clients to close.
- Network loss during the uv or Python download: retries, then `Why: no internet connection` and `Next: reconnect and run Setup again`.
- A profile path with spaces or non-ASCII characters (for example Vietnamese user names): every path is passed literally.
- A standard (non-admin) account where winget cannot install Node.js or the .NET SDK: the affected children are listed as skipped with the reason; the Hub still starts.
- A child repository that failed to clone: its config file is still provisioned from the Hub template so the user can fill it once the child is present.
- Approval and cancellation arriving at the same time: exactly one outcome is recorded.
- `full_results.maxEntries` set to 0: storing a result does not raise.

## Requirements

### Functional Requirements

**Setup output and logging (US1)**

- **FR-001**: Setup and `hubctl install|start|restart` MUST stream child process stdout and stderr line by line to the console and to the setup log while the process runs, without opening a console window for the child.
- **FR-002**: When a running sub-step produces no output for 20 seconds, Setup MUST print a "still working" line with the sub-step name, elapsed time and its usual duration.
- **FR-003**: Each sub-step MUST print its name before it runs and `OK (<duration>)`, `WARN` or `FAILED` after it ends.
- **FR-004**: A failed sub-step MUST print `Why:` and `Next:` lines for known failure classes and the last 10 output lines for unknown ones; Setup MUST NOT print a PowerShell stack trace.
- **FR-005**: Setup MUST write `logs/setup-<yyyyMMdd-HHmmss>.log` with a timestamp per line, keep the 5 most recent logs, and print the path at the start and in the summary. The log MUST NOT contain configuration values.
- **FR-006**: Setup MUST end with a per-step status and duration table and a numbered "What to do now" list; `Setup.cmd` MUST return Setup's exit code.
- **FR-007**: `preflight --install` MUST print a flushed progress line before and after each runtime install and each child prepare step, including a notice when Windows may ask for permission.

**Configuration provisioning (US2)**

- **FR-008**: A provisioning command (`scripts/private_config.py init`) MUST copy each template to its private target only when the target does not exist: `config/mcps/<id>.example.json` → `config/private/mcps/<id>.json` for each child in `config/hub.example.json`, `config/projects.example.json` → `config/private/projects.json`, `config/agents.example.json` → `config/private/agents.json`, and the source child's `config/projects.example.json` → its `config/private/projects.json`.
- **FR-009**: Provisioning MUST NOT open, read, merge into or overwrite an existing target file, and MUST NOT create `.env` or `dbconfig.json` files in child repositories.
- **FR-010**: Setup and `hubctl install` MUST run provisioning; `private_config.py keys|set` MUST provision the named server's file when it is missing instead of failing.
- **FR-011**: Templates MUST contain every key the code reads: the `mssql` connection, query and lock timeouts, masked column patterns and context directory; the agents `base_url` and the list of valid providers; consistent pr-companion `workspace`/`repository` naming.
- **FR-012**: The status app Config tab MUST list `projects.json` and `agents.json`, open any provisioned file while the Hub is stopped, state that a child-local file takes priority, and show "cannot be checked" for a child without `config_status`.
- **FR-013**: The provisioning copy logic MUST be shared by the script and the Hub's existing "Open" action, not duplicated.

**Install robustness and footprint (US3)**

- **FR-014**: The status app installer MUST run silently from Setup so that Setup never waits for the launched app; Setup MUST check the installer exit code.
- **FR-015**: Setup MUST detect a missing winget before using it and stop with `Why`/`Next`.
- **FR-016**: The uv bootstrap MUST verify SHA-256 without `Get-FileHash` and MUST use the pinned uv when the uv on PATH is older.
- **FR-017**: All Setup downloads MUST use one helper with TLS 1.2, a hidden progress bar, 3 retries with backoff, and distinct handling of HTTP 403 rate limits.
- **FR-018**: Every command Setup or the installer prints for the user MUST run as printed in a fresh Windows PowerShell 5.1 window.
- **FR-019**: Without a Git `origin`, the release repository MUST come from a tracked default, and Setup MUST say that Hub updates need a Git clone.
- **FR-020**: The Hub environment synced for end users MUST exclude the development group and Qt; Qt MUST live in a `desktop` dependency group included by the `dev` and `build` groups.
- **FR-021**: `hubctl restart` invoked by the updater MUST NOT stop the updater process.
- **FR-022**: Closing the status app MUST fall back to stopping the process when its main window cannot be closed.
- **FR-023**: ACL hardening MUST warn instead of aborting on drives that do not support ACLs.

**Job approvals (US4)**

- **FR-024**: The Hub MUST NOT expose `hub__approve_job`, create one-time approval codes, keep them in memory, or emit `approval.code_issued`. The `pending_calls.code_hash` column MAY remain with an empty value (no schema migration).
- **FR-025**: An admin approval MUST be refused when the job task is alive but no specialist is waiting for it.
- **FR-026**: An admin rejection MUST cancel the job task, and a finishing job MUST NOT overwrite the summary of a job that is no longer running or awaiting approval.
- **FR-027**: Waiting for approval MUST NOT release the job's active slot while sibling specialists run, and the wait MUST end when the approval expires.
- **FR-028**: A job failure MUST settle jobs in `awaiting_approval` as well as `running`.

**Redaction and policy (US5)**

- **FR-029**: Result redaction MUST cover `structuredContent` and embedded resource text in addition to text blocks.
- **FR-030**: Direct `hub__get_full_result` calls MUST require a plan under the same rule as in `hub__batch`; failed calls MUST be audited as failed.
- **FR-031**: Repeat and retry tracking MUST reserve a call before it runs so concurrent identical calls cannot both pass, and MUST record cancelled or timed-out batch items.
- **FR-032**: The playbook `limit` check MUST apply to numeric strings.
- **FR-033**: A batch item exception MUST be reported with its error type and audited.
- **FR-034**: Route lookups after a child call and during server reload MUST NOT raise `KeyError` to the client; the full-result store MUST tolerate `maxEntries` of 0.

**Event loop and performance (US6)**

- **FR-035**: Full-result fetch and search MUST run in a worker thread with a bounded regex length.
- **FR-036**: Batch packing MUST NOT re-condense, on the event loop, items whose condensing already gave up.
- **FR-037**: For results above the existing large-result threshold, redaction, cache sizing and copying, and workflow observation MUST run in one worker-thread step; the secret list MUST be sorted once at start.
- **FR-038**: Plan snapshot writes MUST be coalesced to the latest snapshot, and write failures MUST be audited.
- **FR-039**: Preflight and updater subprocess timeouts MUST stop the whole process tree on Windows.
- **FR-040**: Specialist input minimization MUST truncate before parsing and redacting, off the event loop.
- **FR-041**: Job detail paging MUST NOT decrypt the full blob for every page; the queue capacity check MUST count in SQL; job queries MUST have indexes on `state`, `created_at` and `expires_at`.
- **FR-042**: The BitNet sidecar MUST NOT orphan its server process when stopped during start, and its log MUST be size-bounded.

**Cleanup (US7) and docs (US8)**

- **FR-043**: Remove the dead and test-only symbols listed in [research.md](research.md#ponytail-cleanup), `jobs/timeutil.py`, the stateless `SideEffectPolicy` class, duplicate core ISO parsers and duplicate cache defaults, without behavior change.
- **FR-044**: Update the owning docs for every change above in the same change, including OpenCode provider docs, the spec 007 amendment, the spec 003 playbook count, and removal of `hub__approve_job` from client rules (with a new version line), reference, architecture, security-and-logging, the shared-agent-hub runbook, the client skill template and the Hub instructions.

### Non-Functional Requirements

- **NFR-001 (Platform)**: Setup MUST work from Windows PowerShell 5.1 started by `Setup.cmd` and MUST NOT require PowerShell 7, administrator rights for the Hub itself, or a pre-installed Python, uv or Git (Git may be installed by Setup via winget).
- **NFR-002 (Privacy)**: Setup, provisioning and logs MUST NOT read, print or store account values; tracked files keep repo-relative paths and placeholders only (AGENTS.md "Privacy and paths").
- **NFR-003 (Event loop)**: No new synchronous file, database, crypto or large-text work on the tool-call path (AGENTS.md "No blocking work on the event loop").
- **NFR-004 (Standards)**: English-only strings, functions of at most 50 lines, one-way module dependencies, tunables in `settings.py` with documentation, offline tests with bounded waits, coverage gate unchanged.
- **NFR-005 (Compatibility)**: No schema migration of `jobs.sqlite3`; existing filled private files keep working unchanged.

### Key Entities

- **Setup step / sub-step**: name, usual duration, status (`OK`, `WARN`, `FAILED`), duration, `Why`/`Next` text, output tail.
- **Setup log**: timestamped lines under `logs/`, 5 most recent kept.
- **Provisioned config file**: template path → private target path, created only when missing.
- **Pending call**: job ID, tool, agent, sealed arguments, expiry, approved flag (code hash unused).
- **Dependency groups**: runtime (end users), `desktop` (Qt), `dev` (tests, lint; includes `desktop`), `build` (PyInstaller; includes `desktop`).

## Non-Goals

- Code signing the installer or executables (needs the user's certificate); documented as a known limitation.
- Translating Setup output into Vietnamese or other languages.
- Creating or filling child-local `.env` or `dbconfig.json` files, or merging new keys into already filled private files.
- Supporting PAC/WPAD proxies for downloads.
- Re-enabling `source__callers` (tracked separately until mcp-read-source provides it).
- Turning rarely tuned settings into constants, removing extension Protocols, or flattening runtime mixins.
- Raising the version without asking the user.

## Acceptance Criteria

- [ ] **AC-1**: In a clean Windows Sandbox, `Setup.cmd` completes all 6 steps without user interaction at step 2 and ends with the summary table and "What to do now" list.
- [ ] **AC-2**: During step 3 the console shows a new line at least every 20 seconds; `logs/setup-*.log` contains uv and winget output and no configuration values.
- [ ] **AC-3**: A simulated network failure during the uv download ends with `FAILED`, `Why:`, `Next:` and the log path, and no stack trace.
- [ ] **AC-4**: After Setup, every file listed in FR-008 exists with all template keys; a second Setup run leaves a filled file byte-for-byte unchanged.
- [X] **AC-5**: The status app Config tab opens `projects.json` and `agents.json` while the Hub is stopped and shows "cannot be checked" for Jira.
- [X] **AC-6**: The end-user `.venv` contains no `pytest`, `ruff`, `coverage` or `PySide6`; `scripts/build_desktop.py` still builds and verifies the installer.
- [X] **AC-7**: `hub__approve_job` is not in the tool list; the approve-during-cancel race test and the reject-cancels-job test pass.
- [X] **AC-8**: Redaction tests for `structuredContent` and embedded resources, the planless `hub__get_full_result` refusal, the concurrent repeat refusal and the string `limit` refusal pass.
- [X] **AC-9**: A concurrent `hub__status` returns within 1 second while a catastrophic regex search runs over a large stored result.
- [X] **AC-10**: `git grep` finds no references to the removed symbols outside history docs.
- [X] **AC-11**: `uv run python scripts/package_qc.py` and `uv run python scripts/smoke.py` pass.

## Success Criteria

### Measurable Outcomes

- **SC-001**: Setup never stays silent for more than 20 seconds during any step.
- **SC-002**: Zero manual file creation is needed after Setup; the user only edits values in files Setup listed.
- **SC-003**: Every Setup failure path covered by tests prints a `Why` and a `Next` line.
- **SC-004**: The end-user Hub environment download shrinks by the size of PySide6 and the development tools (measured before and after with `uv tree` and the `.venv` size).
- **SC-005**: No approval outcome reported to the operator differs from what was executed (race tests).
- **SC-006**: A concurrent lightweight Hub call stays under 1 second while a large-result operation runs.
- **SC-007**: QC gates (`package_qc.py`, `smoke.py`) pass with coverage at or above 85%.

## Assumptions

- AGENTS.md is the governing rule set; `.specify/memory/constitution.md` is still an unfilled template.
- Findings marked "needs verification" in [research.md](research.md) are confirmed by a failing test before they are fixed; a finding that cannot be reproduced is dropped and recorded in `tasks.md`.
- Child repositories keep their configuration priority (environment > child-local file > Hub section).
- The status app keeps its own installer and update channel (GitHub Releases); its frozen bundle is already complete.
