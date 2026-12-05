# Shared Agent Hub operations

This is the operator process for one Windows user running a single Hub for several local AI clients. The shared Windows Task Scheduler service and winget runtime install are Windows-only (on POSIX, investigation job blobs fall back to a user-only `0600` Fernet key); see the [support matrix](../packaging-and-qc.md#support-matrix). The source reader used by investigations is the sibling repository `mcp-read-source`.

## 1. Prepare the repositories

Keep the Hub and child repositories as siblings:

```text
<parent>/
  batonworks/
  mcp-server-logs/
  mcp-jira-sync/
  mcp-pr-companion/
  mcp-read-source/
  mcp-sqlserver/
```

Use [the default setup steps](../manual-setup.md#default-setup) for the logs, Jira, PR, and SQL Server children. The source child requires Python 3.12 and uses the Hub's locked Python environment when launched by the Hub. Prepare its standalone environment with `uv sync --locked` only if using it outside the Hub.

## 2. Configure projects and agents

Copy examples into ignored private files, then edit locally. Never paste keys or local roots into chat.

```powershell
New-Item -ItemType Directory -Force config/private, config/private/mcps, ../mcp-read-source/config/private | Out-Null
Copy-Item config/agents.example.json config/private/agents.json
Copy-Item config/projects.example.json config/private/projects.json
Copy-Item ../mcp-read-source/config/projects.example.json ../mcp-read-source/config/private/projects.json
```

- In the Hub's `config/private/agents.json`, set a provider (`openai`, `gemini`, `anthropic`, or `opencode`), model, and API key independently for each agent: `planner`, `ticket`, `source`, `data`, `runtime`, `pr`, `analyst`, `test`, and `code-reviewer`; the `writer` takes a `runner` (`claude-code` or `codex`) instead of a provider (the old names `coordinator`, `logs`, `sql` and `jira` are still read as `analyst`, `runtime`, `data` and `ticket`). An investigation job needs `planner`, `runtime`, `source` and `analyst`, plus `ticket`, `pr` or `data` when the Planner adds them; `review-pr` needs `planner`, `pr`, `code-reviewer` and `analyst`; `ticket-to-pr` needs `planner`, `ticket`, `source`, `analyst`, `test`, `writer` and `code-reviewer` (plus `data` when the Planner adds it), and the code reviewer's model must differ from the writer's. There is no offline fallback: without a configured model an investigation cannot run. Pairing strong reasoning models on `planner` and `analyst` with fast, lower-cost models on the readers keeps triage thorough and responsive. The key is read only inside the Hub process. The optional `base_url` applies only to `opencode`: leave it empty for the default `https://opencode.ai/zen/v1`, or set an `https` address (plain `http` only for a loopback host such as `127.0.0.1`) with no credentials in it. Check readiness with `uv run python scripts/private_config.py agent-status`.
- Optionally copy `config/client_profiles.example.json` to `config/private/client_profiles.json` to customize per-client execution modes and model choices for direct `hub__plan` sessions ([usage-policy.md](../usage-policy.md#session-execution-confirmation)). Verify the active profiles with `uv run python scripts/private_config.py client-status`.
- In the Hub's `config/private/projects.json`, register each project alias as a JSON object with optional `default_env`, `allowed_envs` (`dev`, `stg`, `prod`), optional `logs`/`sql` targets per environment, and, to let `ticket-to-pr` change that project's code, `repo`, `base_branch`, `test_command` and `lint_command` ([Change code from a ticket](#change-code-from-a-ticket); see `config/projects.full.example.json` and [config/README.md](../../config/README.md)). Run `uv run python scripts/private_config.py project-status` to validate the aliases and environments.
- In the source child's `config/private/projects.json`, map the same alias to a local repository root string. The source child reads the root mapping; the Hub's project config contains the alias, environment choices, log/SQL targets, and, only for a project set up for code changes, its `repo` path and commands, which never leave that private file.
- Copy and fill the private MCP configs for logs/Jira/PR/SQL Server as described in their contracts under `contracts/`. Their existing local fallbacks still work.

The examples start with empty `projects` maps so a copied file is valid before the user adds a repo. For a full Hub `config/private/projects.json` entry (with `default_env`, `allowed_envs`, `logs`, `sql`, and the code-change keys), see [config/projects.full.example.json](../../config/projects.full.example.json).

`logs` is optional. Per allowed environment it names the OpenObserve `organization` and `stream` where the project's logs live, and the request-ID field (`rcid_field`, default `rcid`). The log playbooks (`rcid-bug`, `service-errors`, `jira-ticket-bug`) need it: `hub__plan` returns these targets to the agent, so the agent never has to discover them, and refuses a log playbook for an environment without them ([usage-policy.md](../usage-policy.md#playbooks)). Optional `sql` entries give `default_database` and `databases` hints through `hub__plan` and `hub__list_projects`. `project-status` lists which environments have `logs` and `sql` entries, never the values.

Source child `config/private/projects.json`:

```json
{"version":1,"projects":{"app":"<LOCAL_REPOSITORY_ROOT>"}}
```

Start/restart the Hub after configuration changes. On startup the entire configuration is validated; a failure appears in `config.load.failed` in the Hub log. Do not edit the generated `config/private/service.json` by hand.

## 3. Install and operate the service

Run from the Hub repository in a normal, non-administrator PowerShell session:

```powershell
.\scripts\batonctl.ps1 install
.\scripts\batonctl.ps1 status
```

`install` registers a per-user Task Scheduler job at logon and starts the Hub. A Hub that is already running is stopped first, because the running service locks `.venv\Scripts\batonworks-service.exe` and the environment sync may need to replace it. If another account can write to the checkout, it first restricts the checkout to you, SYSTEM, and Administrators, and it warns when the parent folder holding the child repositories is writable by others (see [security-and-logging.md](../security-and-logging.md)). The server listens only on `127.0.0.1:8765`. Use these commands for recovery and change activation:

```powershell
.\scripts\batonctl.ps1 status
.\scripts\batonctl.ps1 start
.\scripts\batonctl.ps1 restart
.\scripts\batonctl.ps1 stop
```

`batonctl migrate` is the machine side of the move from the old name (mcp-hub): it stops the old Hub through its own shutdown request and the old status app, prepares the environment when it is missing or stale, runs `python -m batonworks.ops.migrate` (data folders and AI client settings, with backups), moves the sign-in task to its new name, and prints the GitHub rename step. Setup runs it as step 1 and it is safe to run again ([Moving from mcp-hub](../manual-setup.md#moving-from-mcp-hub)).

The per-user scheduled task `batonworks` runs the prepared environment through `pythonw.exe`, which starts the `batonworks-service.exe` process without a console. The Hub opens no window and stays in the background when a PowerShell or Windows Terminal window closes. The task is allowed to start and continue on battery. Run `batonctl install` again after changing the Python version or task setup.

The desktop status app is a separate product with its own installer and its own sign-in entry (see [desktop-app.md](../desktop-app.md)); `batonctl app` opens the installed app, or the source copy when none is installed, and then says where to download the installer; `batonctl app -Install` downloads the latest release, checks its SHA-256, and runs its setup. Routine updates are available in the app; `batonctl update` is the background coordinator it uses to check, update, or retry enabled child repositories and the Hub. `install` removes the `batonworks-status` logon task that older versions registered for it. To stop the Hub starting at logon, use Settings → Hub in the app, or `batonctl autostart -Target hub -State off` (`batonctl autostart` prints the state). This disables only the task's logon trigger, so `batonctl start` keeps working, and `batonctl install` keeps the choice. A copy of the app run from source keeps Qt libraries in `.venv` open, so `start`, `restart`, and `install` close it before syncing the environment and reopen it once the Hub is healthy; the installed app is never stopped. When an AI client's bridge keeps `.venv\Scripts\batonworks-bridge.exe` open and the sync cannot replace it, the Hub still starts with the current environment and `batonctl` warns; close the AI clients and run `batonctl restart` to finish the sync.

### Pre-start checks

`install`, `start`, and `restart` run the same preparation before starting the task, so one command is enough on a fresh machine:

1. Bootstrap uv and Python into the repository if they are missing, then sync the locked Hub environment (`uv sync --locked`).
2. Run `python -m batonworks.ops.preflight --install`. For each enabled child with a `prepare` block in `config/hub.example.json`, it checks the declared runtime and version (for example Node.js 22+ for `mcp-server-logs`, Node.js 20.12+ for `mcp-pr-companion`, .NET 10 SDK for `mcp-sqlserver`). A missing or outdated runtime is installed or upgraded with winget; Windows may show a UAC prompt. It then runs the child's own dependency step (`node start.mjs --preflight`, `node bin/cli.js prepare`, `scripts/prepare.ps1`) in the child repository.
3. Start the task, wait for `/health`, and print the status.

A child that still fails is reported (`preflight.check` in the Hub log) and the Hub starts with the remaining children. Child output is not printed; run the reported command in the child repository for details. `batonctl preflight` checks the runtimes only, without installing or starting anything, and exits non-zero when a requirement is not met:

```powershell
.\scripts\batonctl.ps1 preflight
```

The Hub service merges new `PATH` entries from the registry when it starts, so a runtime installed by winget is found without signing out.

The Hub serves no browser interface. Use the desktop Status app for live service, child, AI client, settings, and update state. The local HTTP API remains available to that app; its control actions use the same authenticated shutdown flow. The Hub gives active HTTP requests up to 20 seconds to drain, then cancels them and closes the flow engine, the job tools and the child MCP connections before the scheduled task exits. `batonctl` waits up to 45 seconds for a clean stop. If the task is running but `/health` is unavailable, `batonctl stop` reports the condition rather than force-killing the task.

### Fast mode and activity tracking

By default the Hub starts in **fast mode**: a tool call goes route, audit log, child, with no activity tracking, no client tracking, and no database write.

Activity tracking is an extension chosen at start. `batonctl start -Ui`, `restart -Ui`, and `install -Ui` write `config/private/launch.json` (`{"extensions": ["activity-ui"]}`, no secrets) just before starting the task; the service reads and deletes it at start. The next start without `-Ui`, including the logon-triggered one, uses the saved mode again; without `-Ui` the commands also remove a leftover file.

To keep activity tracking on for every start, turn on **Track AI clients** in the desktop app (Settings → Hub). It saves `"extensions": ["activity-ui"]` at the top level of `config/private/hub.json`, and the service starts the union of that list and `launch.json`. Turning it off removes the key. Either change applies at the next start; the app offers a restart. `batonctl status` prints the current mode.

With activity tracking on, the desktop app shows connected clients and child usage. The tracking extension stores only metadata retained for 30 days; it does not include tool arguments or results. The desktop app receives live events over Server-Sent Events. A background batch writer stores each finished call as one row (up to 50 rows or 1 second per write), so the call path never touches the database. Calls still running when the Hub stops are stored as interrupted.

### Connected AI clients

This panel, the desktop app's AI clients card, and the `Clients:` line of `batonctl status` need the activity UI (Track AI clients, or `-Ui`); in fast mode the Hub does not track clients.

The desktop app's **Connected AI clients** card and `batonctl status` (`Clients:` line) show which AI clients use the shared Hub. MCP clients are stateless, so the Hub uses three signals, grouped by client name:

- **Live, stdio bridge:** each `start.ps1 -Bridge` process holds a `subscriptions/listen` stream open while it runs and reopens it within 5 seconds after a Hub restart. The client appears on connect and leaves when its bridge exits. A Hub in fast mode does not serve this stream; the bridge then stops holding it until the bridge restarts. The bridge sets no read timeout of its own, so a child call can run for the child's full `timeoutSeconds`.
- **Live, 2025-era HTTP session:** listed until the client deletes the session or it has been idle for 30 minutes.
- **Recently active:** any other authenticated request, such as a stateless direct-HTTP client, lists its client for 30 minutes after the last request. A closed bridge or session also stays in this state for 30 minutes.

Only client names and times are kept, in memory. Session IDs and tokens are never shown. A client configured with the legacy per-client launcher (`start.ps1` without `-Bridge`) runs its own Hub, so the shared service cannot see it.

### Slow children and tool definition changes

The service starts serving after `children.startupWaitSeconds` (default 10) even if a child has not answered; that child's tools appear when it connects, and clients are told about the new tool list.

The Hub pins each child tool definition in `config/private/tool_pins.json` (hashes only). When a definition changes, the Hub writes `tool.definition.changed` to the audit log and lists the tool under `tool_pins` in `hub__status` while it differs; in `warn` mode the tool keeps running, and in `enforce` mode it is omitted from routing until accepted. To accept legitimate changes after updating a child MCP, run `batonctl pins` (optionally with `-ServerId <server-id>`) or call `POST /dashboard/api/security/pins/accept` with the admin token. Hidden Unicode or an over-long description writes `tool.description.suspicious` (hidden Unicode also blocks routing in `enforce` mode). A corrupt or unreadable pin file is treated as empty, so every tool is pinned again at the next start without a warning.

## 4. Connect each AI client

Each client still has exactly one entry named `batonworks`:

- Prefer authenticated Streamable HTTP for clients that can run a local dynamic-header helper. The endpoint is `http://127.0.0.1:8765/mcp`; the helper is `scripts/http_headers.ps1`. Current Codex and Claude Code guides include this configuration.
- Use the stdio bridge for clients that cannot safely supply the bearer header. It starts with `scripts/start.ps1 -Bridge -ClientName "<AI_CLIENT>"` and forwards MCP protocol messages to the shared Hub. It reads the bearer token in process and labels calls in activity tracking. HTTP clients are labeled from MCP `clientInfo`.
- The original `scripts/start.ps1` without `-Bridge` still launches an isolated stdio Hub for development or a temporary compatibility fallback. It does not share jobs with the service.

Follow [connecting-a-client.md](../connecting-a-client.md) and that client's guide. The setup agent must ask before editing a user-level client config and before removing an old direct child entry. Replace only child server entries that point to the Hub's child repos (logs, Jira, PR, source, SQL Server), then install/refresh the Hub rule and `/batonworks` command. This repository change does not modify any AI client settings.

## 5. Run and inspect an issue job

Start with `hub__list_projects`, which returns aliases and allowed environments but no local roots. `hub__submit_issue(project, question, env?, issue_key?, rcid?, since?, until?)` starts a run of the `investigate` pipeline and returns its `job_id` (the run ID, `run_...`) immediately, or an error when `jobs.maxActive` investigations (default 2) are already working (`The investigation queue is full: ...`; there is no queue, so try again after one finishes or is cancelled). If both `env` and the project's default are absent, the job waits in `awaiting_input`; provide a valid environment with `hub__provide_job_input`. The Planner chooses the optional readers (Jira ticket, pull request, SQL data) from the request; the logs (`runtime`) and source readers always run, and the Analyst writes the report. Each reader sees only the read-only child tools of its family and the cache-sync tools described in [section 6](#6-approve-a-pending-write); export and other write tools are not offered. Direct child tools remain available beside the job tools.

Inspect the job from any connected client with `hub__get_job(job_id)`: its state (`queued` while it is planned, `running`, `awaiting_input`, `completed`, `partial`, `failed`, `cancelled`), summary, evidence references and metadata timeline. State and evidence are shared because all clients use the same Hub process and per-user SQLite database. `hub__get_job_detail` loads bounded pages of the encrypted full tool output only when requested. A job an earlier version stored under its own ID (not `run_...`) can still be read and cancelled, and is never run again; at start, the old queued and awaiting-input ones end as failed.

Limits are the budget of the pipeline (`pipelines/investigate.json`): two active jobs (`jobs.maxActive`), no queue, a 15-minute investigation window per job, 30 child-tool calls per job, and 8 model rounds per agent. A job that waits for input holds no active slot. A failed tool call is reported to the reader, which continues, and an agent that fails is run once more. At the 15-minute limit, the readers still working stop, the Analyst gets up to 90 seconds (`jobs.coordinatorSeconds`) to write the report from the evidence already collected, and the job ends `partial`. An agent with no configured model ends the job as failed with a summary that names it; the Hub does not guess a missing environment, alias, or source.

### Change code from a ticket

`/batonworks implement ticket AB-123` (or the "Implement it" choice after an analysis) runs `ticket-to-pr`: it reads the ticket and the code, writes a plan, and, after you approve it, writes the tests first, changes the code in an isolated git worktree, and pushes a branch with a pull request link. Nothing is merged. The stages are in [the write path](../agents-and-pipelines.md#the-write-path).

Set up a project once:

1. In the Hub's `config/private/projects.json`, give the project's entry `repo` (the local path of its git repository, which needs a remote named `origin` that you can push to with your own git credentials), `test_command`, and optionally `base_branch` (default `main`) and `lint_command`. Without `repo` and `test_command` the run stops with an explanation; the keys are never asked in chat.
2. In `config/private/agents.json`, configure `test` and `code-reviewer` like the other agents, and give `writer` a `runner` (`claude-code` or `codex`) whose CLI is on `PATH`. The code reviewer's model must differ from the writer's.
3. Restart the Hub.

A run stops at two gates, **plan** and **diff**, and only you can open them. In batonworks Status, the **Waiting for you** card lists the run: **Review** shows the text a page at a time, then Approve or Reject. From a terminal, `baton status` lists the waiting runs, and `baton approve <run_id> plan|diff` (or `baton reject ...`) shows the whole text and asks `y/N`. No AI client can approve, and its saying so is not approval. A gate nobody decides expires after `flow.gateWaitMinutes` (30). After you approve the diff, the branch `baton/<issue key>` is pushed and `flow__status` shows `pr_link`. A rejected or expired diff keeps the worktree under `.batonworks/worktrees/<run_id>` until `baton worktree remove <run_id>`.

## 6. Approve a pending write

Agents create no new pending writes. A reader may use only the cache-sync tools in `CACHE_SYNC_TOOLS` (`core/tool_meta.py`: `jira__sync_ticket`, `pr__get_pr_context_pack`, `pr__search_pr_files`, `pr__get_pr_file_changes`, `pr__get_pr_file_context`, `pr__get_pr_comments`, `pr__get_pr_comment`), which only refresh the encrypted local cache and never write to Jira or Bitbucket. A forced re-download (`force` for `jira__sync_ticket`, `refresh` for `pr__get_pr_context_pack`) is refused before it reaches the hub; bulk sync, freshness probes, exports and anything that posts are never offered.

A write that an earlier version left in `awaiting_approval` can still be listed, approved or rejected. The browser job review and approval interface has been removed. An operator can inspect and approve or reject waiting writes through the admin-authenticated local channel — in **batonworks Status** or from PowerShell with `batonctl approvals` (list) and `batonctl approvals -JobId <id> -Action approve|reject`. The MCP client token receives `403` on the admin approval routes, so an AI client cannot self-approve. Each write waits for its own approval, which works once. The Hub exposes no MCP tool to approve. The user must explicitly choose to approve; an agent saying “approved” is not enough.

Cache updates a reader makes as part of a run do not prompt. Direct child calls keep their current behavior and must follow their child contract. If the service restarts while an investigation is running, the run ends as failed and asks what next; model work is not replayed. A pending approval has no code to lose: it is stored with the job, so it survives a restart. A job still waiting for approval remains pending until the job window (15 minutes by default) after it was created, then becomes `partial` with event `approval.expired` (at start for older ones) and its write is not run. Approving it in time runs only its exact saved operation once and returns a partial job because the broader investigation does not resume.

## 7. Retention and support

SQLite job records, events, pending actions, summaries, tool results, and daily child-call history are removed after 30 days. Sensitive blobs are protected at rest with Windows user-scope DPAPI on Windows (or a user-only `0600` Fernet key on POSIX). Bounded `hub__plan` metadata (never raw tool results or secrets) is persisted to `config/private/plans.json` with a 2-hour TTL across restarts. Toggling a child MCP on or off via the local settings API reloads that child live without restarting the Hub. Hub audit logs remain metadata-only and are in `logs/batonworks.jsonl`.

| Symptom | Check |
|---|---|
| Desktop update reports a failed component | In batonworks Status, read the component status and choose **Retry**. A repository with local edits or diverged history is skipped safely and needs its local Git state resolved before retry. |
| Service task runs but health is unavailable | `batonctl status`; inspect the redacted `config.load.failed` or child connection event in `logs/batonworks.jsonl`; a crash traceback is in `logs/batonworks-service.err`; run `uv run python scripts/smoke.py` |
| A child shows `reconnecting` or calls return `ChildUnavailable` | The child failed its last attempt or its session ended; the Hub retries it every 1 s up to 60 s. Find `server.disconnected`, `server.connect.failed`, or `server.reconnect.failed` for that `server` in `logs/batonworks.jsonl` (`error_type`, `retry_in_seconds`); the user can read the child's own output in `logs/children/<server-id>.log` (agents must not print it). A child that times out on first start (`error_type=TimeoutError`) may need a larger `connectTimeoutSeconds`. |
| A child keeps failing with `Connection closed` right after a `git pull` | A new dependency may not be installed yet. The sign-in task and a crash restart sync the environment by themselves when `uv.lock` changed; to do it now run `batonctl restart`. If `logs/batonworks-service.err` says `the environment sync did not finish`, close the AI clients (they hold files in `.venv`) and run `batonctl restart` again. |
| A child stays `connecting` at start | Its first attempt is still running; startup waits at most its `connectTimeoutSeconds` (default 120). |
| HTTP client gets 401 | Restart after installing the service so `service.json` exists; reconnect so the client header helper runs again |
| Source alias is unknown | Check `project-status`, then check the matching alias in the source child's private project config and restart |
| Agent shows unconfigured | Check `agent-status`; edit the provider/model/key in private `agents.json`, then restart |
| Agent shows "Provider package not installed" | The provider's SDK (`openai` for both `openai` and `opencode`, `anthropic`, or `google-genai`) is missing from the Hub environment; run `batonctl start` to resync the locked environment |
| Job store encryption fails or cannot decrypt | On Windows, `jobs.sqlite3` uses per-user DPAPI; on POSIX, it uses a user-only `0600` Fernet key (`config/private/job_store.key`). A database copied from another user account cannot be decrypted there. Direct child tools still work |
| Write waits unexpectedly | Only a write that an earlier version left can wait: agents create none, and a forced re-download is refused before it reaches the hub. List it with `batonctl approvals` |
| `ticket-to-pr` says the project is not set up for code changes | Add `repo` and `test_command` for the alias in `config/private/projects.json` and restart ([project keys](../agents-and-pipelines.md#project-keys-for-code-changes)) |
| A write run waits and does nothing | It waits at a gate. `baton status` lists it; decide in batonworks Status or with `baton approve <run_id> plan\|diff`. An undecided gate expires after `flow.gateWaitMinutes` |
| Submitting a job says the queue is full | `jobs.maxActive` investigations (default 2) are already working and there is no queue; wait for one to finish, cancel one with `hub__cancel_job`, or raise `jobs.maxActive` ([settings.md](../settings.md)) |

Do not share private configuration files, job databases, or full tool results in issue reports. Report request IDs and redacted error metadata only.
