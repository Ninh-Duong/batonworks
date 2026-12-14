# SQL Server MCP setup

For the person who installs, configures or repairs this child; the Hub never sends this file to an agent. The rules are in [rules.md](rules.md) and the tools in [skills.md](skills.md).

- Hub implementation guidance: [child MCP compatibility contract](../../docs/child-mcp-compatibility.md).

- **Repository:** sibling `../mcp-sqlserver` (C#, .NET 10), maintained as a separate repository from `batonworks`. The Hub detects this supported sibling automatically and starts it even when the Hub's `mssql` section is empty; the child then uses its own `dbconfig.json`.
- **Purpose:** look at real data to find the root cause of an issue, next to the logs, source, ticket and pull-request MCPs. It is **read-only by design**: only one validated `SELECT` ever reaches the server, inside a transaction that is always rolled back. It cannot insert, update, delete, truncate, create or execute anything.
- **Transport:** local stdio process launched by the Hub as `publish/McpSqlServer.exe serve` in the child repo (`config/private/mcps/mcp-sqlserver.json`, template `config/mcps/mcp-sqlserver.example.json`). On Windows, `inheritEnv` includes `PATHEXT`, `APPDATA`, `LOCALAPPDATA`, `ProgramFiles` and `ProgramFiles(x86)`: NuGet restore fails without a `ProgramFiles` variable.
- **Build:** the `prepare` step runs the child's `scripts/prepare.ps1` (needs the .NET 10 SDK, installed by `preflight --install`). It publishes `publish/McpSqlServer.exe` only when it is missing or older than `src/`, so it is quick when nothing changed. Unlike the Node children, the executable is not rebuilt when the child starts: after a `git pull` of the child, run `batonctl restart`. A stale build logs a warning to the child's stderr at start. If the executable is running outside the Hub (a client configured to start it directly), `prepare` fails and keeps the existing build.
- **Configuration:** follows [Configuration sources](../../docs/child-mcp-compatibility.md#configuration-sources). `env.CENTRAL_CONFIG_PATH` points at the Hub child file; the accounts live in its `mssql` section (`default_env`, shared defaults like `encrypt`, `trust_server_certificate`, `isolation`, `max_rows`, and per-environment blocks `dev`, `stg` (for UAT), `prod`, each with `server_alias`, `server`, `port`, `username`, `password`, `database`, `allowed_databases`; all keys: the child's `docs/CONFIGURATION.md`). Environment `MSSQL_<ENV>_*` (and `MSSQL_DEFAULT_ENV`, or legacy `MSSQL_*`) wins over the child's local `dbconfig.json`, which wins over the Hub section. Required for the Config tab: `mssql.<env>.server`, `mssql.<env>.username`, `mssql.<env>.password` for at least one environment (`dev`, `stg`, `prod`, declared in the child's `hub-requirements.json`). The user sets the values; never ask for them in chat. The child also offers `config_status` (no input, no network), which only the Hub calls after each connect to learn the source of group `mssql_login` ([Reporting configuration sources](../../docs/child-mcp-compatibility.md#reporting-configuration-sources)); it is not in the allowlist, so agents never see it.
- **Source report:** `sql__check_connection` returns `config_source` with `env`, `hub`, `local`, `default` or `unset` for each group (server, credentials, limits), never the values.

## Hub result cache

Shared rules: [Hub result cache](../README.md#hub-result-cache). Defaults here: 60 s for `sql__check_connection`; 600 s for catalog tools (`list_databases`, `list_tables`, `describe_table`, `find_columns`, `get_object_definition`); 120 s for offline snapshot reads (`search_context`, `get_object_context`); 300 s for `sql__check_schema_drift`; **none** for `sql__lookup_rows`, `sql__get_related_rows`, `sql__run_select` and `sql__explain_select`, because the data changes while an issue is investigated. Never repeat an identical data query within a task.

## Hub integration

- Read-only smoke check: `sql__check_connection`; success means `{"connected": true, ...}`. Without an account it answers `not configured`, and the smoke check prints `WARN`; any other failure is a `FAIL`. If its output changes, update `scripts/smoke.py` and `tests/repo/test_smoke.py`.
- Compatibility notes: tool names, the `mssql` section and `CENTRAL_CONFIG_PATH` are the contract. The child's own `docs/HUB_INTEGRATION.md` and `docs/TOOLS.md` describe the details; a change of a tool name or key must change this file, `config/hub.example.json` and `scripts/smoke.py` together.

## Diagnostics

- Child logs: `../mcp-sqlserver/logs/process.log` and `error.log` (never contain SQL text, parameters or rows). Hub events: `logs/batonworks.jsonl` (search by request ID); the child's stderr is in `logs/children/mcp-sqlserver.log`.
- `not configured`: fill the `mssql` section (`server`, `username`, `password`) and restart the client that runs the Hub.
- `Database 'x' is not allowed`: add it to `allowed_databases` (system databases are refused by default).
- `The query timed out` / `Lock request timed out`: filter by key or date, or check for a blocking session.
- `Login failed`, `Cannot connect`, TLS certificate error: wrong credentials, address/firewall, or set `trust_server_certificate`.

## Data agent

The Data agent (`skills/data.md`; the old name `sql` in `config/private/agents.json` is still read as `data`) is opt-in. When it is configured, its tool results are sent to that agent's model provider, and an unconfigured Data agent is never chosen by the Planner. Keep it unconfigured if database rows must stay off external providers.
