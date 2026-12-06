# Data Model: Workflow graph changes

Only additions; no stage or decision is renamed or removed.

## service-errors

- Node `logs`: tools add `logs__list_openobserve_services`; reports add `no_errors: "warning_logs"`.
- New node `warning_logs`:

```json
{
  "tools": ["logs__get_openobserve_service_logs"],
  "requires": ["service", "window", "log_target"],
  "reports": {"need_request": "request_logs", "need_source": "source_search", "sufficient": "ready"},
  "arguments": {"logs__get_openobserve_service_logs": {"level": "Warning"}}
}
```

## jira-ticket-bug

- Nodes `ticket` and `fresh_ticket`: reports add `has_code_reference: "service-errors.source_search"`.
- `includes`, `subflows`, `max_limit` and `needs` are unchanged.

## source-search

- Frontmatter tools add `source__find_entry`, `source__outline`, `source__read_symbol`, `source__trace`.
- Node `source_search`: tools `source__search`, `source__find_entry`.
- Node `source_read`: tools `source__read`, `source__outline`, `source__read_symbol`, `source__trace`.

## ticket-review

- Frontmatter tools and node `compare` add the four symbol tools; `after` keeps `source__read: source__search`.

## pr-review

- Frontmatter: servers `mcp-pr-companion`, `mcp-jira-sync`, `mcp-read-source`; tools add `jira__read_ticket`, `jira__read_asset`, `jira__sync_ticket` (only for the Hub's automatic first sync) and `source__search`, `source__find_entry`, `source__read`, `source__read_symbol`, `source__outline`, `source__trace`.
- Node `review`: reports add `check_ticket: "ticket"` and `check_impact: "impact"`; `review_complete` still targets `ready`.
- New node `ticket`: tools `jira__read_ticket`, `jira__read_asset`; requires `issue_key`; `auto_sync_missing`; `after` `jira__read_asset: jira__read_ticket`; reports `ticket_read: "ready"`, `check_impact: "impact"`.
- New node `impact`: the six source tools; requires `project`; reports `impact_checked: "ready"`.

## rcid-bug, change-review

- No graph change.

## Scope checks (Hub)

| Tool | New check | Refusal |
|---|---|---|
| `logs__list_openobserve_services` | `from`/`to` equal the plan window | `Use exactly the plan's absolute from/to window.` |
| `source__find_entry` | non-empty `query`; equal to the bound `query` when bound | `Supply the bound query; ask for missing context first.` |
