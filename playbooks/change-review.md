---
id: change-review
when: The user wants to review current workspace git changes or a newly coded feature for shared-caller impact, duplicate new functions, potential bugs requiring requester confirmation, a /ponytail simplification scan, and an end-to-end Mermaid workflow diagram.
servers: [mcp-read-source, mcp-jira-sync]
tools: [jira__read_ticket, jira__sync_ticket, jira__read_asset, source__index, source__callers, source__find_entry, source__trace, source__outline, source__read_symbol, source__search, source__read]
max_limit: 100
---
## Goal

Review uncommitted workspace changes (or a new feature) across the confirmed BE, database and optional FE repositories, optionally against a Jira ticket: who calls what changed, whether new functions duplicate existing helpers, which tests cover the change, and what the requester must confirm. Then propose `/ponytail` simplifications that wait for approval, and end with a Mermaid diagram of the feature flow.

## Steps and tool inputs

1. **Read the changes in the workspace** (outside the Hub). The changed code comes only from here, because the source tools may read a remote branch that does not have it:
   - `git status --porcelain` for the overview;
   - `git diff --name-status -M HEAD` for added, modified, deleted and renamed files, staged or not;
   - `git diff HEAD` for the hunks, and the workspace files around them;
   - `git ls-files --others --exclude-standard` for new untracked files (read them whole);
   - `git diff <base>...HEAD` instead, when the user names a base branch.
   List deleted files separately. Build `changed_paths` as comma-separated POSIX paths relative to the **registered alias root** (not the git root in a monorepo). Never include absolute paths, secrets or private configuration files.
2. **Optional ticket (`ticket`).** With an `issue_key` (and optional `related_issue_keys`) the workflow starts here: `jira__read_ticket(issue_key)`, listed attachments with `jira__read_asset` (JIRA-R01, JIRA-R03). The Hub syncs a never-synced ticket once inside the read; say that the encrypted cache was written (COMMON-R07). If that sync failed, report `cache_missing`; report `cache_stale` only when the user says the ticket changed or asks for a refresh (JIRA-R02). Then continue with `jira__sync_ticket` in `writes`, report `refreshed` and read again. Report `ticket_reviewed`. Without a key the workflow starts at `impact_scan`.
3. **Bind the scope.** At least one source alias (`be_project`, `db_project`, `fe_project` from `status.source_choices`) and `changed_paths`. Both lock at the first `source__*` call; widening needs a new plan. Pass as `env` the environment whose branch the change will land on.
4. **Impact scan (`impact_scan`).** Take the changed and new symbols from step 1, and use the source tools only to find what surrounds them, in every selected alias:
   - **Callers** of each modified function, method, stored procedure or endpoint: `source__callers(project, env, symbol)`, then `source__search(project, env, query, glob, limit, mode: "text")` for what it cannot follow (SQL, routes, reflection). Read caller sites with `source__read_symbol(project, env, symbol)` or `source__read(project, env, path, start_line, max_lines)`, and judge signature, contract, null, exception and behavior changes (SRC-R02). `source__trace(project, env, entry)` lists callees, never callers: use it only when a caller's flow is unclear.
   - **Duplicates:** search for helpers equivalent to each new function with `source__search(project, env, query, glob, limit, mode: "symbol")`, `source__find_entry(project, env, query)` or `source__outline(project, env, path)`, and say why reuse was or was not possible.
   - **Tests:** search the test folders for every changed and new symbol, and the diff for changed tests; record the tests found and the missing ones.
   - `source__index(project, env)` only for a freshness check (COMMON-R07).
   - Note the `branch` and `commit` that the results name. Every selected alias needs at least one successful read, not only a search; then report `impact_analyzed`.
5. **Gate 1 (`confirm_risks`).** Present the Gate 1 report, **stop and wait** for the requester. After the answer, report `risks_confirmed` (or `risks_confirmed_ready` only when the user skips `/ponytail`).
6. **Gate 2 (`ponytail_check`).** Check the changed workspace code against `/ponytail`: remove dead or speculative code, reuse the standard library or existing helpers, fewer lines and less indirection, no needless dependencies, while keeping every security boundary and requested requirement. Confirm the helpers you propose to reuse with a source read (this stage needs at least one source call), report `ponytail_complete`, then finish.

## Answer and stop conditions

Use the **Review** answer of the playbook standard, in two reports.

