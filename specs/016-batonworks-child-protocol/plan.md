# Implementation Plan: Batonworks Child Protocol (BCP) v1 and a health gate

**Spec**: [spec.md](spec.md) · **Research**: [research.md](research.md) · **Data model**: [data-model.md](data-model.md) · **Branch**: `feat/016-batonworks-child-protocol`

## Summary

The Hub stops knowing children by name. Each child declares its tools' meaning in a manifest (`baton_describe`), reports health (`baton_health`) and serves pages and evidence (`baton_fetch`); results use one envelope. The Hub validates the manifest at connect, keeps a registry keyed by exposed alias, puts each tool's meaning on the exposed tool (`meta["batonworks/tool"]`), and replaces every child-name comparison with a registry lookup. Legacy manifests in `contracts/<id>/manifest.json` keep today's children working until each migrates. A health gate (`scripts/health_check.py`) runs a real Hub against fake children after every phase.

## Technical context

- Python 3.12, `mcp` SDK (Client exposes `server_capabilities`; `Tool.meta`; `CallToolResult.structured_content`), `jsonschema>=4` (already a dependency), anyio/asyncio.
- Children: TypeScript (`@modelcontextprotocol/sdk`), Python (`mcp`), C# (`ModelContextProtocol`).
- Tests offline; Hub subprocesses use `BATONWORKS_PRIVATE_DIR` / `BATONWORKS_LOG_DIR`; every wait bounded.

## Plan check (AGENTS.md)

| Rule | How this plan keeps it |
|---|---|
| Module boundaries | `core/child_protocol.py` (vocabularies, schema loading, `Manifest`/`ToolMeaning`, validation, `normalize_result`) imports nothing from other parts. `hub/children/protocol_probe.py` and `hub/manifests.py` import `core` only. `agents` reads meaning through `core/tool_meta.py` from the tool's `meta`, never from `hub`. |
| Functions ≤ 50 lines | validation, probe and scope checks are split per field; scope rules become a table of small checkers. |
| Tunables in settings | `children.describeTimeoutSeconds` (reuses the `configStatusTimeoutSeconds` pattern), `children.protocolMode` (`legacy` allowed / `strict`), documented in `docs/settings.md`. |
| No blocking on the event loop | probe runs as a background task (like `ConfigSources.probe`); schema validation of a manifest happens there; result normalization is pure in-memory work. |
| Core never depends on extensions | nothing in `ext/` changes. |
| Docs with code | each phase updates `docs/child-protocol.md`, `docs/settings.md`, `docs/security-and-logging.md` (events), `docs/reference.md`, `docs/architecture.md`, `contracts/README.md`, `docs/adding-a-child-mcp.md` as it changes behavior; `check_docs.py` guards drift. |
| Tests for success and failure | every new module has a test file; the health gate adds end-to-end proof. |

## Design

### Standard files (P1)

- `docs/child-protocol.md`: the standard (handshake, reserved tools, manifest, envelope, vocabularies, versioning, behavior rules moved from `child-mcp-compatibility.md`, which keeps only Hub-side config notes and links here).
- `schemas/describe.v1.json`, `health.v1.json`, `fetch.v1.json`, `result.v1.json` (from [contracts/](contracts/)); `core/config.py` gets `SCHEMAS_ROOT`.
- `core/child_protocol.py`: `PROTOCOL_MAJOR = 1`, `RESERVED_TOOLS`, enums, `load_schema(name)`, `parse_manifest(payload) -> Manifest | ManifestError`, `check_against_tools(manifest, tools) -> list[str]` (missing tools, kind vs `readOnlyHint` mismatch, unknown `cache.sync_tool`), `normalize_result(result) -> NormalizedResult`.

### Probe and registry (P2, P3)

