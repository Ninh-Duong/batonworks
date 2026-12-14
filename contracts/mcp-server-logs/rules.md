# Server Logs MCP rules

Rules for every agent that reads logs through `mcp-server-logs`. The common rules in [rules/common.md](../../rules/common.md) apply too.

- **LOGS-R01** MUST read ai-context exports only through `logs__list_ai_context_snapshots` and then `logs__read_ai_context`; NEVER open, copy or decrypt a `.lhub` file or anything under `ai-context/` with file tools or scripts, because the access check runs inside the tool.
- **LOGS-R02** MUST list and read the ai-context snapshots before any remote search, and query OpenObserve or Seq only when no snapshot covers the service and the window, or the user asks for fresh data.
- **LOGS-R03** MUST pass the plan's explicit `from` and `to` to `logs__list_openobserve_services`, because without them the tool counts only a short relative window.
- **LOGS-R04** NEVER conclude that a request had no SQL or HTTP activity from the `services/` files alone: they leave out framework noise, and the request's `rcid/` file has all of it.
- **LOGS-R05** MUST read the `total` of a service-log or request-ID search as the number of rows returned, never as a count of all matching rows.
- **LOGS-R06** MUST read `logs__list_openobserve_stream_schema` before writing SQL for `logs__search_openobserve_logs` or `logs__query_logs` that names a field, and filter by level with `logs__get_openobserve_service_logs`: many streams have no `level` field, and naming a missing field fails the query.
