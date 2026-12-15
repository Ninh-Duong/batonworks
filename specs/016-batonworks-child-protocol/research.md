# Research: Batonworks Child Protocol v1

## R1. What the SDK gives us

- `mcp.Client.server_capabilities` exposes the child's `initialize` capabilities, so the Hub reads `experimental["batonworks"]["protocol"]` without a new call.
- `mcp.types.Tool` has a `meta` field (`_meta` on the wire). The Hub can put a tool's declared meaning on the exposed `Tool`, so flow agents (which may not import `hub`) read it from `hub.list_tools()` through a leaf helper in `core/tool_meta.py`.
- `CallToolResult` has `structured_content`, so the envelope travels as structured content with a text summary block beside it.

Decision: the meaning goes on the exposed tool as `meta["batonworks/tool"] = {kind, writes, cache, entities, scope, evidence, server}`; there is no second channel.

## R2. Where the Hub names child tools today (the P4 map)

| Code | What it hard-codes | Manifest field that replaces it |
|---|---|---|
| `core/tool_meta.py` `CACHE_SYNC_TOOLS` | tools that refresh an encrypted local cache | `writes: "local_cache"` (any kind) |
| `core/tool_meta.py` `CONTINUE_REFRESH_TOOLS` | cache syncs + `pr__get_pr_sync_status` | `writes: "local_cache"` or `freshness: true` |
| `core/tool_meta.py` `PROBE_TOOLS` | connection checks and org discovery get the short timeout | `kind: "check"` or `probe: true` |
| `agents/rules.py` `FAMILY_SERVERS` | family → server ID | `server` in the tool's meta (from routes) |
| `agents/readers.py` `SYNC_TICKET`, family prefix filter | the one sync tool, tools of a family | `cache.sync_tool`; tools whose meta `server` is the agent's child |
| `workflow_scope.check_scope` prefix branches | `source__`, `pr__`, `jira__`, logs tool sets | `scope.bind` (arguments that must equal the plan's), `scope.window`, `scope.limit`, `scope.nonempty`, `scope.enum`, `scope.path_gate` |
| `workflow_scope` `projects`/`issues` exceptions | multi-source projects and confirmed related tickets | entity `project` / `issue_key` with a plan-provided allowed set |
| `workflow_scope.tree_paths` (`source__callers`) | text tree that unlocks reads | `evidence: ["file"]` with `unlocks: "file_path"`; legacy manifests use `legacy_parser: "callers_tree"` until the source child returns envelope evidence |
| `workflow_scope._extract_paths` (`matches`, `callers`, `frames`) | structured paths | envelope `evidence[].ref` of type `file` |
| `workflow_definition.SOURCE_EVIDENCE_TOOLS` | reads that count as source evidence | `kind: "read"` + `evidence` includes `file` |
| `workflow.py` `jira__read_ticket` receipts | which ticket was read | receipt entity `issue_key` from the tool's `entities` |
| `workflow.py` `jira__read_asset` / `jira__sync_ticket` related scope | assets need a prior read; sync of related tickets | `scope.requires_prior: "issue_key"`; `writes: "local_cache"` + entity `issue_key` |
| `workflow.py` evidence test (not `list_ai_context_snapshots`, `list_synced_prs`) | listings are not evidence | `kind: "list"` |
| `workflow_runtime` `jira__read_ticket` → `jira__sync_ticket` auto sync | cache-miss recovery | `cache.missing_error` + `cache.sync_tool` |
| `workflow_runtime` `pr__` revision, `file_id`, `source__` project, `jira__` issue | receipt fields | `entities` + envelope `revision` |
| `policy.py` `source__` multi-source branch | project scope in multi-source plans | entity `project` |
| `server.py` probe timeout by `PROBE_TOOLS` | short timeout | `kind: "check"` / `probe: true` |

The `level in {Error, Warning}` rule of the two log readers becomes `scope.enum: {"level": ["Error", "Warning"]}` in the logs manifest; the max limit stays the playbook's.

## R3. Registration timing

Routes are rebuilt synchronously in `child_connected`; the config probe runs in the background. Decision: a child with a legacy manifest routes at once (state `legacy`); a child without one routes only after the probe accepts it (state `pending` until then, calls answer "connecting"). The probe then calls `_rebuild_child_routes`. `_blocked_tool_reason` already exists to hold back a tool, and is the hook for `rejected`.

## R4. Tool pins

`hub/tool_pins.py` hashes each tool definition. Decision: the manifest is hashed under the reserved tool name `baton_describe`, so a change is audited like a tool change and `enforce` holds it until accepted.

## R5. Health gate harness

`tests/fake_stdio_child.py` already supports a hanging initialize and a tool change. Existing tests start Hub subprocesses with `BATONWORKS_PRIVATE_DIR` / `BATONWORKS_LOG_DIR`. Decision: `scripts/health_check.py` writes a temporary private `hub.json` naming fake children (the template child with mode variables), starts `python -m batonworks.app.service` (the same entry point `batonctl` uses) on a free loopback port, connects with `mcp.Client` over Streamable HTTP and through the stdio bridge, and runs the cases with `anyio.fail_after`. It reads the service token from the temporary private folder in process and never prints it.

## R6. Child repositories

| Repo | Language | Has `config_status` | Test command (confirm in its AGENTS.md at the phase start) |
|---|---|---|---|
| `mcp-server-logs` | TypeScript | yes | its `npm test` |
| `mcp-jira-sync` | Python | no | its `uv run pytest` |
| `mcp-pr-companion` | TypeScript | yes | its `npm test` |
| `mcp-read-source` | Python | no | its `uv run pytest` |
| `mcp-sqlserver` | C# | yes | its `dotnet test` |

Each phase reads that repository's AGENTS.md first and uses its own commands.

## R7. Alternatives rejected

- Forcing a text (`.txt`) result format: loses structure and forces parsing per child.
- A Hub adapter per child: the problem this feature removes.
- A translating proxy per outside child: one more process per child to run and secure.