- `hub/children/protocol_probe.py`, `ProtocolProbe.probe(server_id, client, tools)`: read the marker from `client.server_capabilities.experimental`; if present and `baton_*` listed, call `baton_describe` and `baton_health {"check":"config"}` under `children.describeTimeoutSeconds`; else load `contracts/<id>/manifest.json` when `protocolMode` allows legacy. Writes `ChildProtocolState`, audits `child.protocol.accepted|rejected|changed`, never raises. The config-source report is taken from `baton_health.groups` when compliant; `ConfigSources` stays for legacy children until P12.
- `child_lifecycle.child_connected` / `child_tools_changed` schedule the probe; when it finishes it calls `_rebuild_child_routes`. A child with a legacy file routes immediately; others are `pending` until accepted.
- `hub/manifests.py`, `ManifestRegistry`: built in `_register_routes` from the routes and the accepted manifests; maps exposed alias → `ToolMeaning` + `server`. `_blocked_tool_reason` returns `protocol rejected` / `protocol pending`; `baton_*` names are never routed.
- `_public_tool` adds `meta["batonworks/tool"]`. Tool pins hash the manifest under `baton_describe`.
- `hub__status` and `GET /dashboard/api/status` gain `protocol` per child (`state`, `reason`, `protocol`).
- `contracts/<id>/manifest.json` for the five children, written from the R2 map; `scripts/check_rules.py` (which already checks contract folders) validates them against the schema and `config/hub.example.json`.

### Generic semantics (P4)

- `core/tool_meta.py`: replace the three name sets by `tool_meaning(tool)`, `is_cache_refresh(tool)` (`writes == "local_cache"`), `is_freshness(tool)`, `is_probe(tool)` (`kind == "check"` or `probe`), reading `meta["batonworks/tool"]` from a `Tool` or its dict form. `may_read_in_a_run` uses them.
- `server.py` probe timeout and `policy.py` continue-refresh check use the registry.
- `workflow_scope.check_scope(meaning, arguments, context, …)`: the prefix branches become one loop over `meaning.scope` with small checkers (`bind`, `window`, `limit`, `nonempty`, `enum`, `path_gate`, `requires_prior`); the `projects` / `issues` exceptions key on entities `project` / `issue_key`.
- `workflow.py`, `workflow_runtime.py`, `workflow_definition.py`: receipts take entity values from `meaning.entities`, evidence from `kind != "list"`, source evidence from `evidence` containing `file`, auto sync from `meaning.cache`, unlocked paths from `meaning.unlocks` (envelope evidence, or `legacy_parser: callers_tree` until P10).
- `agents/rules.py`: server IDs come from the offered tools' `meta.server`; `agents/readers.py` filters tools by `meta.server` and finds the sync tool from `cache.sync_tool`.
- Done when `grep` finds no child tool name or child prefix in `hub/planning`, `core/tool_meta.py`, `hub/server.py` and `agents/` (a repo test enforces it).

### Envelope and output tool (P5)

- `normalize_result` is applied in the call observer path that records receipts (`results/runtime.py`, `workflow_runtime.py`): envelope used as is, otherwise wrapped (`status` from `result_succeeded`, `page.total = null` when the text says truncated, no evidence).
- Receipts store `NormalizedResult` fields; evidence IDs prefixed `<server-id>:`.
- `full_results.py` / `hub__get_full_result`: when the stored result has `page.ref` and the child is compliant, fetch further pages with `baton_fetch` (bounded pages and bytes from existing result-store settings). Condense still skips results with an `outputSchema`; an envelope result with no `outputSchema` may be condensed on `data` only, keeping `status`, `page` and `evidence`.

### Conformance tools (P6)

- `templates/child-mcp/server.py` (+ `README.md`): smallest compliant child (stdio, `mcp` lowlevel server), one `read`, one `search`, one `cache_sync`, one `write`, one `check`; modes by environment for the health gate (`slow`, `hang`, `crash`, `huge`, `cache_missing`, `bad_manifest`, `no_marker`, `tool_change`).
- `scripts/check_child.py <server-id> | --command …`: connect, check marker, schemas, manifest vs `tools/list` and annotations, `baton_health config`, one `baton_fetch` with a bogus ref (expects `not_found`), an envelope from each `read`/`search`/`list` tool that needs no arguments beyond its schema's defaults; PASS/FAIL table, exit code.
- `scripts/smoke.py`: per-check `anyio.fail_after`, a duration column, `baton_health connection` for compliant children.

