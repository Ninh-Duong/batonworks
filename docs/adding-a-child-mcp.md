# Adding a child MCP

Agent runbook. The built-in children (the servers in `config/hub.example.json`) are discovered automatically when cloned as siblings; this procedure is for adding another child or overriding a built-in child. A new child needs a curated Hub entry and tool allowlist; directory scanning alone does not register arbitrary MCPs. Follow every step in order and obey [AGENTS.md](../AGENTS.md). Before changing child source for Hub compatibility, also follow [the Batonworks Child Protocol](child-protocol.md) and [the child configuration contract](child-mcp-compatibility.md). In the examples, `<id>` is the server ID: lowercase, kebab-case, matching the child repository (e.g. `mcp-jira-sync`).

## 0. Start from the template (a new child)

Write a new child by copying [`templates/child-mcp/`](../templates/child-mcp/): one Python file that already answers `baton_describe`, `baton_health` and `baton_fetch` and returns the result envelope for its sample tool `list_items`. Replace the sample tool and its manifest entry with your own, then check the child before you register it:

```powershell
uv run python scripts/check_child.py --command "python path/to/server.py"   # before it is registered
uv run python scripts/check_child.py <id>                                   # once it is enabled in config/private/hub.json (stdio only)
```

It prints one `PASS` or `FAIL` line per check (handshake, manifest, tools, health, the envelope of each read tool that needs no arguments and reaches no outside system, so it never calls upstream; fetch) and then `child_check=PASS` or `child_check=FAIL`; a `FAIL` names the reason (`not_bcp`, `invalid_manifest`, `invalid_envelope`, ...). Exit code 0 means compliant. `uv run python scripts/health_check.py --live <id>` runs the same check. Values from the child's config are used, never printed.

## 1. Gather facts (from the child repo, not from private files)

- How the child starts over stdio: interpreter or executable, arguments, and working directory. The repo must sit next to `batonworks`, so its path is `../<repo>`.
- Its tool names. List them from the child's code or docs; every allowlisted name must match exactly.
- The env variable names and config keys it needs, and which of them are secrets.
- Each tool's side effects: read-only or write, and what it writes.

## 2. Create the private child config

A default child listed in `config/hub.example.json` with a template in `config/mcps/` is provisioned by `uv run python scripts/private_config.py init --server <id>` (`keys` and `set` do the same when the file is missing). A custom child has no such template: copy the generic one, then fill in the non-secret fields:

```powershell
Copy-Item config/mcps/example.example.json config/private/mcps/<id>.json
uv run python scripts/private_config.py set <id> cwd '"../<repo>"'
uv run python scripts/private_config.py set <id> command '".venv/Scripts/python.exe"'
uv run python scripts/private_config.py set <id> args '["server.py"]'
uv run python scripts/private_config.py set <id> env.SOME_API_TOKEN '"<SET_BY_USER>"'
uv run python scripts/private_config.py keys <id>
```

Never open the file after creating it. The `set` value is JSON, so strings need inner quotes. `set` refuses a real value for any key that looks sensitive (`token`, `secret`, `password`, `authorization`, `email`, `credential`, `api_key`, or ending in `_key` or `-key`, or named `key`). If a child-specific template exists in `config/mcps/`, copy that one instead.

