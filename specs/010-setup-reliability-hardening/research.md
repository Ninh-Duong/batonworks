# Research: Setup Reliability & Runtime Hardening

**Date**: `2026-12-02` | **Spec**: [spec.md](spec.md)

Source: a read-only review of `src/mcp_hub/`, `scripts/`, `packaging/` and `specs/001`–`009` on 2026-12-02. Paths are repo-relative; lines refer to commit `f8c2f79`.

Legend: **Verified** = re-read in code during the review. **Needs verification** = reported by review; confirm with a failing test before fixing, and drop it (noting why in `tasks.md`) if it does not reproduce.

## 1. Setup output and logging (US1)

### R1.1 Child process output is buffered and stderr is lost — Verified

- **Where**: `scripts/hubctl.ps1:79-92` (`Invoke-Hidden` uses `StandardOutput.ReadToEnd()`; stderr not redirected); `scripts/hubctl.ps1:94-100` (`Sync-HubEnvironment` prints nothing and throws `Could not prepare the locked Hub environment (exit code N)`).
- **Effect**: during `uv sync` and `preflight --install` (winget up to 900 s per runtime) the console stays silent for minutes; failures carry no cause.
- **Decision**: replace with `Invoke-Streamed`: `CreateNoWindow`, redirect both streams, `BeginOutputReadLine`/`BeginErrorReadLine` into a queue drained in a `WaitForExit(1000)` loop, heartbeat after 20 s of silence, return exit code and output tail.
- **Rationale**: keeps the "no console window" property (Windows Terminal ignores `-WindowStyle Hidden`, comment at `hubctl.ps1:82`) while giving live output.
- **Alternatives**: `Start-Transcript` (does not capture native output reliably in 5.1); `Start-Process -RedirectStandardOutput` to files plus tailing (two files, no ordering).

### R1.2 Setup has no sub-steps, log file, or summary — Verified

- **Where**: `scripts/setup.ps1:32-36` (`Write-Step` only), `:137-157` (`Invoke-Setup` throws on Hub install failure), `Setup.cmd` (ignores exit code).
- **Decision**: `Write-SubStep`/`Complete-SubStep` with durations; `Resolve-SetupFailure` mapping known patterns to `Why`/`Next`; `Write-SetupSummary`; log under `logs/` with 5 kept; `Setup.cmd` returns the exit code.

### R1.3 Preflight output is not flushed — Verified (by design of R1.1)

- **Where**: `src/mcp_hub/preflight.py:75-79,107-114`.
- **Decision**: `print(..., flush=True)` before and after each runtime and child prepare step, with the "Windows may ask for permission" notice.

## 2. Install robustness and footprint (US3)

| ID | Status | Where | Finding | Decision |
|---|---|---|---|---|
| S1 | Verified | `scripts/hubctl.ps1:506,542`; `packaging/desktop/installer.iss:75` | `Start-Process -Wait` in PowerShell 5.1 waits for the whole process tree; the installer's `postinstall` entry (checked by default) launches the app, so Setup waits at step 2 until the user closes the app. | Run the installer with `/SILENT /SUPPRESSMSGBOXES /NORESTART` (the `skipifsilent` flag then skips the launch), `-Wait -PassThru`, check `ExitCode`, open the app at the end of Setup. |
| S2 | Needs verification | `scripts/setup.ps1:65` | `winget` is called without checking that it exists (missing on some Windows 10, LTSC, Server and Sandbox images). | `Get-Command winget`; stop with `Why`/`Next`. |
| S3 | Verified | `scripts/start.ps1:74` | `Get-FileHash` is used for the uv installer hash although `start.ps1:113` and `hubctl.ps1:511` already note it can be missing and use .NET hashing. | Reuse the .NET hashing helper. |
| S4 | Needs verification | `scripts/start.ps1:28-31` | Any uv on PATH wins over the pinned 0.12.3; an older uv may not read the lock. | Compare versions; use the pinned uv when older. |
| S5 | Needs verification | `scripts/setup.ps1:16,115`; `docs/manual-setup.md:28-34`; `packaging/desktop/installer.iss:165-166`; `scripts/hubctl.ps1:451` | Printed commands use `uv run` (uv is under `.tools/`, not on PATH) and `.\scripts\hubctl.ps1` (blocked by the default execution policy). | Print runnable commands. |
| S6 | Needs verification | `scripts/hubctl.ps1:437-445`; `src/mcp_hub/update_runner.py:54` | Without `.git` the release repository is unknown; app falls back to source before `.venv` exists; updates report `repo_missing`. | Tracked default release repository; clear message for ZIP installs. |
| S7 | Needs verification | `scripts/hubctl.ps1:459,494-495`; `scripts/start.ps1:73` | Downloads have no retry, no forced TLS 1.2, a slow visible progress bar; the GitHub 60/hour limit is reported as "private repository". | One `Invoke-Download` helper. |
| S8 | Needs verification | `src/mcp_hub/preflight.py:111-114` | winget installs run hidden up to 900 s with UAC and no progress; non-admin failures are silent. | Covered by R1.3 plus a skipped-children summary. |
| S9 | Verified | `pyproject.toml:24-32,47`; `scripts/start.ps1:108` | `uv sync --locked` installs the default `dev` group and Qt (`pyside6-fluent-widgets` pulls full PySide6) for end users. | `desktop` group; `dev` and `build` include it; end-user sync uses `--no-default-groups`. |
| S10 | Needs verification | `src/mcp_hub/update_runner.py:241`; `scripts/hubctl.ps1:145-156` | `Stop-VenvProcesses` stops every process whose command line contains `.venv`, likely including the updater itself. | Pass the updater PID to exclude. |
| S11 | Needs verification | `scripts/hubctl.ps1:403` | `CloseMainWindow()` fails when the app is hidden or in mini-bar mode. | Fall back to `Stop-Process`. |
| S12 | Needs verification | `scripts/hubctl.ps1:248,272-285` | `icacls` throws on exFAT/FAT or network shares. | Warn instead of abort. |

