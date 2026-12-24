# SQL Server MCP skills

How to use this child's tools well. The rules are in [rules.md](rules.md).

## Tools

All tools are read-only (`readOnlyHint=true`). Results are one text block of compact JSON; a failure sets the error flag. Every tool accepts an optional `env` (`dev`, `stg`, `prod`; defaults to `default_env`), and the Hub policy enforces `env` matching `plan.env`.

- `sql__check_connection`: connectivity, server version, `write_capable`, `env`, `server_alias`, and where each config group came from (`config_source`: `env|hub|local|default|unset`). Read-only. Input: optional `env`. Output: `{success, connected, elapsed_ms, server_version, write_capable, warnings[], config_source{}, env?, server_alias?}`.
- `sql__list_databases`: databases the MCP may query. Input: none. Output: `{databases[{name, state, has_access, is_system}], ...}`.
- `sql__list_tables`: tables and views with approximate row counts. Input: `database`, optional `schema`, `name_like`, `limit`.
- `sql__describe_table`: columns, foreign keys in both directions, indexes, triggers. Input: `database`, `table`.
- `sql__find_columns`: which tables hold a column. Input: `name_like`, optional `database` (omit to search all allowed databases), `limit`.
- `sql__lookup_rows`: rows of one table without writing SQL. Input: `database`, `table`, optional `filters[{column, op, value}]`, `order_by`, `columns`, `limit`. Output includes the generated `sql`.
- `sql__get_related_rows`: one row and its parent/child rows through foreign keys. Input: `database`, `table`, `key_value`, optional `key_column`, `depth` (1-2), `rows_per_relation`.
- `sql__run_select`: one free-form `SELECT`. Input: `database`, `query`, optional `max_rows`. Anything that is not a single SELECT is rejected before reaching the server.
- `sql__explain_select`: estimated execution plan, not executed. Input: `database`, `query`.
- `sql__get_object_definition`: source of a view, procedure, function or trigger. Input: `database`, `name`.
- `sql__search_context`, `sql__get_object_context`, `sql__check_schema_drift`: search and read the child's offline schema snapshot (`ai-context/`, built by the child's command line `scan`) and compare it with the live databases. Without a snapshot, or for an object that is not in it, they return an error result; zero search matches is a success. `sql__check_schema_drift` takes an optional `database`; without it, it checks every allowed online database, which is slower.

Bounds: rows 1-1000 (default 100), 2,000 characters per cell, 200,000 characters per response. Columns named like `password`, `token`, `secret`, `salt`, `hash`, `api_key` are returned as `***`. Check `truncated` and filter by key or date instead of reading whole tables.

Access groups the user can turn off per environment: `data` (can return row values) is `sql__lookup_rows`, `sql__get_related_rows`, `sql__run_select`, `sql__explain_select`, `sql__search_context` and `sql__get_object_context` (a snapshot can hold sampled column values); every other tool is `schema`. With `data` off, learn the structure with `sql__list_tables`, `sql__find_columns` and `sql__describe_table`. The two snapshot tools refuse a `server_alias` that is not the one of the given `env`; omit it.

## Using the tools well

- Start with `sql__list_databases`, then learn the schema from the offline snapshot or the catalog tools ([SQL-R02](rules.md)); T-SQL bounds a query with `TOP`, not `LIMIT`.
- A query on production runs with `READ UNCOMMITTED` and a 3 s lock timeout by default; a large unfiltered scan can still be slow, so use `sql__explain_select` first.
- `write_capable: true` is a warning about the login, not about this MCP, which still cannot write; ask the owner for the read-only login described in the child's `docs/readonly-login.sql`.
