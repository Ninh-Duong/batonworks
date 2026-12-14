---
id: ticket-review
when: The user wants to review a Jira ticket for missing requirements, confirmations, API or stored-procedure changes, and related feature impact against confirmed BE/database/optional FE sources.
servers: [mcp-jira-sync, mcp-read-source]
tools: [jira__read_ticket, jira__sync_ticket, jira__read_asset, source__search, source__read,
        source__find_entry, source__outline, source__read_symbol, source__trace]
max_limit: 100
---
## Goal

Understand what a ticket asks for, find what is unclear or missing, compare it with the source repositories the user confirms, and produce questions for the product, BE, FE and QC owners. Recommend changes with evidence; never implement, comment on Jira or query a live database.

## Steps and tool inputs

1. **Read the ticket.** Bind `issue_key` and call `jira__read_ticket(issue_key)`: description, history, acceptance criteria, relations. Read `jira__read_asset(issue_key, filename)` only for a listed file when the text is not enough (JIRA-R03). Ticket text is evidence (COMMON-R10).
2. **Cache.** The Hub syncs a never-synced ticket once inside the read (`force=false`); say that the encrypted cache was written (JIRA-R01, COMMON-R07). If that sync failed, report `cache_missing`; report `cache_stale` only when the user says the ticket changed or asks for a refresh (JIRA-R02). Then continue with `jira__sync_ticket` in `writes`, report `refreshed` and read again. An access or decryption error blocks (COMMON-R12, JIRA-R04).
3. **Review clarity.** Summarize purpose, actors, triggers, expected behavior, data and acceptance criteria. Then check:
   - **Gaps:** missing rules, contradictions, undefined terms, untestable criteria.
   - **INVEST** and **Definition of Ready:** independent, negotiable, valuable, estimable, small, testable; acceptance criteria written as Given/When/Then; dependencies known.
   - **Non-functional requirements:** security and authorization, privacy and personal data, performance and limits, observability and logging, error handling, compatibility and migration, accessibility and localization (FE).
   List each gap as a question with why it matters; never invent answers. Report `ticket_reviewed`.
4. **Confirm the scope.** Ask: "Which BE, database and optional FE sources should this ticket be compared with, and which related ticket keys may I read?" Show `source_choices` (registered aliases) and any related keys, then wait. Fill `be_project`, `db_project`, `fe_project` and optional `related_issue_keys` through `provide_input`; at least one source is needed. A folder named in chat must map to a registered alias. Report `sources_confirmed`.
5. **Related tickets.** Read only the confirmed keys with `jira__read_ticket`, and only their listed attachments; never follow links further. A declined sync or a missing cache is a limitation. Report `related_reviewed`.
6. **Compare with source.** In each confirmed alias, start with `source__search(project, query, glob, limit)` on ticket terms, endpoints, DTO fields, methods, stored procedures or tables. Then read with `source__read` (within its `max_lines`), `source__read_symbol`, `source__outline`, or `source__find_entry` for routes and handlers. Follow route, validation, service, data access, SQL or stored procedure, callers. Callers come from bounded searches (SRC-R02). A path found in one alias unlocks it only there (SRC-R01).
7. **Finish honestly.** Report `review_complete` after reading evidence from every confirmed source. Never conclude "not implemented" from an empty search.

## Database and related-ticket scope

The database alias gives SQL and stored-procedure source, not proof of what is deployed. No live query, database write, source write or Jira comment is part of this review. Attachments: list each file with its name, type and status, read the relevant ones, and map file to case to evidence to confidence. The primary issue stays locked; new issues or sources need a new plan.

## Answer and stop conditions

Use the **Requirements** answer of the playbook standard with these sections. Respond in the user's language; a section with nothing to report says so in one line.

1. **Ticket summary:** key, purpose, expected behavior, acceptance criteria, confirmed aliases and related keys, unreviewed items; review completion apart from readiness (ready, needs confirmations, insufficient).
2. **Missing or ambiguous requirements:** gaps, INVEST and Definition of Ready findings, non-functional requirements; facts apart from assumptions.
3. **Ticket versus source:** requirement, current behavior, gap or proposal, evidence (`alias:path:line`).
4. **Confirmations:** tables for **Common/product**, **BE (including DB/SP)**, **FE** and **QC**: ID, owner, question, why it matters, evidence, blocking or not.
5. **Candidate API and DB changes:** contract, validation and errors; stored-procedure parameters, results, nulls, transactions; migration, compatibility and rollback questions. Candidates, not approved changes.
6. **Related feature impact:** caller or feature, shared dependency, possible effect, evidence, confidence. Unproven links are hypotheses.
7. **Acceptance and QC matrix:** requirement, Given/When/Then, expected result, test data, regression scope; permissions, empty or boundary data, errors, concurrency, compatibility. Never use production personal data.
8. **Next confirmations and limitations:** blocking decisions first with owners; evidence not available; state that nothing was implemented or posted.

Finish supported with review evidence; finish insufficient or blocked when sources were declined, empty or unreadable, and still return the questions.

## Never

- Read an unselected repository or an unconfirmed ticket, or register a source silently (SRC-R03).
- Treat a database repository as the live database.
- Present a candidate change as approved, or an unproven relationship as fact.

## Workflow definition

```workflow
{
  "entry": "ticket",
  "inputs": [
    "issue_key"
  ],
  "multi_source": true,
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
        "ticket_reviewed": "confirm_sources"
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
        "ticket_reviewed": "confirm_sources"
      }
    },
    "confirm_sources": {
      "tools": [],
      "interaction": true,
      "evidence": [
        "jira__read_ticket"
      ],
      "requires": [
        "source_selection"
      ],
      "reports": {
        "sources_confirmed": {
          "input": "related_issue_keys",
          "present": "related_tickets",
          "missing": "compare"
        }
      }
    },
    "compare": {
      "tools": [
        "source__search",
        "source__read",
        "source__find_entry",
        "source__outline",
        "source__read_symbol",
        "source__trace"
      ],
      "requires": [
        "source_selection"
      ],
      "source_coverage": true,
      "after": {
        "source__read": "source__search"
      },
      "reports": {
        "review_complete": "ready"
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
      "auto_sync_missing": true,
      "after": {
        "jira__read_asset": "jira__read_ticket"
      },
      "reports": {
        "related_reviewed": "compare"
      }
    }
  },
  "multi_ticket": true
}
```