Checked and fine: the PyInstaller bundle includes locales, the VC++ runtime and version metadata (`scripts/build_desktop.py:118-149`); all `.ps1` files are ASCII; paths use `$PSScriptRoot` and `-LiteralPath`; nothing writes to Program Files.

Known limitation (non-goal): installer and executables are unsigned; SmartScreen, antivirus or AppLocker may warn or block.

## 3. Configuration provisioning (US2)

| File | Created today by | If missing |
|---|---|---|
| `config/private/mcps/<id>.json` | status app Config tab "Open" only (`src/mcp_hub/hub_settings.py:53-69`), disabled while the Hub is stopped (`src/mcp_hub/desktop/config_page.py:97`) | Hub reads the example; child falls back to its own files |
| `config/private/projects.json` | user by hand | silently `{}`; playbooks refuse with "Project alias is not registered" / "has no log targets" |
| `config/private/agents.json` | user by hand | every role unconfigured; jobs fail with "Agent is not configured" |
| source child `config/private/projects.json` | user by hand (`scripts/setup.ps1:19` refers to it) | silently `{}` |
| `config/private/service.json`, connection file, `plans.json`, `tool_pins.json`, `jobs.sqlite3` | Hub at runtime | — |

Gaps:

- `scripts/private_config.py:77-79` fails with "No private config for server" instead of creating the file; `hubctl install` (`scripts/hubctl.ps1:242-250`) creates only the empty folder.
- `config/mcps/mcp-sqlserver.example.json:12-24` lacks keys the child reads: `connect_timeout`, `query_timeout`, `lock_timeout_ms`, `masked_column_patterns`, `context_directory`.
- `config/agents.example.json` lacks `base_url` (read at `src/mcp_hub/agents/config.py:72`) and does not list valid providers (`agents/config.py:13`).
- pr-companion: `scripts/setup.ps1:17` and `docs/parent-child-architecture.md:70` ask for `BITBUCKET_REPOSITORY`; the child's requirements declare `bitbucket.workspace`.
- Jira has no `config_status` tool, so the Config tab always shows "Missing" (`src/mcp_hub/dashboard/settings_api.py:40`).
- Docs contradict the code: `docs/manual-setup.md:99,109` ("never generated automatically"), `docs/child-mcp-compatibility.md:58`, `docs/adding-a-child-mcp.md:21` (`<SET_BY_USER>` vs. guidance to avoid it).

**Decision**: one leaf module (`src/mcp_hub/private_templates.py`) owning the template manifest and a create-only copy (`O_CREAT | O_EXCL`), used by `scripts/private_config.py init` and by `hub_settings`. Hub-side files only, plus the source child's `projects.json`.
**Rationale**: user decision "one place to fill"; child-local files take priority (`docs/child-mcp-compatibility.md:38`), so empty child-local files would shadow Hub values.
**Alternatives**: also create child `.env`/`dbconfig.json` (rejected by the user); merge new template keys into existing files (rejected: requires reading secret-bearing files; `private_config.py keys` reports missing keys instead).

## 4. Job approvals (US4)

