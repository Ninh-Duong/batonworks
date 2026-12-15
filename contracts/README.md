# Child MCP contracts

One folder per child MCP, `contracts/<server-id>/`, with four files:

| File | For | What it holds |
|---|---|---|
| `rules.md` | the agent | What it MUST and NEVER does with this child, one line per rule with an ID (`LOGS-R01`). The Hub sends it. |
| `skills.md` | the agent | The child's tools and how to use them well; no new MUST or NEVER. The Hub sends it after `rules.md`. |
| `setup.md` | the person | Configuration, build, the child's own caching contract, the smoke check and diagnostics. Never sent to an agent. |
| `manifest.json` | the Hub | Legacy mode only: the [BCP manifest](../docs/child-protocol.md) for a child that does not yet answer `baton_describe` itself. A child's own `baton_describe` wins over it. `scripts/check_rules.py` checks that it validates and describes exactly the child's allowlisted tools. |

The Hub serves `rules.md` then `skills.md` as the child's MCP prompt and with every `hub__plan` that uses the child, alongside the list of that child's allowlisted Hub tools, so write them for an agent that is about to call those tools. The rules that apply to every child are in [rules/common.md](../rules/common.md); [rules/README.md](../rules/README.md) explains the levels and the ID format. Use repo-relative paths and env/config key names only, never values.

When changing child source, follow the Hub's shared [child MCP compatibility contract](../docs/child-mcp-compatibility.md) and the child repo's own agent instructions. These files are the template for how agents use one specific child; they are not a substitute for that implementation guidance.

## Hub result cache

These rules apply to every child; each contract lists only its own `cacheSeconds` defaults.

- The Hub keeps a successful result in memory for the tool's `cacheSeconds` (per tool in `config/hub.example.json`, overridable in `config/private/hub.json`; `0` or omitted means no caching), up to 256 entries and 4 MB in total.
- A TTL applies only to tools the child marks `readOnlyHint=true`; other tools are never cached.
- The key is the tool plus its canonical JSON arguments. Error results, including text that starts with `Error:` or a cross-mark symbol, are never stored, and concurrent identical calls share one child call.
- A cached answer is logged as `tool.call.cached`. `hub__status` reports `result_cache` hits, misses, and entries.
- Calling one of a child's tools that is not read-only, whatever its outcome, drops that child's cached results, so a read after a sync or export is fresh.
- Cache first: read cached child data (`jira__read_ticket`, `logs__list_ai_context_snapshots`, `pr__list_synced_prs`) before syncing, and sync only when it is missing, stale, or the user asks (COMMON-R03 in [rules/common.md](../rules/common.md)).

## Template

`rules.md`:

```markdown
# <Name> MCP rules

- **<PREFIX>-R01** MUST ... / NEVER ...
```

`skills.md`:

```markdown
# <Name> MCP skills

## Tools

- `<exposed_name>`: <what it does>. Read-only | Writes <what, where>. Input: <key args>. Output: <shape>.

## Using the tools well

- <order of reading, paging, what a result means>
```

`setup.md`:

```markdown
# <Name> MCP setup

- Repository: sibling `../<repo>`.
- Transport: local stdio process launched by the Hub (`config/private/mcps/<server-id>.json`).
- Configuration: env `<VAR_NAME>`, ... ; private keys `<block>.<key>`, ... (values set by the user).
- Required settings (optional): `hub-requirements.json` in the child repository lists the key paths that the desktop app's Config tab checks. See [child-mcp-compatibility.md](../../docs/child-mcp-compatibility.md#declaring-required-settings).

## Hub result cache

Shared rules: [Hub result cache](../README.md#hub-result-cache). Defaults here: <`cacheSeconds` per tool in `config/hub.example.json`; 0 for writes and for data the child must not cache in memory>.

## Hub integration

- Read-only smoke check: `<exposed_name>`; success means <expected response shape or safe success marker>.

## Diagnostics

- Child logs: `../<repo>/<log path>`. Hub events: `logs/batonworks.jsonl` (search by request ID).
```
