# batonworks

Use your AI client to review tickets, investigate bugs, review pull requests, inspect SQL Server data, and find code through one MCP connection. batonworks connects the client to your Jira, logs, Bitbucket, SQL Server, and registered source repositories.

**Agents: read [AGENTS.md](AGENTS.md) before working in this repository.**

**Former name: mcp-hub.** The package, service, status app, and environment variables are named batonworks since 2026-12-05 (the tool prefix `hub__` is unchanged). To move an older installation, see the [rename record](docs/history/2026-12-05-rename-from-mcp-hub.md).

## Get started

1. Clone this repository, then double-click **Setup.cmd** on Windows. Setup installs the Hub, its default child tools and the **batonworks Status** app. It copies a connection prompt for your AI client. Setup prints each step with its usual duration, shows the output of long installs as it arrives (it warns when your copy has no `.git` folder, because Hub updates need a Git clone), and ends with a summary table and a numbered "What to do now" list. If a step fails it says why and what to do next; the full output is in `logs/setup-<time>.log` (the five newest are kept). Its exit code is `1` when a step failed.
2. Configure your accounts yourself in the private config files that Setup lists at the end (it creates them from their templates and never overwrites one). Register your source project aliases and, for log investigations, their environments and log targets. See [configuration after setup](docs/manual-setup.md#fill-in-each-childs-accounts) and [project setup](docs/operations/shared-agent-hub.md#2-configure-projects-and-agents). Do not paste credentials into chat.
3. Paste the copied connection prompt into your AI client and follow its instructions. For another client, follow [connect an AI client](docs/connecting-a-client.md).
4. Open **batonworks Status** from the Start Menu. Start the Hub if stopped. Reload the MCP connection in your client after a Hub restart.

For macOS, Linux or manual setup, see [manual setup](docs/manual-setup.md).

## Use it in your AI client

Write **Use batonworks** followed by your request. With the default settings, the AI asks which playbook to use before starting each new task. Choose one, provide any missing details, and let it follow the steps.

| You want to | Choose | What to provide |
|---|---|---|
| Explain a failed request | `rcid-bug` | Project alias, environment, rcid/request ID and time window |
| Investigate a Jira bug | `jira-ticket-bug` | Project alias, environment and issue key or URL; confirm the log time when needed |
| Review a ticket before implementation | `ticket-review` | Issue key; confirm BE/database/optional FE source aliases, related tickets and the target and baseline environments; answer or skip the findings before the report |
| Investigate a service's errors | `service-errors` | Project alias, environment, service and time window |
| Review a Bitbucket PR | `pr-review` | PR URL, or choose a PR from the local list; optionally the ticket key and the project alias to check the ticket and callers |
| Find or understand code | `source-search` | Registered project alias and search text or symbol name, or a relative file path |
| Review local git changes / new feature | `change-review` | Registered BE/DB/optional FE source aliases, relative `changed_paths`, and optional Jira `issue_key` |

Use your configured project aliases in the examples below. Specify a timezone for log times. If you omit the time window, the AI asks rather than guessing.

### Ask for a ticket analysis

```text
/batonworks read ticket AB-123 and analyze it for me
```

Or `baton "read ticket AB-123 and analyze it for me"` in a terminal. A team of agents reads the ticket and the code, compares them, and writes a report in your own format (`kb/standards/ticket-analysis.md`), citing evidence. It then asks what you want to do next. A read-only run needs no approval; it asks only for what it cannot find (project, environment, log time). See [agents and pipelines](docs/agents-and-pipelines.md); each agent needs a model in `config/private/agents.json`.

`/batonworks` routes by what you give it, with one owner for each intent (the table in the [client rules](docs/client-rules.md)): a request ID, a service name, a Jira bug, a ticket review, a code search, git changes or a pull request (`/batonworks review <PR_URL>`) run the playbook of that name, as in the table above. An open question and a ticket to analyze or implement run a flow, when its agents have models in `config/private/agents.json`; the Hub does not offer a flow that is not ready, and when `review-pr` is ready the AI asks once whether to use it instead of the playbook. In a flow, the Planner picks the `investigate`, `analyze-ticket` or `review-pr` pipeline and the report follows `kb/standards/investigation.md`, `ticket-analysis.md` or `pr-review.md`. The `hub__submit_issue` tool starts the same `investigate` pipeline. Neither posts anything to Jira or Bitbucket.

### Implement a ticket

`/batonworks implement ticket AB-123` (or the "Implement it" choice after an analysis) runs the `ticket-to-pr` pipeline. It writes a plan and stops at the first of two gates. You read and approve the plan in batonworks Status or with `baton approve <run_id> plan`. It then writes the tests first and changes the code in an isolated git worktree, and stops at the second gate with the diff. After you approve it, it pushes a branch and shows a pull request link; it never merges. No AI client can approve a gate. The project needs `repo` and `test_command` in `config/private/projects.json`: see [change code from a ticket](docs/operations/shared-agent-hub.md#change-code-from-a-ticket) and [the write path](docs/agents-and-pipelines.md#the-write-path).

### Investigate one request

```text
Use batonworks to explain why request <REQUEST_ID> failed.
Project: <PROJECT_ALIAS>. Environment: stg.
Time: 2026-11-22 14:00 to 14:30, UTC+07:00.
```

### Investigate a Jira bug

```text
Use batonworks to investigate bug EX-123.
Project: <PROJECT_ALIAS>. Environment: stg.
Read the ticket first, then help me identify the cause.
```

### Investigate a service

```text
Use batonworks to investigate errors in <SERVICE>.
Project: <PROJECT_ALIAS>. Environment: stg.
Time: 2026-11-22 14:00 to 15:00, UTC+07:00.
```

### Review a ticket before implementation

```text
Use batonworks to review ticket EX-123 for missing or unclear requirements.
Ask me which BE, database and optional FE sources and related tickets to compare before reading them.
Separate confirmations for product, BE, FE and QC, and identify API/SP changes and related feature impact.
```

Source selection uses registered project aliases. If you name folders, confirm their registered aliases first. The DB source repository supplies SP/schema files; this review does not query a live database or change the ticket/code.

### Review a pull request

```text
Use batonworks to review <PR_URL>.
Focus on bugs and regressions. Cite the changed files and lines.
```

### Find code

```text
Use batonworks to find "retry" in project <PROJECT_ALIAS>, limited to *.py.
Show the relevant locations and explain the implementation.
```

### Review local git changes

```text
Use batonworks to review my local git changes for shared-caller impact, duplicate helpers, and potential bugs.
BE source: <BE_ALIAS>. Database source: <DB_ALIAS>.
Changed paths: src/orders/service.py, db/sp_update_order.sql.
```

You can also use `/batonworks <server-id> <request>` when your client has the command installed. Jira/PR summaries and other narrow reads can use a custom plan; the playbooks above follow their specific workflows.

## Why the AI asks again

Jira sync includes images and other attachments in its encrypted cache by default, within the configured per-file size limit. File names and availability are reported; interpreting PDF/Office content depends on the client's document support.

- **Choose a playbook:** each new task starts with your choice.
- **Provide missing details:** for example, a log time, service name or PR URL. Supply only what is missing.
- **Allow a cache refresh:** Jira sync and many PR readers can update the encrypted local cache. The AI asks before calling a write-capable tool, except to read the pull request you gave it to review. Declining means it must stop or explain the limitation.
- **Change the search scope:** a different environment, time window, project or request needs your confirmation and a new scoped plan.

The answer should include evidence and any missing information. A limited search is not an exact count of the whole repository. A PR review with no findings is not proof that the PR is safe. Access failures must be reported; the AI must not use another route to bypass them.

## When something does not work

| What you see | What to do |
|---|---|
| Hub stopped | Click **Start Hub** in batonworks Status. |
| No tools in the AI client | Reload its MCP connection. If still missing, follow [client connection](docs/connecting-a-client.md). |
| Missing account or project settings | Complete the settings in the owning child repository, then restart the Hub. |
| Upstream connection, access or timeout error | Ask the AI for the request ID and failing tool. Check the account/network/access for that system; use [diagnostics](docs/security-and-logging.md). |
| Workflow asks for input or denies a step | Provide the missing detail or follow the allowed next step. Ask for a new plan if your scope changed. |
| Installation files or a default child are missing | Run **Setup.cmd** again. |

Use **Check updates**, **Update** and **Retry** in batonworks Status for upgrades. See [updates and versions](docs/versioning.md).

## More information

- [Agents, knowledge base, and pipelines](docs/agents-and-pipelines.md)
- [Playbooks and their steps](playbooks/README.md)
- [Workflow rules and permissions](docs/usage-policy.md)
- [Child tools and contracts](contracts/README.md)
- [Architecture](docs/architecture.md), [settings](docs/settings.md), and [configuration templates](config/README.md)
- [Development and quality checks](docs/packaging-and-qc.md)

## Repository layout

| Folder | What it holds |
|---|---|
| `src/batonworks/` | The code, in parts: `core`, `llm`, `hub` (the gateway), `agents`, `flow`, `runners`, `ops`, `app`, and `desktop`. See [architecture](docs/architecture.md) for what each part may import |
| `skills/`, `kb/`, `pipelines/`, `playbooks/`, `contracts/` | Files the Hub reads at run time: agent prompts, the shared knowledge base, pipelines, task recipes, and each child MCP's rules, skills and setup |
| `config/` | Configuration templates; your own values go in `config/private/` (never committed) |
| `scripts/` | Setup, `batonctl`, and the quality checks |
| `tests/` | Offline unit tests, one folder per part |
| `docs/`, `specs/` | Documentation for people, and the Spec Kit feature specs |

## License

The Hub core is MIT; see [LICENSE](LICENSE). The desktop app and installer are GPL-3.0-only; see [desktop license](src/batonworks/desktop/LICENSE). Dependency licenses are listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
