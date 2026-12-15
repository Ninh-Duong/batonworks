# Template child MCP

A compliant child of the [Batonworks Child Protocol v1](../../docs/child-protocol.md) in one Python file, `server.py`. Copy this folder to start a new child.

| Tool | What it shows |
|---|---|
| `list_items` | A domain tool: a paged read (`kind: read`) whose result is a `batonworks.result/v1` envelope with `evidence` and `page.ref`. |
| `baton_describe` | The manifest: what each tool means (kind, capability, entities, limits). |
| `baton_health` | The `batonworks.health/v1` report: settings groups and the upstream connection. |
| `baton_fetch` | The next page of a cut result (`ref` and `cursor`); an unknown ref gives `error.kind: "not_found"`. |

To make it yours:

1. Replace `ITEMS` and `list_items` with your own tools, and keep each one's entry in `MANIFEST` in step with the tool list and its annotations (a read is `readOnlyHint: true`).
2. Return every result as the envelope; mark failures with `isError` and an `error.kind`.
3. Run `uv run python scripts/check_child.py --command "python server.py"` until it prints `child_check=PASS`, then register the child ([adding a child](../../docs/adding-a-child-mcp.md)).

`TEMPLATE_CHILD_MODE` breaks one rule on purpose (`bad_manifest`, `no_marker`, `bad_annotation`, `bad_envelope`), so the checker's tests can show each reason. The health gate (`scripts/health_check.py`) runs this template as a child and expects it `compliant`.
