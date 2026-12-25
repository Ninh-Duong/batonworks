---
id: log-errors
when: The user gives an rcid, request ID or correlation ID, or names a service (and maybe a time), and wants to know what failed and why.
servers: [mcp-server-logs, mcp-read-source]
tools: [logs__list_ai_context_snapshots, logs__read_ai_context, logs__find_openobserve_logs_by_rcid,
        logs__get_openobserve_service_logs, logs__list_openobserve_services,
        source__locate, source__search, source__read_symbol, source__read]
max_limit: 200
needs: [logs]
report: investigation
---
## Goal

Explain what is failing, for one request (an rcid) or one service, in one confirmed environment and time window, with bounded log evidence and the code behind it.

## Steps and tool inputs

1. **Scope.** Ask for the project, env and an absolute time window (COMMON-R08, COMMON-R09), plus the rcid or the service when the user has one. Fill a missing value once with `hub__workflow provide_input`.
2. **Cache first (`cache_list`).** `logs__list_ai_context_snapshots(env)`. Report `cache_hit` when an export covers the request or service and the window, else `cache_miss` (LOGS-R02).
3. **Cache hit (`cache_read`).** `logs__read_ai_context(snapshot, env, file, offset, limit)`: the request's `rcid/` file for an rcid (LOGS-R04); `SUMMARY.lhub` first for a service, because its patterns carry counts and first/last-seen times. Report `sufficient`, `need_source` or `cache_insufficient`.
4. **Logs (`logs`).** Use the plan's targets and window and a `limit` within the plan's cap; the rows are a sample (LOGS-R05, COMMON-R15). Start from what the user gave:
   - an rcid: `logs__find_openobserve_logs_by_rcid(env, organization, stream, field, rcid, from, to, limit)`;
   - a service: `logs__get_openobserve_service_logs(env, organization, stream, service, level: "Error", from, to, limit)`;
   - neither: `logs__list_openobserve_services(env, organization, stream, from, to)` (LOGS-R03), then ask the user which service and bind it with `provide_input`. The same call gives the window counts of a service.

   In this stage you may also bind the service seen in the request's rows, or the rcid of the error to follow, and read it. Report `sufficient`, `need_source`, or `no_errors` when the rows hold no error. No row at all for an rcid: finish insufficient.
5. **No errors (`warnings`).** Bind the service if it is still missing, then `logs__get_openobserve_service_logs(env, organization, stream, service, level: "Warning", from, to, limit)`: timeouts and retries often log as warnings. Follow one request with `logs__find_openobserve_logs_by_rcid`. Report `sufficient` or `need_source`. Still nothing: finish insufficient; a wider window is the user's call (COMMON-R16).
6. **Groups and timeline.** Group only the rows you received, and ask which group to follow when several fit. Order the rows you used by UTC timestamp and service. Call a group new or recurring only from first/last-seen evidence in the cache; otherwise say that the baseline was not checked.
7. **Source (`source`).** `source__locate(project, env, text)` turns a stack trace or exception text into the methods that raised it. Without one, `source__search(project, env, query, glob, limit)` finds the method or message. Read with `source__read_symbol(project, env, symbol)`, or `source__read(project, env, path, start_line, max_lines)` around the match (SRC-R01). Report `answered`.
8. **Change context.** Note the `branch`, `commit` and `stale` flag of the source results. No tool shows deploys or configuration changes: when the cause is unclear, ask the user about one near the first error.

## Answer and stop conditions

Use the **Investigation** answer of the playbook standard. For a request, name the rcid, the failing service and timestamp, and the `alias:path:line` that fails. For a service, add the error groups: message, sample count, window count when read, first and last seen, new or recurring with its evidence. Stop reading once the evidence is sufficient. Finish supported only at `ready`; otherwise insufficient or blocked.

## Never

- Infer or widen the window, or read another service or environment than the plan's (COMMON-R08, COMMON-R09, COMMON-R16).
- Present a sample or a truncated result as a total (COMMON-R15, LOGS-R05).
- Read a source path that no source tool returned and the user did not give (SRC-R01).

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
        "need_source": "source",
        "sufficient": "ready"
      }
    },
    "logs": {
      "tools": [
        "logs__find_openobserve_logs_by_rcid",
        "logs__get_openobserve_service_logs",
        "logs__list_openobserve_services"
      ],
      "requires": [
        "window",
        "log_target"
      ],
      "arguments": {
        "logs__get_openobserve_service_logs": {
          "level": "Error"
        }
      },
      "reports": {
        "no_errors": "warnings",
        "need_source": "source",
        "sufficient": "ready"
      }
    },
    "warnings": {
      "tools": [
        "logs__get_openobserve_service_logs",
        "logs__find_openobserve_logs_by_rcid"
      ],
      "requires": [
        "service",
        "window",
        "log_target"
      ],
      "arguments": {
        "logs__get_openobserve_service_logs": {
          "level": "Warning"
        }
      },
      "reports": {
        "need_source": "source",
        "sufficient": "ready"
      }
    },
    "source": {
      "tools": [
        "source__locate",
        "source__search",
        "source__read_symbol",
        "source__read"
      ],
      "requires": [
        "project"
      ],
      "reports": {
        "answered": "ready"
      }
    }
  }
}
```
