# Data model: Batonworks Child Protocol v1

All shapes are JSON. Schemas are in [contracts/](contracts/) and, after P1, in `schemas/` at the repo root.

## Handshake marker

A child is BCP when `tools/list` has `baton_describe`; its version is the manifest's `protocol` (`MAJOR.MINOR`, major 1). The `capabilities.experimental.batonworks` marker is optional (not delivered in the MCP 2026-07-28 discover handshake).

## Manifest (`baton_describe` result, `batonworks.describe/v1`)

| Field | Type | Meaning |
|---|---|---|
| `schema` | `"batonworks.describe/v1"` | fixed |
| `protocol` | string | same as the marker |
| `domain` | string | free word: `logs`, `tickets`, `code`, `data`, `pr`, … |
| `tools` | object | key = the child's own tool name (not the exposed alias); value = ToolMeaning |

### ToolMeaning

| Field | Type | Meaning |
|---|---|---|
| `kind` | enum `read` `list` `search` `check` `cache_sync` `write` | what the tool does; `list` results are not evidence; `check` gets the probe timeout |
| `capability` | string `<domain>.<verb>` | for discovery and the checker |
| `writes` | enum `local_cache` `local_files` `external` | present ⇒ write-capable for policy; only `local_cache` ⇒ allowed as a cache refresh in a run |
| `freshness` | bool | a freshness probe a continued plan may add (today `pr__get_pr_sync_status`) |
| `probe` | bool | short timeout though not a `check` (discovery listings) |
| `entities` | object arg → entity | which argument carries which scope key |
| `scope` | Scope | workflow constraints (below) |
| `evidence` | array of `log` `ticket` `file` `row` `pr` `asset` `snapshot` | evidence types the result may carry |
| `unlocks` | entity | evidence of this result allows later reads of that entity (`file_path`) |
| `cache` | `{missing_error: error kind, sync_tool: tool name}` | cache-miss recovery |
| `legacy_parser` | enum `callers_tree` | legacy manifests only; removed in P12 |
| `limits` | `{max_items: int}` | the child's own cap |

### Scope

| Field | Type | Enforced as |
|---|---|---|
| `bind` | array of entities | the argument must equal the plan's value for that entity |
| `window` | `{from: arg, to: arg}` | absolute window equal to the plan's |
| `limit` | arg name | integer from 1 to the playbook's max |
| `nonempty` | array of args | non-empty strings |
| `enum` | object arg → array | allowed values |
| `path_gate` | arg name | must be a discovered, bound or changed path |
| `bind_if_planned` | entity list | bound to the plan's value only when the plan names that entity |
| `requires_prior` | entity | a successful read with the same entity value in this plan |

## Health report (`baton_health` result, `batonworks.health/v1`)

Input `{"check": "config" | "connection"}`.

```json
{"schema": "batonworks.health/v1", "status": "ok|degraded|not_configured|unreachable",
 "groups": {"<group-id>": "env|hub|local|default|unset"},
 "upstream": "ok|unreachable|no_access|skipped"}
```

`config` never calls the network and reports `upstream: "skipped"`.

## Fetch input (`baton_fetch`)

`{"ref": string, "cursor"?: string, "fields"?: [string]}` → a result envelope.

## Result envelope (`batonworks.result/v1`)

| Field | Type | Meaning |
|---|---|---|
| `schema` | `"batonworks.result/v1"` | fixed |
| `status` | `ok` `empty` `partial` `error` | `partial` = truncated or some sources failed |
| `error` | `{kind, message}` | when `status` is `error`; kind from the fixed list |
| `data` | any JSON | the tool's own payload |
| `evidence` | array of `{id, type, ref, summary?}` | `id` unique in the result; `ref` a stable string |
| `page` | `{returned, total \| null, next_cursor?, ref?}` | `total: null` = unknown (a sample) |
| `scope` | object entity → value | what the child actually used |
| `revision` | string | a source revision (PR head, ticket version, git commit) |

## Hub-side types

- `ChildProtocolState` per server: `state` (`pending` `compliant` `legacy` `rejected`), `reason` (`ok`, `not_bcp`, `unsupported_protocol`, `invalid_manifest`, `manifest_tool_missing`, `annotation_mismatch`, `describe_failed`, `health_failed`), `protocol`, `manifest_hash`.
- `ManifestRegistry`: exposed alias → `ToolMeaning` (+ `server`), rebuilt with routes.
- `NormalizedResult`: the envelope fields the Hub records (status, error kind, evidence refs prefixed `<server-id>:`, page, revision, scope).

## Audit events (new)

`child.protocol.accepted` (server_id, state, protocol, tool_count), `child.protocol.rejected` (server_id, reason, detail names only), `child.protocol.changed` (server_id, old, new manifest hash prefix).
