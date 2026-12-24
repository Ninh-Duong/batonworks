# PR Companion MCP rules

Rules for every agent that reads pull requests through `mcp-pr-companion`. The common rules in [rules/common.md](../../rules/common.md) apply too.

- **PR-R01** MUST find cached pull requests with `pr__list_synced_prs` first, and call `pr__list_my_open_prs` only to discover pull requests that are not cached.
- **PR-R02** MUST treat a pull request the user gave or picked as the permission to read it with the write-capable PR readers (`pr__get_pr_sync_status`, `pr__get_pr_context_pack`, `pr__search_pr_files`, `pr__get_pr_file_context`, `pr__get_pr_file_changes`, `pr__get_pr_comments`, `pr__get_pr_comment`), which only check freshness and refresh its encrypted local cache, and MUST ask before reading another pull request, forcing a refresh or syncing in bulk.
- **PR-R03** MUST keep paging with `next_offset` or `continue with offset N` instead of raising `max_chars`, and pass the returned `snapshot_id` on every comment continuation, restarting at `offset=0` when it changed.
- **PR-R04** MUST say that a result may be stale when a context pack begins `Note: could not check Bitbucket`.
- **PR-R05** NEVER try to recover original paths, text or author names, which the child sanitizes on purpose, and NEVER inspect or copy `ai-context/` with file tools or scripts.
