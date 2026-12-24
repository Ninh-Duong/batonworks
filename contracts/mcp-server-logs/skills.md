# Server Logs MCP skills

How to use this child's tools well. The rules are in [rules.md](rules.md).

## Tools

All are read-only except `logs__export_openobserve_logs`. The OpenObserve tools, `logs__query_logs`, and the export tool take an optional `env` (`dev`, `stg`, `prod`); `logs__list_ai_context_snapshots` takes `env` only as a filter, and `logs__read_ai_context` takes the environment of the export and refuses one that does not match (an export saved without an environment is read without `env`). Use the environment the user names and keep it for the whole investigation.

- `logs__list_log_providers`: configured backends and which OpenObserve environments have an account, each with its config `source`. Reads config only.
- `logs__list_openobserve_organizations`: connects to OpenObserve and lists organizations. Use it for smoke tests and to explain a failed call, not as a warm-up before every query.
- `logs__list_openobserve_streams`, `logs__list_openobserve_stream_schema`, `logs__list_openobserve_services`: discovery. The child caches stream lists and schemas in process for 5 minutes. `logs__list_openobserve_services` counts rows per service on the server (`services:[{name, count, levels?}]`, per-level counts when the stream has a level field); its `from` defaults to `1h`, so always pass the window.
- `logs__query_logs`: Seq filter or one read-only OpenObserve `SELECT`. Takes `provider`, `organization`, `stream`, `query`, `from`/`to` (each ISO or relative `N` + `m`/`h`/`d`/`w`, e.g. `15m`, `7d`), `limit` (1–500), and `level`. Without `provider` it uses the configured default provider; it does not fan out to every backend. Output: JSON `{total, query, provider, logs}`.
- `logs__search_openobserve_logs`: OpenObserve SQL search. Output: JSON `{total, logs, search}`.
- `logs__get_openobserve_service_logs`, `logs__find_openobserve_logs_by_rcid`: per-service and per-request searches; they query OpenObserve on each call (the Hub result cache absorbs short repeats). Output: JSON `{total, logs}`, where `total` is the number of rows returned, not a count of all matching rows.
- `logs__export_openobserve_logs`: **writes** one encrypted export folder `ai-context/openobserve/<env>/<org>/<stream>/<folder>/` in the child repo (built as `<folder>_partial`, renamed when done) and adds a line to `ai-context/INDEX.md`.
- `logs__list_ai_context_snapshots`, `logs__read_ai_context`: the only way to read exports. `logs__read_ai_context` returns plain text (`limit` 1–1000, default 200) and checks OpenObserve access (cached 60 s).

## Using the tools well

- For an rcid or a service investigation, follow the playbook `hub__plan` returns ([rcid-bug](../../playbooks/rcid-bug.md), [service-errors](../../playbooks/service-errors.md)) with the project's log targets.
- Reading order of an export: `SUMMARY.lhub` (Bugs table, top patterns with file:line), then `read_ai_context(snapshot, env, file, offset)` at that line in `services/<service>/<level>.lhub`, then the failing request in `rcid/<field>-<id>.lhub`, or grep an rcid across files.
- `services/` leaves out framework noise (health checks, the ASP.NET pipeline, EF Core SQL, HttpClient, gRPC); a request's `rcid/` file has all of it.
- Use `logs__list_openobserve_organizations` for a smoke test and to explain a failed call, not as a warm-up before every query.
- Diagnose by comparing the logs with the source code of the workspace you are in, and cite log lines and source files.
- The child's own prompts (`investigate_api_bug`, `analyze_ai_context`) are not exposed through the Hub; the Hub's `mcp-server-logs` prompt is these rules and skills.