| ID | Status | Where | Finding | Decision |
|---|---|---|---|---|
| B1 | Verified | `src/mcp_hub/jobs/approvals.py:147-148`; `jobs/runner.py:92,403`; `jobs/tools.py:36` | The one-time code is stored only in `_approval_codes`; no tool, route or UI returns it, so `hub__approve_job` can never succeed. | Delete the tool, code generation, memory map, `approve_pending_call(code)` and `approval.code_issued`; write `code_hash=''`. |
| B2 | Verified | `jobs/approvals.py:46-55`; `jobs/runner.py:388-394` | If the waiting specialist was cancelled at the job deadline while the job task still summarizes, an admin approval sets the job to `running` and returns `True`, but neither branch runs the write; `_finish_job` then settles it. | Refuse approval when the task is alive and no waiter exists. |
| B3 | Verified | `jobs/approvals.py:34-38`; `jobs/store.py:437-456`; `jobs/runner.py:388-389` | Rejection settles the job to `partial` but does not cancel the task; other specialists keep calling; `_finish_job` overwrites the summary unconditionally. | Cancel the task after rejection; save the summary only for `running`/`awaiting_approval`. |
| B4 | Needs verification | `jobs/approvals.py:156-162` | `_wait_without_slot` releases the job's shared slot while sibling specialists run, exceeding `max_active`; the wait has no timeout after the approval expires. | Keep the slot; bounded `wait_for` by the approval TTL. |
| B5 | Verified | `jobs/runner.py:326-329` | `_fail_job` settles only `running` jobs. | Also settle `awaiting_approval`. |

Also reported (low): check-then-act races in `_start_if_queued`, `cancel_job`, `provide_input` (`jobs/runner.py:190-200,267-270,320-324`); lost updates between concurrent settings toggles (`src/mcp_hub/hub_settings.py:45-50,76-90`). Track as follow-ups unless a test shows user impact.

Checked and sound: SQLite uses WAL with an RLock and `asyncio.to_thread`; codes were 192-bit, hashed and compared with `hmac.compare_digest`; approved writes cannot run twice; every `/dashboard` route requires the admin token; LLM providers have timeouts and retries.

## 5. Redaction and plan policy (US5)

| ID | Status | Where | Finding | Decision |
|---|---|---|---|---|
| B6 | Verified | `src/mcp_hub/results/shape.py:93-105` | Only `TextContent` is redacted; `structuredContent` and embedded resources reach the client and the cache. | Redact them too. |
| B7 | Verified | `src/mcp_hub/server.py:357-358`; `results/runtime.py:23-41` | Direct `hub__get_full_result` needs no plan (inside `hub__batch` it does); the store is shared across clients; errors are audited as `tool.call.succeeded`. | Same plan rule as batch; audit failures as failed. |
| B8 | Needs verification | `server.py:379-385`; `batch.py:187-200` | `policy.check` → await → `policy.record` with no reservation: concurrent identical calls both pass; cancelled/timed-out batch items are not recorded. | Reserve before the call; record in `finally`. |
| B9 | Needs verification | `planning/hub_plan.py:239` | `self.routes[name]` after the child call can raise `KeyError` after a route rebuild. | `.get` with fallback. |
| B10 | Needs verification | `planning/policy.py:581` | The playbook limit check only applies to numbers. | Coerce numeric strings. |
| B11 | Needs verification | `batch.py:141-144` | Any exception is reported as "Timed out" and not audited. | Report error type; audit. |
| B12 | Needs verification | `child_lifecycle.py:77-90`; `server.py:511` | Config is swapped up to 2 s before routes are rebuilt. | Rebuild before swap, or `.get`. |
| B13 | Needs verification | `results/full_results.py:44` | `maxEntries=0` raises `StopIteration`. | Guard. |

Also reported: the Hub-initiated `jira__sync_ticket` bypasses `plan.writes` (`planning/workflow_runtime.py:236-244`) — intentional per the never-synced-ticket rule in `docs/client-rules.md`; per-plan `seen` keys are unbounded and not persisted (`planning/policy.py:127,133`); confirm tokens are pruned only on issue (`planning/confirm.py:131`). Not in scope.

## 6. Event loop and performance (US6)

