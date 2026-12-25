---
id: jira-ticket-bug
when: The user gives a Jira issue key or URL for a bug and wants its cause.
servers: [mcp-jira-sync, mcp-sqlserver]
tools: [jira__read_ticket, jira__sync_ticket, jira__read_asset,
  sql__list_databases, sql__list_tables, sql__describe_table, sql__find_columns, sql__search_context,
  sql__get_object_context, sql__get_object_definition, sql__lookup_rows, sql__get_related_rows,
  sql__explain_select, sql__run_select]
needs: [logs]
includes: [log-errors]
report: investigation
---
## Goal

Find the cause of a Jira bug. This is an investigation, not a ticket summary.

## Steps and tool inputs

1. **Read the ticket first (`ticket`).** Ask for project, env and issue_key. `jira__read_ticket(issue_key)` reads the ticket and its history from the encrypted cache (JIRA-R01).
2. **Cache.** The Hub syncs a never-synced ticket once inside the read; say that the encrypted local cache was written (COMMON-R07). If that sync failed, report `cache_missing`. A cached ticket that looks old is used as it is (JIRA-R02); report `cache_stale` only when the user says it changed or asks for a refresh. Then continue with `jira__sync_ticket` in `writes`, call `jira__sync_ticket(issue_key, force=false)`, report `refreshed` and read again. An access or decryption error blocks (COMMON-R12, JIRA-R04).
3. **Attachments.** `jira__read_asset(issue_key, filename)` reads only files the ticket lists (JIRA-R03).
4. **Ticket facts.** Extract expected and actual behavior, reproduction steps, environment, rcid, service, time, and any stack trace or exception text. Take the change context from the history (status, reopen and field changes), and ask the user about deploys or configuration changes near the first report. List linked issues as related context; do not read them in this plan.
5. **Route.** Ask for missing facts instead of searching blindly, and confirm a proposed log time with the user (COMMON-R09). Then report:
   - `has_rcid`: bind `rcid` with `provide_input` and follow the log-errors playbook;
   - `has_service`: bind `service` and follow the log-errors playbook;
   - `has_code_reference`: a stack frame, class or method, or exact exception text, but no rcid or service: enter the source stage of log-errors with that text;
   - `has_data_reference`: the ticket names records (an ID, a customer, an entity) whose stored data can confirm or rule out the cause: enter the data stage.

   Log targets and the window are needed only when a log stage starts.
6. **Data (`data`, read-only SQL).** In the plan's `env` only (COMMON-R08):
   - find the table with `sql__search_context(env, query)`, `sql__find_columns(env, name_like)` or `sql__describe_table(env, database, table)` (SQL-R02);
   - read the named rows with `sql__lookup_rows(env, database, table, filters, limit)` or `sql__get_related_rows(env, database, table, key_value)`;
   - for what they cannot express, one narrow `sql__run_select(env, database, query, max_rows)` filtered by the ticket's keys, after `sql__explain_select(env, database, query)` on production (SQL-R01, SQL-R03).

   Then report `has_rcid`, `has_service`, `has_code_reference`, or `sufficient` when the data answers the question.

## Answer and stop conditions

Use the **Investigation** answer of the playbook standard. Add the issue key, the ticket facts used (expected, actual, reproduction, environment) and the linked issues. No rcid, service, code or data reference and no useful evidence: finish insufficient. Access or configuration errors: blocked.

## Never

- Read a linked or related ticket in this plan, or an attachment the ticket does not list.
- Use a different environment or project than the ticket and the user confirmed (COMMON-R08, COMMON-R16).
- Query SQL rows the ticket does not point to (SQL-R03).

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
    "log-errors"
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
        "has_rcid": "@log-errors",
        "has_service": "@log-errors",
        "has_code_reference": "log-errors.source",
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
        "has_rcid": "@log-errors",
        "has_service": "@log-errors",
        "has_code_reference": "log-errors.source",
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
        "sql__explain_select",
        "sql__run_select"
      ],
      "requires": [
        "env"
      ],
      "reports": {
        "has_rcid": "@log-errors",
        "has_service": "@log-errors",
        "has_code_reference": "log-errors.source",
        "sufficient": "ready"
      }
    }
  }
}
```
