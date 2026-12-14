# SQL Server MCP rules

Rules for every agent that reads data through `mcp-sqlserver`. The common rules in [rules/common.md](../../rules/common.md) apply too.

- **SQL-R01** MUST treat every result as real business data, quote only what the finding needs, and NEVER copy personal data into a ticket, a pull request, a log or a file.
- **SQL-R02** MUST learn the schema before reading data with `sql__search_context`, `sql__find_columns` or `sql__describe_table`, then use `sql__lookup_rows` or `sql__get_related_rows`, and use `sql__run_select` only for what they cannot express.
- **SQL-R03** MUST bound every query by a key or a date and check `truncated` instead of reading whole tables, and MUST run `sql__explain_select` first for a query on production.
