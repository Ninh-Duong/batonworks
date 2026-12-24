---
id: rcid-bug
when: The user gives an rcid, request ID, or correlation ID and wants to know why that request failed.
servers: [mcp-server-logs, mcp-read-source]
tools: [logs__list_ai_context_snapshots, logs__read_ai_context, logs__find_openobserve_logs_by_rcid,
        logs__get_openobserve_service_logs, source__search, source__read]
max_limit: 200
needs: [logs]
---
## Goal

Explain one request failure with bounded log evidence and the relevant source code.

## Steps and tool inputs

1. **Scope.** Ask for project, env, rcid and an absolute time window (COMMON-R08, COMMON-R09). Fill missing values once with `hub__workflow provide_input` and keep the confirmed scope fixed.
2. **Cache first.** `logs__list_ai_context_snapshots(env)`; report `cache_hit` or `cache_miss` with its receipt (LOGS-R02, COMMON-R06).
3. **Cache hit.** `logs__read_ai_context(snapshot, env, file, offset, limit)` reads the matching export (LOGS-R01, LOGS-R04). Report `cache_insufficient`, or `findings` with `needs_source` true or false.
4. **Cache miss.** `logs__find_openobserve_logs_by_rcid(env, organization, stream, field, rcid, from, to, limit)` with the plan's targets and window and a `limit` within the plan's cap (LOGS-R05). No match: finish insufficient; a wider window is the user's call (COMMON-R16).
5. **Request without an error.** Report `request_without_error`, bind the service seen in those rows, then `logs__get_openobserve_service_logs` with `level: "Warning"`, the same targets and window and a `limit` within the plan's cap.
6. **Timeline.** Order the rows you used by UTC timestamp and service; this becomes the timeline in the answer.
7. **Source.** When code explains the failure, report `findings` with `needs_source: true`. `source__search(project, query, limit)` finds the method or exception from the stack; report `source_found`. `source__read(project, path, start_line, max_lines)` reads small pieces around the match (SRC-R01); report `source_read`.
8. **Change context.** Note the `branch` and `commit` that source results report, and any `stale` file. No tool shows deploys or configuration changes: when the cause is unclear, ask the user whether a deploy, configuration or flag change happened near the failure time.

## Answer and stop conditions

Use the **Investigation** answer of the playbook standard. Name the rcid, the failing service and timestamp, and the `alias:path:line` of the code that fails. Stop reading logs once the evidence is sufficient. Finish supported only at `ready`; otherwise insufficient or blocked.

## Never

- Infer or widen the window, or change the environment (COMMON-R08, COMMON-R09).
- Read a source path that no search returned and the user did not give (SRC-R01).
- Treat a truncated result as the full population (COMMON-R15, LOGS-R05).

## Workflow definition

```workflow
{
  "entry": "cache_list",
  "inputs": [
    "project",
    "env",
    "rcid"
  ],
  "nodes": {
    "cache_list": {
      "tools": [
        "logs__list_ai_context_snapshots"
      ],
      "requires": [
        "window",
        "log_target"
      ],
      "reports": {
        "cache_hit": "cache_read",
        "cache_miss": "logs"
      }
    },
    "cache_read": {
      "tools": [
        "logs__read_ai_context"
      ],
      "requires": [
        "window",
        "log_target"
      ],
      "reports": {
        "cache_insufficient": "logs",
        "need_source": "source_search",
        "sufficient": "ready"
      }
    },
    "logs": {
      "tools": [
        "logs__find_openobserve_logs_by_rcid"
      ],
      "requires": [
        "window",
        "log_target"
      ],
      "reports": {
        "request_without_error": "related_logs",
        "need_source": "source_search",
        "sufficient": "ready"
      }
    },
    "related_logs": {
      "tools": [
        "logs__get_openobserve_service_logs"
      ],
      "requires": [
        "service",
        "window",
        "log_target"
      ],
      "reports": {
        "need_source": "source_search",
        "sufficient": "ready"
      },
      "arguments": {
        "logs__get_openobserve_service_logs": {
          "level": "Warning"
        }
      }
    },
    "source_search": {
      "tools": [
        "source__search"
      ],
      "requires": [
        "project"
      ],
      "reports": {
        "source_found": "source_read",
        "answered": "ready"
      }
    },
    "source_read": {
      "tools": [
        "source__read"
      ],
      "requires": [
        "project"
      ],
      "reports": {
        "source_read": "ready"
      }
    }
  }
}
```
