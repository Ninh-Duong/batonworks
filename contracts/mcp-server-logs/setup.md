# Server Logs MCP setup

For the person who installs, configures or repairs this child; the Hub never sends this file to an agent. The rules are in [rules.md](rules.md) and the tools in [skills.md](skills.md).

- Hub implementation guidance: [child MCP compatibility contract](../../docs/child-mcp-compatibility.md).

- Repository: sibling `../mcp-server-logs` (Node 22+). Its own rules: `../mcp-server-logs/AGENTS.md`.
- Hub discovers this supported sibling automatically from the relative path. No private Hub config is needed unless overriding or disabling it; `hub__status` reports detection and connection.
- Transport: local stdio process launched by the Hub as `node start.mjs` in the child repo (`config/private/mcps/mcp-server-logs.json`, template `config/mcps/mcp-server-logs.example.json`). `start.mjs` runs `npm ci` / `npm run build` when needed, so the first start can take a minute; `inheritEnv` includes `APPDATA`, `LOCALAPPDATA`, `PATHEXT`, and `COMSPEC` for npm on Windows.
- Configuration: the Hub can pass the accounts. `env.CENTRAL_CONFIG_PATH` points the child at this Hub's `config/private/mcps/mcp-server-logs.json`, whose `openobserve` (`default_env`, `dev`/`stg`/`prod` = `{url, email, token}`) and `seq` (`server_url`, `api_key`) sections the user fills by hand (`scripts/private_config.py set` refuses real email/token values; agents never read them). The child's own files win; the Hub sections are the fallback. Order per value: env vars set for the child → the child's `config/openobserve.<dev|stg|prod>.env` and `config/seq.env` (`OPENOBSERVE_URL`, `OPENOBSERVE_EMAIL`, `OPENOBSERVE_TOKEN`, `SEQ_SERVER_URL`, `SEQ_API_KEY`), which the child creates from its examples on first start (placeholder values count as unset) → the Hub file. Never use `<SET_BY_USER>` in these sections: it marks the child "credentials required". A missing or broken Hub file is reported on the child's stderr and the child uses its own files. Source report: `logs__list_log_providers` gives `source` (`env`, `hub`, `local`, `unset`) for the Seq provider and for each item of `openobserve_environments`; `node start.mjs --preflight` shows the same per row. Default environment: `env.OPENOBSERVE_ENV`, else an account from `OPENOBSERVE_URL`/`EMAIL`/`TOKEN` env vars, else `openobserve.default_env`, else `dev` if it has a URL, else none. A root `.env` in the child repo, or `LOG_DIR` / `CONFIG_DIR` / `AI_CONTEXT_DIR`, can move its logs, account files and exports; keep the defaults under the Hub. Required for the Config tab: an OpenObserve dev account (`openobserve.dev.url`, `openobserve.dev.email`, `openobserve.dev.token`) or Seq (`seq.server_url`, `seq.api_key`), declared in the child's `hub-requirements.json`. The child also offers `config_status` (no input, no network), which only the Hub calls after each connect to learn the source of group `log_account` ([Reporting configuration sources](../../docs/child-mcp-compatibility.md#reporting-configuration-sources)); it is not in the allowlist, so agents never see it.
- First use: run `node start.mjs --preflight` once in the child repo so the first Hub start does not spend its time on install/build.
- `timeoutSeconds` is 600 because exports can take minutes.

## Caching (contract the child must meet)

`../mcp-server-logs` must implement these behaviors; agents may rely on them.

- SQL searches (`logs__search_openobserve_logs`, and `logs__query_logs` on OpenObserve) look up the ai-context cache first, keyed by normalized SQL + environment + organization + absolute time window, and call OpenObserve only on a miss. Empty results are not cached. A larger `limit` than a cached search held is a miss unless that search returned every row.
- `logs__search_openobserve_logs` output adds `cached` (true or false) and `window: {from, to}`, the bounds actually used.
- Relative windows (`15m`) and the default end count from the start of the current minute, so repeats within the same minute share a key. Rows from the last minute appear from the next minute on; pass ISO bounds for an exact window. A cached result for a recent window does not include rows that arrived later for that same window.
- Stream lists and stream schemas are cached in process for 5 minutes, so a new stream or field can take up to 5 minutes to appear.
- `logs__query_logs` without `provider` queries one provider: OpenObserve when its account for the call's env is configured, else Seq. Its output `provider` names the provider used. A provider error is a tool error, and no configured provider is an error. With OpenObserve as the default, `organization` is required; pass `provider: "seq"` to query Seq.
- Service-log and request-ID searches use the same rounded window for their cache key and upstream search. For a request already exported, read its `rcid/` file through `logs__read_ai_context`.

## Hub result cache

Shared rules: [Hub result cache](../README.md#hub-result-cache). Defaults here: 300 s for `logs__list_openobserve_organizations`; 600 s for `logs__list_log_providers` and the stream/schema/service discovery tools; 120 s for `logs__list_ai_context_snapshots`; 60 s for `logs__query_logs`, `logs__search_openobserve_logs`, `logs__get_openobserve_service_logs`, `logs__find_openobserve_logs_by_rcid`, and `logs__read_ai_context`; none for `logs__export_openobserve_logs`.

## Hub integration

- Read-only smoke check: `logs__list_log_providers` first; each environment it reports with `configured: false` is shown as `unset` and skipped. `logs__list_openobserve_organizations` then runs for each remaining `env` (`dev`, `stg`, `prod`); every result must be JSON with an `organizations` array. A smoke PASS means every configured account reached OpenObserve, and at least one is configured; with none configured it is a WARN. If the result shape changes, update `scripts/smoke.py` and `tests/repo/test_smoke.py`.
- Preserve the child tool names and read/write annotations; the Hub exposes only the aliases allowlisted in `config/hub.example.json` plus overrides in `config/private/hub.json`.

## Diagnostics

- Child logs: `../mcp-server-logs/logs/mcp-process.log`. Hub events: `logs/batonworks.jsonl`.
- Child self-check: `node start.mjs --preflight` in the child repo.
- End-to-end: `uv run python scripts/smoke.py` (checks `logs__list_openobserve_organizations` for each configured OpenObserve environment).