### Health gate (P0, extended in P2–P6)

`scripts/health_check.py`: writes a temporary private `hub.json` with fake children, starts the service on a free loopback port, connects over HTTP and through the stdio bridge, runs H1–H10 (spec FR-060) each under `anyio.fail_after`, prints a table and exits non-zero on failure. Until P6 the fakes are `tests/fake_stdio_child.py` extended with `FAKE_CHILD_SLOW_SECONDS`, `FAKE_CHILD_CRASH_ON`, `FAKE_CHILD_HUGE_BYTES`; P6 switches it to the template child. `--live <server-id>` uses the real child from the user's config (copy of its server entry only, no secrets read). `package_qc.py` runs it after the unit tests. A unit test in `tests/repo/test_health_check.py` covers table, exit code and case selection with a stubbed runner.

### Child migration (P7–P11)

Each repository, on a branch `feat/016-batonworks-child-protocol`:
1. Read its `AGENTS.md`/`CLAUDE.md`; follow its own checks.
2. Add the marker, `baton_describe` (manifest equal to the Hub's legacy file, moved into the child), `baton_health` (wrapping its `config_status` logic and its connection check), `baton_fetch` (pages of its own large results; `not_found` for unknown refs).
3. Return the envelope from every domain tool, keeping today's text as the summary block; keep tool names and inputs.
4. Tests for the three tools and the envelope; run its suite, `check_child.py <id>`, `health_check.py --live <id>`, `/ponytail-review`, commit.
Order: logs (TS) → jira (Py) → pr (TS) → source (Py, also replaces the callers text tree with `file` evidence) → sql (C#).

### Legacy removal (P12)

Delete `contracts/*/manifest.json`, `legacy_parser`, the `ConfigSources` probe of `config_status` (now `baton_health`), set `children.protocolMode` default `strict`; children drop `config_status` aliases. Update docs (`adding-a-child-mcp.md`, `child-mcp-compatibility.md`, `client-rules.md` if agent behavior changed, `AGENTS.md` table row "Add a child MCP" → "follow docs/child-protocol.md").

## Phases and gates

| Phase | Scope | ACs |
|---|---|---|
| P0 | Health gate on today's behavior; smoke timeouts | AC-8 (base) |
| P1 | Standard doc, schemas, `core/child_protocol.py` | AC-1 |
| P2 | Probe, states, registry, meta on tools, pins, status | AC-2, AC-3 (pending/rejected) |
| P3 | Legacy manifests + check | AC-4 |
| P4 | Remove child names from code | AC-5, AC-2 |
| P5 | Envelope normalization, `baton_fetch` in full results | AC-6 |
| P6 | Template child, `check_child.py`, smoke on `baton_health` | AC-7 |
| P7–P11 | logs, jira, pr, source, sql | AC-9 |
| P12 | Remove legacy, strict default, docs | AC-3, AC-10 |

Every code phase ends with four gates: (1) `uv run python scripts/run_tests.py --changed` (child repo: its tests); (1b) `uv run python scripts/health_check.py` (child phase: `--live <id>`); (2) `/ponytail-review` on the phase diff, fix valid findings; (3) `uv run python scripts/package_qc.py` (child: its checks + `check_child.py <id>`), then a local commit. While the shared service runs, use `uv run --no-sync`.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| P4 changes workflow behavior subtly | Legacy manifests are written from the R2 map before P4; existing workflow tests and the surface baseline must pass unchanged; H3 covers scope, sync and write refusal. |
| A probe delays routes for new children | Only children without a legacy file wait; probe timeout is a setting; `pending` answers fast like `reconnecting`. |
| Health gate flaky on slow machines | Generous deadlines per case, median of three for H5, the gate prints durations to see drift. |
| SDK differences in child languages | Marker and `structuredContent` are plain MCP fields; checker validates the wire result, not the SDK. |
| Child repos have their own rules and CI | Each phase reads and follows the child's AGENTS.md; nothing is pushed. |
| Surface baseline churn | Only the declared additions (status fields, events, settings, tool `_meta`) are accepted, in the phase that adds them. |
