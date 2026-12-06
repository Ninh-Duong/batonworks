---
id: pr-review
when: The user gives a Bitbucket pull request URL and wants a correctness review of its changes.
servers: [mcp-pr-companion, mcp-jira-sync, mcp-read-source]
tools: [pr__list_synced_prs, pr__get_pr_sync_status, pr__get_pr_context_pack, pr__get_pr_file_changes,
        pr__get_pr_file_context, pr__search_pr_files, pr__get_pr_comments, pr__get_pr_comment,
        jira__read_ticket, jira__read_asset, jira__sync_ticket,
        source__search, source__find_entry, source__read, source__read_symbol, source__outline, source__trace]
max_limit: 200
---
## Goal

Review one Bitbucket pull request for concrete correctness, test and maintenance findings, and, when asked, check it against its ticket and its callers.

## Steps and tool inputs

1. **Servers.** The playbook uses the PR, Jira and source children. If `hub__plan` refuses because one is not connected, plan again with `servers` set to the connected ones (at least `mcp-pr-companion`) and skip the optional stages of the missing children.
2. **Select.** Without a `pr_url`, `pr__list_synced_prs(repository, status, offset, limit)` lists local PRs; ask the user to pick one, bind it with `provide_input` and report `pr_selected`. Never sync unrelated PRs.
3. **Permission.** Ask before the first write-capable PR reader: context, file, diff, freshness and comment readers can write the encrypted cache. Declare them in `writes` with `continue_from`. Do not use `pr__get_pr_sync_status` as a read-only probe.
4. **Context.** `pr__get_pr_context_pack(pr_url, refresh=false)` gives the title, description, ticket key, build status, commits and risk; report `context_read`. `refresh=true` needs an explicit request and a new plan.
5. **Files.** `pr__search_pr_files(pr_url, path/language/status filters, limit)` selects the relevant files; then `pr__search_pr_files(pr_url, change_kind: "test_only")` lists the test changes. Report `files_selected`. Never read every file by default.
6. **Review.** `pr__get_pr_file_changes(pr_url, file_id, offset, max_chars)` reads bounded diffs, page by page until the evidence is there; `pr__get_pr_file_context` for the same `file_id` only when surrounding code matters. Read `pr__get_pr_comments` after the diffs when the discussion matters, and `pr__get_pr_comment` for a full body (keep `snapshot_id`). Look at, in order: design; functionality (edge cases, errors, concurrency); complexity; tests (does changed behavior have a changed or new test?); naming, comments and docs; security (injection, authorization, secrets or personal data in logs). Compare the diff with the PR description.
7. **Revision.** Keep the revision the child reports. A changed revision blocks the workflow; never mix evidence from two revisions.
8. **Finish or go further.** Report `review_complete` when the review evidence is enough. Optionally, and only when that child is in the plan's `servers`:
   - `check_ticket`: bind the ticket key from the context pack (confirm it with the user) as `issue_key`; `jira__read_ticket(issue_key)` and listed `jira__read_asset` files. The Hub syncs a never-synced ticket once; tell the user. Compare the diff with the acceptance criteria and report `ticket_read`, or `check_impact`.
   - `check_impact`: bind the registered `project` of the PR's repository. For each changed public symbol, find callers with bounded `source__search` (`mode: "symbol"`, then `"text"`), read caller sites with `source__read` or `source__read_symbol`, and label caller coverage as bounded. `source__trace(project, entry)` lists callees only. Report `impact_checked`.

## Answer and stop conditions

Use the **Review** answer of the playbook standard. Add the build status, the test changes found and missing, and, when read, the ticket match and the callers checked. No findings is not proof of safety: say what was and was not read. Stop on access errors or a changed revision.

## Never

- Approve, comment on, merge or bulk-sync a pull request.
- Choose `check_ticket` or `check_impact` when that child is not in the plan.
- Combine evidence from different revisions.

## Workflow definition

```workflow
{
  "entry": "select_pr",
  "entry_choices": {
    "pr_url": "context"
  },
  "inputs": [],
  "nodes": {
    "select_pr": {
      "tools": [
        "pr__list_synced_prs"
      ],
      "requires": [],
      "reports": {
        "pr_selected": "context"
      }
    },
    "context": {
      "tools": [
        "pr__get_pr_context_pack"
      ],
      "requires": [
        "pr_url"
      ],
      "reports": {
        "context_read": "files"
      }
    },
    "files": {
      "tools": [
        "pr__search_pr_files"
      ],
      "requires": [
        "pr_url"
      ],
      "reports": {
        "files_selected": "review"
      }
    },
    "review": {
      "tools": [
        "pr__get_pr_file_changes",
        "pr__get_pr_file_context",
        "pr__get_pr_comments",
        "pr__get_pr_comment"
      ],
      "requires": [
        "pr_url"
      ],
      "reports": {
        "review_complete": "ready",
        "check_ticket": "ticket",
        "check_impact": "impact"
      },
      "after": {
        "pr__get_pr_file_context": "pr__get_pr_file_changes",
        "pr__get_pr_comments": "pr__get_pr_file_changes",
        "pr__get_pr_comment": "pr__get_pr_comments"
      }
    },
    "ticket": {
      "tools": [
        "jira__read_ticket",
        "jira__read_asset"
      ],
      "requires": [
        "issue_key"
      ],
      "auto_sync_missing": true,
      "reports": {
        "ticket_read": "ready",
        "check_impact": "impact"
      },
      "after": {
        "jira__read_asset": "jira__read_ticket"
      }
    },
    "impact": {
      "tools": [
        "source__search",
        "source__find_entry",
        "source__read",
        "source__read_symbol",
        "source__outline",
        "source__trace"
      ],
      "requires": [
        "project"
      ],
      "reports": {
        "impact_checked": "ready"
      }
    }
  }
}
```