| Key | Required | Default | Notes |
|-----|----------|---------|-------|
| `transport` | yes | none | `"stdio"` or `"streamable-http"`. |
| `cwd` | stdio only | none | Relative paths resolve against the `batonworks` root, e.g. `../<repo>`. Must exist. |
| `command` | stdio only | none | A relative path containing `/` resolves against `cwd`, e.g. `.venv/Scripts/python.exe` (Windows) or `.venv/bin/python` (macOS/Linux; templates show the Windows form). A bare name (`python`, `node`, `uv`) is looked up on `PATH`. |
| `args` | no | `[]` | A list of strings, passed verbatim (stdio). No secrets. |
| `useHubVenv` | no | `false` | When `true`, runs a Python stdio child with the Hub's own `.venv` interpreter. |
| `pythonPath` | no | none | Relative path inside `cwd` prepended to the stdio child's `PYTHONPATH` (e.g. `"src"`). |
| `url` | http only | none | Endpoint for `streamable-http`: must use `https://` or loopback `http://` (`127.0.0.1`, `localhost`, `::1`), with no embedded credentials. |
| `headers` | no | `{}` | String header map for `streamable-http`. Values under sensitive header names (`Authorization`, `X-Api-Key`, etc.) are automatically added to Hub redaction. |
| `inheritEnv` | no | `PATH`, `SYSTEMROOT`, `WINDIR`, `TEMP`, `TMP`, `USERPROFILE` | Hub process env vars passed to a stdio child, in addition to the MCP SDK's default safe set (e.g. `PATH`, `APPDATA`, `USERNAME`; POSIX: `HOME`, `USER`). No other Hub env vars reach the child. |
| `env` | no | `{}` | String values passed verbatim (stdio). A path inside `env` is resolved by the child, normally against its `cwd`, so use a path relative to the child repo (e.g. `../batonworks/config/private/mcps/<id>.json`). All values under sensitive keys are redacted from Hub logs and results. |
| `timeoutSeconds` | no | `60` | Positive finite number of seconds for each tool or resource call. |
| `connectTimeoutSeconds` | no | `120` | Positive finite number of seconds to start/connect the child, finish the MCP handshake, and list its tools, at Hub start and on each reconnect. Raise it for a child whose first start builds or installs dependencies. |
| any other key | no | none | Ignored by the Hub; children may read them (e.g. the `jira` block). Values under a sensitive key, including nested string values, are redacted from Hub error logs and results. Sensitive keys include `api_key`, keys ending in `_key` (e.g. `ai_context_key`), and common token, password, authorization, email, and credential names. |

The Hub config version must be the integer `1`. Values of `inheritEnv` variables with sensitive names (token, secret, password, API key, ...), and child `env` values under sensitive keys, are added to the Hub's exact-value error redaction set; give a secret variable such a name.

## 3. Register it in `config/private/hub.json`

Add a new server **disabled** and allowlist only the tools that are needed. For a built-in child, copy the example only when you want to override its default settings; an explicit `enabled: false` disables automatic discovery:

```json
"servers": {
  "<id>": { "enabled": false, "configFile": "config/private/mcps/<id>.json" }
},
"features": {
  "<feature-name>": {
    "enabled": false,
    "tools": [ { "server": "<id>", "name": "<child_tool>", "exposeAs": "<short>__<child_tool>" } ]
  }
}
```

- Merge these entries into the existing objects. Never remove other servers or features.
- `configFile` must be inside `config/private/`.
- `exposeAs` is optional and defaults to `<id>__<tool>`. It must match `[A-Za-z0-9_-]{1,128}` and be unique across the Hub. A short prefix is fine (Jira uses `jira__`).
- A feature that references a disabled server makes the Hub refuse to start. Keep the new feature `"enabled": false` too, until step 5.

### Declare where Setup downloads it (`repository`)

A default child (cloned automatically next to this repo by `Setup.cmd`) has one more key in its entry of `config/hub.example.json`: `"repository": "https://github.com/<owner>/<id>.git"`. It must be an `https` address with no credentials and end in `/<id>.git`. `scripts/setup.ps1` reads this list, so never repeat the address anywhere else. Also give the child its folder `contracts/<id>/` with `rules.md`, `skills.md` (it must list every allowlisted tool) and `setup.md`, and an ID prefix in `scripts/check_rules.py`; `scripts/check_docs.py` and `scripts/check_rules.py` fail without them.

A child must start and list its tools while its account is not filled in, and its read-only check must then say so in words the smoke check recognizes (`not configured` or `No Bitbucket credentials`, see `_NOT_SET_MARKERS` in `scripts/smoke.py`): the smoke check then prints `WARN` instead of `FAIL`.

### Declare start prerequisites (`prepare`)

When the child needs a system runtime or a dependency/build step, declare it once in the child's server entry in the tracked `config/hub.example.json`. Do not add install steps to scripts or docs elsewhere. The pre-start check (`python -m batonworks.ops.preflight`, run by `batonctl start`) reads it for every enabled child:

```json
"<id>": {
  "enabled": false,
  "configFile": "config/private/mcps/<id>.json",
  "prepare": {
    "runtime": { "name": "node", "minVersion": "22.0.0", "winget": "OpenJS.NodeJS.LTS" },
    "command": ["node", "start.mjs", "--preflight"],
    "timeoutSeconds": 900
  }
}
```

