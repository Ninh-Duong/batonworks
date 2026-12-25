---
id: pr-review
when: The user gives a Bitbucket pull request URL and wants a correctness review of its changes. First ask the user's permission for the PR readers, which may write the encrypted local cache, and declare them in `writes` in the first plan (pr__get_pr_context_pack, pr__search_pr_files, pr__get_pr_file_changes, pr__get_pr_file_context, pr__get_pr_comments, pr__get_pr_comment).
servers: [mcp-pr-companion, mcp-jira-sync, mcp-read-source]
tools: [pr__list_synced_prs, pr__get_pr_context_pack, pr__get_pr_file_changes, pr__get_pr_file_context,
        pr__search_pr_files, pr__get_pr_comments, pr__get_pr_comment, jira__read_ticket, jira__read_asset,
        source__callers, source__search, source__find_entry, source__read, source__read_symbol, source__outline, source__trace]
max_limit: 200
report: pr-review
---
## Goal

Review one Bitbucket pull request for concrete correctness, test and maintenance findings, and, when asked, check it against its ticket and its callers.

## Steps and tool inputs

1. **Plan.** Ask permission for the PR readers and declare them in `writes` in the first plan (PR-R02); a plan made without them needs `continue_from`. If `hub__plan` refuses because a child is not connected, plan again with `servers` set to the connected ones (at least `mcp-pr-companion`) and skip the optional stages of the missing children.
2. **Select (`select_pr`).** Without a `pr_url`, `pr__list_synced_prs(repository, status, offset, limit)` lists local PRs (PR-R01); ask the user to pick one, bind it with `provide_input` and report `pr_selected`.
3. **Context (`context`).** `pr__get_pr_context_pack(pr_url, refresh=false)` gives the title, description, ticket key, build status, commits and risk (PR-R04); report `context_read`. A `refresh=true` needs the user's request and a new plan (COMMON-R07).
4. **Files (`files`).** `pr__search_pr_files(pr_url, path/language/status filters, limit)` selects the relevant files; then `pr__search_pr_files(pr_url, change_kind: "test_only")` lists the test changes. Report `files_selected`. Never read every file by default.
5. **Review (`review`).** `pr__get_pr_file_changes(pr_url, file_id, offset, max_chars)` reads the diffs page by page (PR-R03); `pr__get_pr_file_context` for the same `file_id` only when surrounding code matters. When the discussion matters, read `pr__get_pr_comments` after the diffs, and `pr__get_pr_comment` for a full body. Look at, in order: design; functionality (edge cases, errors, concurrency); complexity; tests (does changed behavior have a changed or new test?); naming, comments and docs; security (injection, authorization, secrets or personal data in logs). Compare the diff with the PR description.
6. **Revision.** Keep the revision the child reports; a changed one blocks the workflow.
7. **Finish or go further.** Report `review_complete` when the review evidence is enough. Optionally, and only when that child is in the plan's `servers`:
   - `check_ticket`: bind the ticket key from the context pack (confirm it with the user) as `issue_key`; `jira__read_ticket(issue_key)` and listed `jira__read_asset` files (JIRA-R01, JIRA-R03). Compare the diff with the acceptance criteria and report `ticket_read`, or `check_impact`.
   - `check_impact`: bind the registered `project` of the PR's repository. For each changed public symbol, `source__callers(project, env, symbol)` finds the callers; `source__search(project, env, query, glob, limit, mode: "text")` finds what it cannot follow (SQL, routes, reflection). Read caller sites with `source__read_symbol(project, env, symbol)` or `source__read(project, env, path, start_line, max_lines)` (SRC-R01, SRC-R02). Report `impact_checked`.

## Answer and stop conditions

Use the **Review** answer of the playbook standard. Add the build status, the test changes found and missing, and, when read, the ticket match and the callers checked with the `branch@commit` they were read on. Stop on access errors or a changed revision.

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
        "source__callers",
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
