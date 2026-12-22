# Jira Ticket Sync MCP skills

How to use this child's tools well. The rules are in [rules.md](rules.md).

## Tools

`issue_key` takes `PROJ-123` or a Jira `/browse/PROJ-123` URL.

- `jira__check_connection`: read-only Jira profile/connection check. Use it for smoke tests and to explain a failed call, never as a warm-up. It checks only `base_url`, `email`, `api_token`; it does not check `ai_context_key`, so it can pass while the other tools refuse.
- `jira__sync_ticket`: **writes** the ticket (Markdown, changelog, all attachments, catalog) into the encrypted cache (`.ai-context/` or `AI_CONTEXT_DIR`). It also deletes assets no longer attached to the ticket and old plaintext files. Optional `force` (boolean, default `false`). Without `force`, it skips the full fetch when the issue's Jira `updated` matches the cached `jira_updated_at`, and it never re-downloads unchanged attachments. Call it only when `jira__read_ticket` shows the ticket is not cached or stale, or the user asks to sync or refresh it; pass `force=true` only when the user asks for a full re-download. Never use it for a connectivity test.
- `jira__read_ticket`: read-only. Returns the decrypted `ticket.md` (frontmatter, description, fix and affects versions, components, due date, resolution, sprint, the sync time, image list, other attachments, relations with the linked issues' status and the parent's other issues, comments newest first, the environment and custom fields; missing data is marked unavailable) and `history.md` (with a diff of each description edit). A later comment or description edit can change a requirement: cite the latest. A ticket cached by an older child version answers that it must be synced first, which the Hub's automatic sync handles. Call it first for any ticket.
- `jira__read_asset`: read-only. Reads one cached attachment (issue_key, cached filename listed in ticket.md, with or without assets/). Images return an image block; other files return a binary embedded resource with MIME and original filename in a Jira attachment URI. Binary retrieval does not guarantee client document parsing. Only listed cached files are readable; unavailable files require an authorized sync.
- `jira__list_synced`: read-only. Lists the tickets in the encrypted catalog.
- Every tool except `jira__check_connection` first checks access: the key is set **and** the Jira login works (a Jira `/myself` request, whose result is cached for 60 s per process). Failures start with `❌`: `❌ No access: …` (key or login missing) or `❌ Error syncing ticket …`. Stop and tell the user to fix the account where `jira__check_connection` says it comes from: the `jira` block in `config/private/mcps/mcp-jira-sync.json` (`hub`) or the child's `.env` via `python cli.py` (`local`). Never open the `*.enc` files.

## Using the tools well

- To read a ticket, call `jira__read_ticket(issue_key)` first. If it says the ticket is not synced, call `jira__sync_ticket(issue_key)` and read once more ([JIRA-R01](rules.md)).
- List the images and documents in the read, and use `jira__read_asset` for the cached attachments that matter; relate each one to the requirements as [JIRA-R03](rules.md) says.
- `jira__check_connection` checks only `base_url`, `email` and `api_token`, so it can pass while the other tools refuse because of the key. When a tool answers `❌ No access`, the account is fixed where `jira__check_connection` says it comes from.
