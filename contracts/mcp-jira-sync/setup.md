# Jira Ticket Sync MCP setup

For the person who installs, configures or repairs this child; the Hub never sends this file to an agent. The rules are in [rules.md](rules.md) and the tools in [skills.md](skills.md).

- Hub implementation guidance: [child MCP compatibility contract](../../docs/child-mcp-compatibility.md).

- Repository: sibling `../mcp-jira-sync`.
- Hub detects this supported sibling automatically and starts it even when the Hub's `jira` section is empty; the child then uses its own `.env`. If neither has an account, the tools answer `❌ Jira credentials are not configured yet…`.
- Transport: local stdio process launched by the Hub (`config/private/mcps/mcp-jira-sync.json`, template `config/mcps/mcp-jira-sync.example.json`).
- Runtime: runs on the Hub's interpreter, `../batonworks/.venv/Scripts/python.exe` relative to the child repo (`../batonworks/.venv/bin/python` on macOS/Linux); automatic configuration selects the platform path. That is why `pyproject.toml` lists `httpx`, `python-dotenv`, and `cryptography`. They are the child's dependencies; do not remove them as unused.
- Configuration:
  - Follows [Configuration sources](../../docs/child-mcp-compatibility.md#configuration-sources). The private config's `env` sets `CENTRAL_CONFIG_PATH`, which points the child to that same file (relative to the child repo root). The child reads its `jira` block: `base_url`, `email`, `api_token`, `ai_context_key`, `max_asset_size_mb`. Required for the Config tab: `jira.base_url`, `jira.email`, `jira.api_token` (declared in the child's `hub-requirements.json`).
  - Priority per value: `env` > the child's `.env` > the `jira` block > default. The block only fills values the `.env` leaves empty. A missing or unreadable Hub file is logged as a warning and `.env` is used.
  - Optional `env` overrides, which win over the `.env` and the `jira` block: `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, `JIRA_AI_CONTEXT_KEY`, `MAX_ASSET_SIZE_MB`, and `AI_CONTEXT_DIR` (cache location, default `../mcp-jira-sync/.ai-context/`). `PYTHON_DOTENV_DISABLED=1` still turns the `.env` fallback off; the template no longer sets it.
  - `ai_context_key` encrypts the child's `.ai-context/`. The child never creates it under the Hub. The child's `.env` `JIRA_AI_CONTEXT_KEY` wins over this block, so the standalone CLI and the Hub share one key; if you set it here as a fallback, use the **same value**, otherwise each side gets `No access: cannot decrypt` on the other's files. Treat it as a secret like `api_token`.
  - Source report: `jira__check_connection` adds a line `Config source: base_url=…, email=…, api_token=…, ai_context_key=…` with `env`, `hub`, `local` or `unset` for each; it still starts with `✅`.

## Caching (contract the child must meet)

- Ordinary sync includes every attachment type by default, within the existing max_asset_size_mb limit. Bytes stay encrypted. ticket.md lists original/cached filenames, MIME, size and cached/size_limit/download_failed status. Sync replies include total/cached/unavailable counts and a warning for incomplete attachments; they must never imply every file was synced when some are unavailable.
- The all-attachment catalog schema tracks completeness. Legacy image-only entries, missing files and incomplete downloads are repaired by the next ordinary sync even if Jira updated is unchanged. Complete unchanged entries retain the cheap timestamp check. Attachment id/size reuse and obsolete-file cleanup apply to documents as well as images.

`../mcp-jira-sync` must implement these behaviors; agents may rely on them.

- A successful access check (`/myself`) is cached for 60 s per process and account; failures are not cached. A token revoked in Jira can therefore still read the local cache for up to 60 s. The Jira `cloud_id` is resolved once per process per site.
- `jira__sync_ticket` accepts an optional boolean `force` (default false). Without it, for a ticket with a complete current attachment manifest and every cached file present, the sync asks Jira only for the issue's `updated` field and, when it matches the cached `jira_updated_at`, returns `Ticket <KEY> is up to date (unchanged in Jira since the last sync; nothing downloaded)` without writing anything. Use `force=true` only to rebuild the cache.
- A full sync does not re-download an attachment whose attachment id and size match the catalog; its reply counts them as `M unchanged, not downloaded again`. Legacy entries receive an all-attachment manifest on the next ordinary sync; matching cached image identities can still be reused.

## Hub result cache

Shared rules: [Hub result cache](../README.md#hub-result-cache). Defaults here: 300 s for `jira__check_connection`; 120 s for `jira__list_synced`; 60 s for `jira__read_ticket` and `jira__read_asset`; none for `jira__sync_ticket`.

## Hub integration

- Read-only smoke check: `jira__check_connection`; its successful text begins with `✅`; text saying the credentials are `not configured` is a smoke WARN, any other failure a FAIL. If its output changes, update `scripts/smoke.py` and `tests/repo/test_smoke.py`.
- Preserve the child tool names and read/write annotations; the Hub exposes only the aliases allowlisted in `config/hub.example.json` plus overrides in `config/private/hub.json`.

## Diagnostics

- Child logs: `../mcp-jira-sync/logs/app.log`. Hub events: `logs/batonworks.jsonl`.
- End-to-end check: `uv run python scripts/smoke.py` (calls `jira__check_connection`, read-only).
