---
id: service-errors
when: The user names a service (and maybe a time) and wants to know what is failing in it, without an rcid.
servers: [mcp-server-logs, mcp-read-source]
tools: [logs__list_ai_context_snapshots, logs__read_ai_context, logs__list_openobserve_services,
        logs__get_openobserve_service_logs, logs__find_openobserve_logs_by_rcid, source__search, source__read]
max_limit: 200
needs: [logs]
---
## Goal

Find what is failing in one service, in one confirmed environment and time window, and how big it is.

## Steps and tool inputs

1. **Scope.** Ask for project, env and an absolute since/until before any log read. Never infer a one-hour window or widen it on your own.
2. **Cache first.** `logs__list_ai_context_snapshots(env)`, then `logs__read_ai_context(snapshot, file, offset, limit)` when an export covers the window. Start with `SUMMARY.lhub`: its patterns carry counts and first/last-seen times. Report coverage from actual receipts.
3. **Service.** On a cache miss or insufficient cache with no service yet, `logs__list_openobserve_services(env, organization, stream, from, to)` with the plan's window lists the services with their counts. Ask the user when the name is ambiguous; fill the service once and report `service_selected`.
4. **Errors.** `logs__get_openobserve_service_logs(env, organization, stream, service, level, from, to, limit)` reads `level: "Error"` rows in the fixed window, with a `limit` within the plan's cap. These rows are a sample of the newest; their `total` is the sample size. For window-level counts, call `logs__list_openobserve_services` in this stage with the plan's window (counts per service and level).
5. **No errors.** Zero Error rows: report `no_errors` and read `level: "Warning"` once in the same window (timeouts and retries often log as warnings). Still nothing: finish insufficient; never change the window, service or environment on your own.
6. **Groups.** Group only the rows you received. Ask which group to follow when several fit. If one error row is not enough, report `need_request`, bind its rcid and read `logs__find_openobserve_logs_by_rcid` in the same targets and window.
7. **New or recurring.** Call a group new or recurring only from first/last-seen evidence in the cache. Otherwise say the baseline was not checked and propose a separate plan, which the user must approve, for an equal-length window just before `since`.
8. **Source.** Report `findings` with `needs_source` true or false. When needed, `source__search(project, query, limit)` then `source__read(project, path, start_line, max_lines)`; report `source_found` and `source_read`.
9. **Change context.** Note source `branch`, `commit` and `stale` flags; ask the user about deploys, configuration or flag changes near the first error.

## Answer and stop conditions

Use the **Investigation** answer of the playbook standard. Add the error groups: message, sample count, window count when read, first and last seen, new or recurring with its evidence. Report truncation and missing evidence. Stop after answering; access errors block.

## Never

- Present sample counts as totals.
- Read logs outside the plan's window, service or environment without a new, user-approved plan.
- Call a group new or recurring without first/last-seen evidence.

## Workflow definition

```workflow
{
  "entry": "cache_list",
  "inputs": [
    "project",
    "env"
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
        "cache_miss": {
          "input": "service",
          "present": "logs",
          "missing": "select_service"
        }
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
        "cache_insufficient": {
          "input": "service",
          "present": "logs",
          "missing": "select_service"
        },
        "need_source": "source_search",
        "sufficient": "ready"
      }
    },
    "select_service": {
      "tools": [
        "logs__list_openobserve_services"
      ],
      "requires": [
        "window",
        "log_target"
      ],
      "reports": {
        "service_selected": "logs"
      }
    },
    "logs": {
      "tools": [
        "logs__get_openobserve_service_logs",
        "logs__list_openobserve_services"
      ],
      "requires": [
        "service",
        "window",
        "log_target"
      ],
      "reports": {
        "no_errors": "warning_logs",
        "need_request": "request_logs",
        "need_source": "source_search",
        "sufficient": "ready"
      },
      "arguments": {
        "logs__get_openobserve_service_logs": {
          "level": "Error"
        }
      }
    },
    "warning_logs": {
      "tools": [
        "logs__get_openobserve_service_logs"
      ],
      "requires": [
        "service",
        "window",
        "log_target"
      ],
      "reports": {
        "need_request": "request_logs",
        "need_source": "source_search",
        "sufficient": "ready"
      },
      "arguments": {
        "logs__get_openobserve_service_logs": {
          "level": "Warning"
        }
      }
    },
    "request_logs": {
      "tools": [
        "logs__find_openobserve_logs_by_rcid"
      ],
      "requires": [
        "rcid",
        "window",
        "log_target"
      ],
      "reports": {
        "need_source": "source_search",
        "sufficient": "ready"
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
