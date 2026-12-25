# PR Companion MCP skills

How to use this child's tools well. The rules are in [rules.md](rules.md); inputs, defaults and output fields are in the tool schemas.

## Tools

Results are sanitized Markdown or JSON text. "Writes the cache" means that the tool first checks the PR head and syncs a missing or changed revision into the encrypted local cache, so it needs permission ([PR-R02](rules.md)).

| Hub tool | Use it for | Writes the cache |
|---|---|---|
| `pr__get_pr_context_pack` | The start of a review: report context, Read Strategy, risk, live approvals and build results, review-thread summary. It refreshes the review comments on every call, even when the commits did not change. | yes |
| `pr__search_pr_files` | Changed files by path substring, language, status, `change_kind` (such as `functional_logic`, `configuration`, `test_only`) or `risk_tag` (such as `public_api`, `auth_security`, `database_schema`) | yes |
| `pr__get_pr_file_changes` | One file's classification, risk evidence, symbols and diff page | yes |
| `pr__get_pr_file_context` | One file as Markdown with its diff, when the surrounding context matters | yes |
| `pr__get_pr_comments` | Pages of the saved comments: previews, thread state, file and line | yes |
| `pr__get_pr_comment` | The full body of one long comment | yes |
| `pr__get_pr_sync_status` | Whether a revision is synced, with its commits and stats. Not a read-only probe. | yes |
| `pr__list_synced_prs` | PRs already in the local cache; it discovers nothing | no |
| `pr__list_my_open_prs` | The account's open PRs, live, each `missing`, `cached` or `outdated` locally | no |
| `pr__sync_my_open_prs` | Syncing all of the account's open PRs, only when the user asks | yes, in bulk |
| `pr__check_bitbucket_connection` | Explaining a failure: credentials and `ALLOWED_EMAILS` only, not the access to one repository | no |

## Using the tools well

- Follow the Read Strategy of the context pack: open the `Read next` file ids, then `Optional` if needed; for a re-review, the ids under "Changed since last sync".
- Comment pages come from the snapshot that the context pack saved, not from Bitbucket. `complete=false` with no rows means that no complete snapshot exists yet; a warning names the age of a retained one.
- Approvals and build results are live and never cached. The child infers no review severity.
- When the freshness check is unavailable, the file readers return cached data with a warning that it may be stale.
- A `No access` error means that the access check failed: credentials, `ALLOWED_EMAILS`, repository read access or the network.
- After `pr__sync_my_open_prs`, show its `prs` as a table that includes the failed rows and their `error`; one failed PR does not stop the others.
