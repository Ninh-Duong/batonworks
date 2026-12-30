# Batonworks Child Protocol (BCP) v1

This is the standard every child MCP follows to connect to batonworks. The Hub stays the same; a child that follows this page is connected, routed, scoped and read **without a change to Hub code**. A child is still a plain MCP server: BCP adds three tools that only the Hub calls, a manifest that says what each tool means, and one result envelope.

The machine-readable form is in [`schemas/`](../schemas/): `describe.v1.json`, `health.v1.json`, `fetch.v1.json`, `result.v1.json`. `src/batonworks/core/child_protocol.py` holds the fixed vocabularies and validates against them. Configuration sources and required settings stay in [child-mcp-compatibility.md](child-mcp-compatibility.md).

**Quickstart.** Copy [`templates/child-mcp/server.py`](../templates/child-mcp/server.py), a compliant child in one file, replace its sample tool, and run `uv run python scripts/check_child.py --command "python server.py"` until it prints `child_check=PASS` ([adding a child](adding-a-child-mcp.md#0-start-from-the-template-a-new-child)).

## 1. Handshake

A child follows BCP when its `tools/list` includes `baton_describe` (with `baton_health` and `baton_fetch`). The protocol version is the manifest's `protocol` field, `MAJOR.MINOR`: the Hub accepts major `1` with any minor and ignores manifest fields it does not know; any other major is rejected (`unsupported_protocol`).

A child may also advertise `{"capabilities": {"experimental": {"batonworks": {"protocol": "1.1"}}}}` in `initialize`. It is optional and informative only: the MCP 2026-07-28 discover handshake does not carry `experimental` capabilities to the client, so the Hub never depends on it.

After each connect and each `notifications/tools/list_changed`, the Hub calls a child's `baton_describe` and `baton_health` (`check: "config"`) in the background, each under `children.describeTimeoutSeconds`, validates both, and checks the manifest against `tools/list` and the annotations. While the Hub starts it waits for these probes (at most twice that timeout), so its first tool list already follows each child's settled state; after start the probe never delays a call. A child then has one protocol state:

| State | When | Routed |
|---|---|---|
| `pending` | it lists `baton_describe` and the probe is still running | no (calls are refused until it settles) |
| `compliant` | its manifest and health answer are valid and match its tools | the allowlisted tools its manifest describes, each with its meaning in `_meta["batonworks/tool"]` |
| `rejected` | its probe failed, or it does not list `baton_describe` (`children.protocolMode` `strict`, the default) | no |
| `legacy` | it does not list `baton_describe` and `children.protocolMode` is `legacy`: an outside server the user opted into | its allowlisted tools, without meanings (annotations only) |

`hub__status`, `GET /dashboard/api/status` (field `protocol`) and the audit log (`child.protocol.*`, [security-and-logging.md](security-and-logging.md)) show the state and its reason code.

## 2. The three reserved tools

They are never routed to clients or agents. A child must list all three; no domain tool may start with `baton_`.

| Tool | Input | Result | Rules |
|---|---|---|---|
| `baton_describe` | none | manifest, `batonworks.describe/v1` (§3) | read-only, no network, idempotent |
| `baton_health` | `{"check": "config" \| "connection"}` | `batonworks.health/v1` | `config`: no network, reports where each required settings group comes from (`env`, `hub`, `local`, `default`, `unset`; the group IDs of its `hub-requirements.json`) and `upstream: "skipped"`. `connection`: one bounded, read-only upstream check. Names only, never values |
| `baton_fetch` | `{"ref", "cursor"?, "fields"?}` (`batonworks.fetch/v1`) | a result envelope (§4) | the next page of a result (`ref` + `cursor`) or one evidence item (`ref`); an unknown or expired `ref` gives `status: "error"`, `error.kind: "not_found"` |

## 3. Manifest

```json
{
  "schema": "batonworks.describe/v1",
  "protocol": "1.1",
  "domain": "tickets",
  "tools": {
    "read_ticket": {
      "kind": "read", "access": "read", "capability": "tickets.read",
      "entities": {"issue_key": "issue_key"}, "scope": {"bind": ["issue_key"]},
      "evidence": ["ticket"],
      "cache": {"missing_error": "cache_missing", "sync_tool": "sync_ticket"}
    },
    "sync_ticket": {"kind": "cache_sync", "access": "sync", "writes": "local_cache", "entities": {"issue_key": "issue_key"}}
  }
}
```

Keys of `tools` are the child's own tool names, not the Hub aliases. The optional top-level `unsupported` lists access groups the child does not offer (for example `["execute"]`), so the desktop app shows them as not supported. Fields of a tool:

| Field | Meaning |
|---|---|
| `kind` | `read`, `list` (its results are not evidence), `search`, `check` (a connection check: short timeout), `cache_sync`, `write` |
| `access` | the access group whose switch in the desktop app turns the tool on or off ([Access groups](#access-groups)). Required from protocol 1.1 |
| `capability` | `<domain>.<verb>`, for discovery and the checker |
| `writes` | `local_cache`, `local_files` or `external`. Any tool with `writes` is write-capable for policy, whatever its kind; only `local_cache` may run as a cache refresh inside a read run, and `local_files` (an export, an index, a bulk sync) needs the user's request like `external`. Required for `cache_sync` and `write` |
| `freshness` | a freshness probe a continued plan may add. It may sync the cache it checks, so it need not be `readOnlyHint`; it is not a cache refresh and an agent never gets it |
| `probe` | short timeout although not a `check` (a discovery listing) |
| `entities` | which argument carries which scope key |
| `scope` | workflow constraints: `bind` (arguments that must equal the plan's), `window` (`{from, to}` equal to the plan's absolute window), `limit` (from 1 to `settings.policy.workflowMaxLimit`), `nonempty`, `enum`, `path_gate` (only a discovered, bound or changed path), `bind_if_planned` (entities bound only when the plan names them), `requires_prior` (a successful read with the same entity first) |
| `evidence` | evidence types the result may carry |
| `unlocks` | this tool's evidence allows later reads of that entity: with `file_path`, each `file` evidence `ref` of its result unlocks its path |
| `cache` | `{missing_error, sync_tool}`: on that error, a plan that allows it runs the sync tool once and reads again |
| `limits` | `{max_items}`: the child's own cap |

### Access groups

The user turns each group of a child on or off in batonworks Status, for DEV, STG and PROD; the Hub refuses a call whose group is off ([usage-policy.md](usage-policy.md)). The Hub and the app hold no list of children or tools: the switches come only from this declaration.

| `access` | For a tool with | Default |
|---|---|---|
| `read` | `kind` `read`, `list`, `search` or `check`, also when it refreshes its own cache | on |
| `schema`, `data` | the same, for a child that separates structure from content | on |
| `sync` | `kind: cache_sync` | on |
| `export` | `kind: write` with `writes: local_files` | on |
| `execute` | `writes: external`, whatever its kind | off |

1. A child of protocol 1.1 or later declares `access` on **every** tool (`access_missing`), and it agrees with `kind` and `writes` (`access_mismatch`); otherwise the Hub rejects the child.
2. For a 1.0 child the Hub derives the group from `kind` and `writes`, as in the table. For an outside server in `legacy` state, a `readOnlyHint` tool is `read` and any other is `execute`, so it starts off.
3. An argument that picks an environment is called `env` and declared in `entities`: as `env` when it binds a data environment, as `branch` when it picks a git branch. A group gets one switch per environment when one of its tools declares `env`, else one switch. `scripts/check_child.py` reports an environment argument that is not declared (`env_undeclared`).
4. A tool that reads the data of one environment takes `env`, even when another argument (such as a saved snapshot) already implies it, and refuses a value that does not match. Without it, the Hub refuses the tool while its group is off in any environment; only `list` and `check` tools still run.

**How the Hub reads it.** The policy, the playbook workflows and the agents never test a tool's name; they test its meaning:

| Rule | Meaning that triggers it |
|---|---|
| a reader of a run may use it besides read-only tools; a continued plan may add it | `writes: local_cache` (a continued plan also accepts `freshness: true`) |
| short probe timeout | `kind: check` or `probe: true` |
| a ticket read (receipts, related-ticket coverage) | `kind: read` with `ticket` evidence |
| source evidence for a confirmed project | `kind: read` with `file` evidence and the `project` entity |
| an attachment must be listed by the ticket's read | `scope.requires_prior: issue_key` with `asset` evidence |
| a related ticket's sync needs its read first | `kind: cache_sync` with the `issue_key` entity |
| a call of a tool that takes `env` must name the plan's environment (`policy:env`) | any `env` argument, unless the manifest declares it as the `branch` entity on a `code.*` capability: then it may name another environment that the call's project allows (in a workflow, only in a stage with `baseline_reads`) |
| not evidence for a `supported` finish | `kind: list` |
| the revision of a pull request (a change blocks the run) | the `pr_url` entity |
| a cache miss is synced once and read again | `cache.missing_error` and `cache.sync_tool`, in a stage with `auto_sync_missing` |

**Vocabularies** (fixed; the schema refuses anything else):

- entities: `project`, `env`, `issue_key`, `pr_url`, `rcid`, `service`, `organization`, `stream`, `field`, `glob`, `database`, `from`, `to`, `file_path`, `file_id`, `snapshot`, `branch` (an argument that picks a git branch by an environment name, such as a source reader's `env`; honored only on a `code.*` capability, so a data or log tool keeps the plan's environment);
- evidence types: `log`, `ticket`, `file`, `row`, `pr`, `asset`, `snapshot`;
- error kinds: `not_configured`, `no_access`, `not_found`, `cache_missing`, `invalid_input`, `upstream`, `timeout`.

The annotations must agree with the manifest: a tool with `writes` is not `readOnlyHint: true`; a `read`, `list`, `search` or `check` tool without `writes` is `readOnlyHint: true` (except a `freshness` probe).

The allowlist in the Hub config still decides which tools are exposed; a manifest cannot expose a tool on its own. The manifest's hash is pinned with the tool pins, so a change is audited under `security.toolPinMode`.

## 4. Result envelope

Every domain tool, and `baton_fetch`, returns the envelope as `structuredContent` plus one text block that summarizes it for clients that read only text:

```json
{
  "schema": "batonworks.result/v1",
  "status": "partial",
  "data": {"rows": []},
  "evidence": [{"id": "T1", "type": "ticket", "ref": "jira:ABC-1@42", "summary": "..."}],
  "page": {"returned": 50, "total": null, "next_cursor": "c2", "ref": "r-123"},
  "scope": {"project": "orders", "env": "dev"},
  "revision": "42"
}
```

- `status`: `ok`, `empty`, `partial` (truncated, or some sources failed) or `error`. With `error`, set `error: {kind, message}` and the MCP `isError` flag.
- `page.total: null` means the total is unknown; the result is a sample (COMMON-R15).
- Evidence `id`s are unique within one result; the Hub prefixes them with the server ID when it records them.
- A `file` evidence `ref` is `<project>:<path>`, optionally followed by `:<line>` or `:<start>-<end>`; the path is relative to the project root.

**How the Hub uses it.** The Hub reads every child result as an envelope: a valid native one as it is, any other result wrapped from `isError` and its text (`status` `ok`, `empty`, `partial` when the text says it was cut, with `page.total: null`, or `error` with an `error.kind` read from the text, `upstream` when none fits).

- Each child result a client gets carries a summary in `_meta["batonworks/result"]`: `status`, `error_kind`, the evidence IDs and `page`, never `data`. Condensing changes only the text blocks, so `structuredContent` and the summary stay whole.
- An envelope without `data` is not forwarded when the text block holds the answer: some clients show the model only `structuredContent` when there is one. The summary in `_meta` stays. A tool with an `outputSchema` is not changed.
- A workflow receipt keeps the same `status` and evidence IDs; an `error.kind` of `no_access` or `not_configured` blocks the workflow, `cache_missing` may be synced (`cache`).
- When a compliant child's result has `page.ref` and `page.next_cursor`, the summary gains a `result_id` that starts with `f-`, and the text ends with a line naming it. `hub__get_full_result` with that ID calls the child's `baton_fetch` (`ref`, `cursor`) under the child's slot, timeout, redaction and audit, and answers `data`, the evidence IDs, `page` and, when there is more, `next_result_id`. An expired ref answers the child's `not_found`. A legacy (outside) server gets no `f-` ID; its condensed results are stored by the Hub.

## 5. Process, transport and behavior

- The Hub supports `stdio` (default for local sibling children) and `streamable-http` (`https://` or loopback `http://` with optional headers). For `stdio`, the Hub launches each child as a separate local process using `command`, an argument list, and the configured child `cwd`. Do not require a shell command string or assume the Hub's working directory.
- Keep stdout exclusively for MCP protocol messages. Write diagnostics to stderr or the child's own log file. The Hub keeps child stderr in `logs/children/<server-id>.log` (size-capped), which only the user reads; never write secrets there.
- Keep startup predictable and tool calls bounded. `timeoutSeconds` is a positive finite number of seconds for each routed tool call; it is not the client application's Hub startup timeout.
- The Hub allowlists exact child tool names and exposes the configured aliases, normally `<prefix>__<tool>`.
- Keep tool names and input schemas stable when possible. If a name or required input changes, update the Hub allowlist and the child contract in the same change.
- Return valid MCP results with documented input and output shapes. Mark failures with the MCP error flag; do not rely on message prefixes to signal failure. (The Hub's failure check also reads an error prefix in the first text block, so a result that starts with `Error:` counts as failed too; a result with `isError` is never condensed.)
- Set tool annotations to match behavior: read-only tools must not write, and every tool that writes must declare that accurately and document what and where it writes.
- Keep a read-only check tool that verifies the required upstream connection without changing data (kind `check`). `scripts/smoke.py` calls it when it needs no arguments and passes it when its envelope says `ok`.
- Start, complete the MCP handshake, and list every tool when the account is not filled in yet. Do not exit on missing credentials: each tool that needs them returns an error result saying they are not configured (`error.kind: "not_configured"`).
- Never put credentials or private configuration values in tool descriptions, manifests, tool results, errors, or logs. Return upstream data only when it is part of the requested tool behavior.
- **`outputSchema`.** A tool that declares an `outputSchema` must return `structuredContent` that validates against it. The Hub forwards such a result unchanged: it is never condensed, and batch packing skips it.
- **`notifications/tools/list_changed`.** A child that adds, removes, or changes a tool may send it. The Hub relists that child's tools (no reconnect), describes it again, rebuilds its routes, and announces the change to clients once per debounce window. A changed definition is audited (`tool.definition.changed`) according to `security.toolPinMode` (`off`, `warn`, or `enforce`).
- **Arguments.** The Hub checks each call's arguments against the input schema the child published according to `protocol.validateArguments` (`off`, `warn`, `enforce`), so a published schema should match what the child accepts.
- Support MCP progress notifications for long calls and honor cancellation.

## 6. Versioning

A new field or vocabulary word is a minor version; the Hub ignores fields it does not know, and a rule that came with a minor version applies only to children that declare it. `1.1` adds `access` and `unsupported`. Removing or redefining a field is a new major, which the Hub accepts only after it adds support.