| ID | Status | Where | Finding | Decision |
|---|---|---|---|---|
| P1 | Verified | `server.py:358`; `results/full_results.py:127,157,222` | `_get_full_result` runs synchronously on the loop, including a client regex over up to 32 MB. | `asyncio.to_thread`; bound regex length (`results.fullResultMaxRegexChars`). Catastrophic backtracking cannot be fully prevented with stdlib `re`; mark with a `ponytail:` comment. |
| P2 | Needs verification | `batch.py:238,249` | Items whose condensing gave up are condensed again synchronously. | Skip; offload the rest. |
| P3 | Needs verification | `server.py:513-515`; `audit.py:50-55`; `results/cache.py:80,117,144`; `planning/workflow_scope.py:184,209` | Redaction, `model_dump_json`, deep copies and `json.loads` of large results run on the loop; the secret list is sorted per call. | One `to_thread` step above the existing 100 000-char threshold (`results/runtime.py:71`); sort once. |
| P4 | Needs verification | `planning/workflow_runtime.py:210`; `planning/hub_plan.py:122-139` | Every workflow call snapshots all plans and queues a file write; `OSError` swallowed. | Dirty flag + one debounced writer; audit failures. |
| P5 | Needs verification | `preflight.py:75-79`; `update_runner.py:22-24` | On Windows, `subprocess.run(timeout=…)` calls `communicate()` without a timeout after killing only the direct child; grandchildren keep pipes open. | Kill the tree (`taskkill /T /F`) before reading. |
| P6 | Needs verification | `agents/specialists.py:120-128,294-313`; `jobs/investigation.py:206,209` | Specialist input minimization parses and redacts the full text, then truncates. | Truncate first (as `results/shape.py:90` does); offload. |
| P7 | Needs verification | `jobs/store.py:255-266` | Each detail page decrypts the whole blob under the store lock. | Cache the last decrypted blob (one entry). |
| P8 | Needs verification | `jobs/store.py:85,205,214,512` | Queue capacity fetches all IDs; no indexes on `state`, `created_at`, `expires_at`. | `COUNT(*)`; indexes. |
| P9 | Needs verification | `bitnet/sidecar.py:38,140` | `stop()` during start can orphan `llama-server`; `bitnet.log` grows without bound. | Kill after spawn on cancel; size-bounded log. |

## 7. Ponytail cleanup (US7)

High-confidence items only:

- Dead: `src/mcp_hub/desktop/hub_api.py:136` `read_pending_approvals`; `desktop/theme.py:75` `BUTTON_RADIUS`; `bitnet/installer.py:41` `STEPS`.
- Test-only: `planning/policy.py:265` `PlanBook.save_snapshot`; `child_requirements.py:131` `missing_keys`; `bitnet/processing.py:24` `subscriber_count`; `audit_events.py:19` `ALL` (check `scripts/check_docs.py` first).
- `jobs/timeutil.py` (12 lines) → inline `datetime.now(UTC)`.
- `jobs/policy.py:21` `SideEffectPolicy` (stateless, injected via `JobRunner(policy=…)`) → module functions.
- Duplicate ISO parsers `planning/merge.py:35-48`, `planning/workflow_scope.py:17-24` → one helper in `textnorm.py` (desktop keeps its own copy because of the import boundary).
- `results/cache.py:22-23` duplicate defaults of `CacheSettings`.
- `hub_settings.py:103` JSON round-trip → `copy.deepcopy`; `hub_settings.py:93` `set_activity_ui` wrapper → `set_extension`.

Considered and rejected: turning rarely tuned settings into constants (judgment call, touches docs widely); removing single-implementation Protocols in `extensions.py` (deliberate core/extension boundary); flattening runtime mixins (no saving); replacing `ResultCache`/`FullResultStore` with `functools.lru_cache` (they also bound bytes and coalesce in-flight calls).

## 8. Spec and docs drift (US8)

| Spec | Result | Gap |
|---|---|---|
| 001 | drift (minor) | T106 test-file rename not done — not worth doing; T087/T088 are manual checks. |
| 002 | converged | — |
| 003 | drift | Spec says five playbooks; there are seven. T010 open (live smoke). |
| 004 | converged | — |
| 005 | converged | Implementation lives in the Jira child. |
| 006 | converged | — |
| 007 | drift | FR-001/T002 say `source__callers` is exposed; commit `0794bc8` withdrew it. Code keeps two intentional references (`planning/workflow_definition.py:44`, `planning/workflow_scope.py:167`). |
| 008 | mostly converged | `config.py:535-538` keeps the hardcoded child-ID checks as a marked legacy fallback. |
| 009 | code converged, docs drift | OpenCode missing from `docs/architecture.md:68`, `docs/settings.md:63`, `docs/operations/shared-agent-hub.md:32,156`, `docs/bitnet.md:7`; no `base_url` example; status still Draft; fewer artifacts than 001–008. |
