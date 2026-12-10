---
id: jira-ticket-bug
when: The user gives a Jira issue key or URL for a bug and wants its cause.
servers: [mcp-jira-sync, mcp-sqlserver]
tools: [jira__read_ticket, jira__sync_ticket, jira__read_asset,
  sql__list_databases, sql__list_tables, sql__describe_table, sql__find_columns, sql__search_context,
  sql__get_object_context, sql__get_object_definition, sql__lookup_rows, sql__get_related_rows, sql__run_select]
needs: [logs]
includes: [rcid-bug, service-errors]
---
## Goal

Find the cause of a Jira bug. This is an investigation, not a ticket summary.

## Steps and tool inputs

1. **Read the ticket first.** Ask for project, env and issue_key. `jira__read_ticket(issue_key)` reads the ticket and its history from the encrypted cache; it comes before any sync or attachment read.
2. **Cache.** A never-synced ticket is synced once by the Hub inside the read (`jira__sync_ticket(issue_key, force=false)`); tell the user the encrypted local cache was written. If the cache is stale or that sync failed, report `cache_missing` or `cache_stale` with the receipt, ask permission, and continue with `jira__sync_ticket` in `writes`. After `refreshed`, read the ticket again. `force=true` needs a separate explicit request. Never refresh to get around an access or decryption error.
3. **Attachments.** `jira__read_asset(issue_key, filename)` reads only files the ticket lists. Map each file to the case it supports by name, content and ticket references; label uncertain readings.
4. **Ticket facts.** Extract expected and actual behavior, reproduction steps, environment, rcid, service, time, and any stack trace or exception text. List linked issues (parent, subtasks, links) as related context; do not read them in this plan.
5. **Change context.** Use the ticket history (status, reopen and field changes) and linked issues; ask the user about deploys or configuration changes near the first report.
6. **Route.** Fill only missing context through `provide_input`, and confirm a proposed log time with the user. Then report:
   - `has_rcid`: enter the rcid-bug workflow;
   - `has_service`: enter the service-errors workflow;
   - `has_code_reference`: a stack frame, class or method, or exact exception text, but no rcid or service; enter the source search of service-errors. Use the most specific application frame or the exact exception text as the query.
   - `has_data_reference`: the ticket names records (an ID, a customer, an entity) whose stored data can confirm or rule out the cause; enter the data stage.
7. **Data (read-only SQL).** In the plan's `env` only. Find the table first (`sql__search_context`, `sql__find_columns`, `sql__describe_table`), then read the named rows with `sql__lookup_rows`, `sql__get_related_rows` or one narrow `sql__run_select` filtered by the ticket's keys. Never select whole tables. Then report `has_rcid`, `has_service`, `has_code_reference`, or `sufficient` when the data answers the question.

   Ask for missing facts instead of searching blindly. Log targets are needed only when a logs stage starts.

## Answer and stop conditions

Use the **Investigation** answer of the playbook standard. Add the issue key, the ticket facts used (expected, actual, reproduction, environment) and the linked issues. No rcid, service or code reference and no useful evidence: finish insufficient. Access or configuration errors: blocked.

## Never

- Read a linked or related ticket in this plan.
- Use a different environment or project than the ticket and the user confirmed, without a new plan.
- Read an attachment the ticket does not list.
- Query SQL rows the ticket does not point to, or query another environment than the plan's.

## Workflow definition

```workflow
{
  "entry": "ticket",
  "inputs": [
    "project",
    "env",
    "issue_key"
  ],
  "subflows": [
    "rcid-bug",
    "service-errors"
  ],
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
      "reports": {
        "cache_missing": "refresh",
        "cache_stale": "refresh",
        "has_rcid": "@rcid-bug",
        "has_service": "@service-errors",
        "has_code_reference": "service-errors.source_search",
        "has_data_reference": "data"
      },
      "after": {
        "jira__read_asset": "jira__read_ticket"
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
      "reports": {
        "has_rcid": "@rcid-bug",
        "has_service": "@service-errors",
        "has_code_reference": "service-errors.source_search",
        "has_data_reference": "data"
      },
      "after": {
        "jira__read_asset": "jira__read_ticket"
      }
    },
    "data": {
      "tools": [
        "sql__list_databases",
        "sql__list_tables",
        "sql__describe_table",
        "sql__find_columns",
        "sql__search_context",
        "sql__get_object_context",
        "sql__get_object_definition",
        "sql__lookup_rows",
        "sql__get_related_rows",
        "sql__run_select"
      ],
      "requires": [
        "env"
      ],
      "reports": {
        "has_rcid": "@rcid-bug",
        "has_service": "@service-errors",
        "has_code_reference": "service-errors.source_search",
        "sufficient": "ready"
      }
    }
  }
}
```