- `runtime` is optional. `name` is the executable looked up on `PATH` and queried with `--version`; `minVersion` is `MAJOR.MINOR[.PATCH]`; `winget` is the package ID used to install or upgrade it on Windows.
- `command` is required: an argument array run in the child's `cwd` with the child's `env`. It must be idempotent and quick when nothing changed, and it must not print secrets. The Hub does not show its output.
- `timeoutSeconds` is optional (default 900).
- A child that runs on the Hub's own virtual environment needs no `prepare`; add its Python packages to `pyproject.toml` instead.

## 4. Write the contract

Create the folder `contracts/<id>/` with `rules.md`, `skills.md` and `setup.md`, as [contracts/README.md](../contracts/README.md) describes. The Hub sends `rules.md` and `skills.md` with every plan that uses the child and serves them as the `<id>` prompt, so write those two for an agent that will call the tools. Put the read-only smoke tool and its expected success behavior in `setup.md`. The manifest is not a file here: the child returns it from `baton_describe` ([child protocol](child-protocol.md)). A child that does not answer `baton_describe` is rejected unless `settings.children.protocolMode` is `legacy`.

## 5. Hand off secrets, then enable

1. Ask the user to fill the child's section in `config/private/mcps/<id>.json` (and replace any `<SET_BY_USER>`), listing the key names (from `keys <id>`), or to keep the accounts in the child's own files. Never ask for the values in chat. If the child declares `hub-requirements.json` (see [child-mcp-compatibility.md](child-mcp-compatibility.md#declaring-required-settings)), the desktop app's Config tab lists the keys that are still empty; you may name those keys, never their values.
2. After the user confirms, set `"enabled": true` for the server and the feature in `hub.json`.
3. Restart the Hub: for the shared service run `batonctl restart`; for a per-client stdio Hub (`scripts/start.ps1` / `scripts/start.sh`, see [manual-setup.md → Run](manual-setup.md#run)) restart the MCP client. Config is read only at startup.

4. Tell the user which access groups the child has (batonworks Status > Settings > MCPs). With `children.protocolMode` `legacy`, a child without a manifest starts with its write tools off, because they count as Execute; the default `strict` offers none of its tools. Never write `access` in `hub.json` yourself.

## 6. Verify

Check the newest events in `logs/batonworks.jsonl`:

| You see | Meaning | Fix |
|---------|---------|-----|
| `server.connected` (server `<id>`) + `hub.tools.registered` listing your tools | Working | Done |
| `hub__status` lists the child as `credentials required` (or `config.load.failed` with "unfilled `<SET_BY_USER>`" when `BATONWORKS_CONFIG` is set) | Secrets not filled | Back to step 5.1 |
| `config.load.failed` with other text | Invalid config (message names the key) | Fix it with `private_config.py set` or in `hub.json` |
| `server.connect.failed` / `server.list_tools.failed` | Child didn't start or answer within `connectTimeoutSeconds` (`error_type=TimeoutError`) | Check `cwd`, `command`, `args`, and the child's stderr in `logs/children/<server-id>.log` (the user reads it; it may contain secrets). The Hub keeps retrying (`server.reconnect.failed`). |
| `route.skipped` with `tool not found` | Wrong tool name in the allowlist | Fix `name` in `hub.json` |

A child that follows the [child protocol](child-protocol.md) needs no `CHECKS` entry: `smoke.py` calls each tool its manifest declares `kind: check` that needs no arguments, and passes it when the result envelope says `ok`. Otherwise add one or more read-only checks for the child to `CHECKS` in `scripts/smoke.py`, using a tool that proves it reaches the required upstream service. The success check must validate each tool's real response shape, not only the absence of an MCP error flag. Add unit tests for successful, malformed, and error results, then run the definition-of-done commands in [AGENTS.md](../AGENTS.md). For an enabled child without an entry, `smoke.py` checks only the connection and prints `PASS  N tools, connected (no read-only check in CHECKS)`.

A new child should follow [Configuration sources](child-mcp-compatibility.md#configuration-sources): set `env.CENTRAL_CONFIG_PATH` to `../batonworks/config/private/mcps/<id>.json`, put its account keys in one section with empty values, and have the child fall back to its own files and report the source in its check tool. All built-in children with an upstream account work this way.