**Gate 1** (before waiting):
1. **Change overview:** `changed_paths`, deleted and renamed files, aliases, ticket alignment, modified versus new symbols.
2. **Shared-caller impact analysis:** `Modified symbol | Callers found (alias:path:line) | Impact (Safe / Breaking / Needs check) | Evidence`, with the search method and its bounds.
3. **New function vs. existing codebase audit:** `New function (path:line) | Helpers checked | Reuse verdict | Rationale`.
4. **Test impact:** `Symbol | Tests found | Gap`.
5. **Risks and requester checklist:** edge cases, null, boundary, concurrency, contract, migration, and security (injection, authorization, secrets or personal data in logs), as numbered questions.

**Final** (after Gate 1):
6. **`/ponytail` proposals:** `# | File / symbol | Issue | Simpler alternative | Risk`; ask which ones to apply.
7. **Feature flow:** one `mermaid` flowchart or sequence diagram from entry point to output and error paths.
8. **Limitations:** the `branch@commit` of each alias that the workspace changes were compared with, text-only checks, unselected repositories, unavailable tickets, and that no workspace file was edited.

## Never

- Edit workspace files or apply `/ponytail` proposals before the user confirms them.
- Take the changed code from a source tool, or call a new symbol missing because a source tool does not find it.
- Claim complete caller coverage from bounded searches, or present `source__trace` callees as callers (SRC-R02, COMMON-R15).
- Pass `force=true` to `source__index` (COMMON-R07), read unselected repositories, or report secrets or absolute paths (COMMON-R11).

## Workflow definition

```workflow
{
  "entry": "impact_scan",
  "entry_choices": {
    "issue_key": "ticket"
  },
  "inputs": [],
  "multi_source": true,
  "multi_ticket": true,
  "nodes": {
    "ticket": {
      "tools": [
        "jira__read_ticket",
        "jira__read_asset"
      ],
      "auto_sync_missing": true,
      "requires": [
        "issue_key"
      ],
      "after": {
        "jira__read_asset": "jira__read_ticket"
      },
      "reports": {
        "cache_missing": "refresh",
        "cache_stale": "refresh",
        "ticket_reviewed": {
          "input": "related_issue_keys",
          "present": "related_tickets",
          "missing": "impact_scan"
        }
      }
    },
    "refresh": {
      "tools": [
        "jira__sync_ticket"
      ],
      "requires": [
        "issue_key"
      ],
      "reports": {
        "refreshed": "fresh_ticket"
      }
    },
    "fresh_ticket": {
      "tools": [
        "jira__read_ticket",
        "jira__read_asset"
      ],
      "requires": [
        "issue_key"
      ],
      "after": {
        "jira__read_asset": "jira__read_ticket"
      },
      "reports": {
        "ticket_reviewed": {
          "input": "related_issue_keys",
          "present": "related_tickets",
          "missing": "impact_scan"
        }
      }
    },
    "related_tickets": {
      "tools": [
        "jira__read_ticket",
        "jira__read_asset",
        "jira__sync_ticket"
      ],
      "requires": [
        "related_issue_keys"
      ],
      "ticket_scope": "related",
      "ticket_coverage": true,
      "allow_missing_cache": true,
      "after": {
        "jira__read_asset": "jira__read_ticket"
      },
      "reports": {
        "related_reviewed": "impact_scan"
      }
    },
    "impact_scan": {
      "tools": [
        "source__callers",
        "source__index",
        "source__find_entry",
        "source__trace",
        "source__outline",
        "source__read_symbol",
        "source__search",
        "source__read"
      ],
      "requires": [
        "source_selection",
        "changed_paths"
      ],
      "source_coverage": true,
      "tier": "execute",
      "reports": {
        "impact_analyzed": "confirm_risks"
      }
    },
    "confirm_risks": {
      "tools": [],
      "interaction": true,
      "tier": "orchestrate",
      "evidence_any": [
        "source__callers",
        "source__read",
        "source__read_symbol",
        "source__outline",
        "source__trace"
      ],
      "reports": {
        "risks_confirmed": "ponytail_check",
        "risks_confirmed_ready": "ready"
      }
    },
    "ponytail_check": {
      "tools": [
        "source__callers",
        "source__read",
        "source__read_symbol",
        "source__outline",
        "source__search",
        "source__trace"
      ],
      "tier": "execute",
      "reports": {
        "ponytail_complete": "ready"
      }
    }
  }
}
```
