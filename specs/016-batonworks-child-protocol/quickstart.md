# Quickstart: build a child MCP for batonworks (BCP v1)

1. Copy `templates/child-mcp/` to a sibling folder `../<your-mcp>` and rename the domain tools.
2. Keep the three reserved tools: `baton_describe` returns your manifest (`schemas/describe.v1.json`), `baton_health` reports `config` without network and `connection` against your upstream, `baton_fetch` returns further pages and evidence by `ref`.
3. Optionally advertise `capabilities.experimental.batonworks = {"protocol": "1.0"}` in `initialize` (the Hub detects BCP by `baton_describe`).
4. Return every domain result as `structuredContent` in `schemas/result.v1.json`, plus one text summary; set `isError` on `status: "error"`.
5. Add a server entry and the tool allowlist to `config/private/hub.json` (see `docs/adding-a-child-mcp.md`).
6. Check it:

```powershell
uv run python scripts/check_child.py <server-id>
uv run python scripts/health_check.py --live <server-id>
```

Both print PASS/FAIL per check. `hub__status` then shows `protocol: compliant` for the child.

## Maintainer: the health gate

```powershell
uv run python scripts/health_check.py
```

Runs H1–H10 against fake children in under 60 s; `package_qc.py` runs it too.
