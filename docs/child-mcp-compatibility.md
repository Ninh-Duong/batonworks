# Child MCP compatibility contract

This is the Hub's source of truth for a child MCP's configuration under `batonworks`; the protocol a child follows is [child-protocol.md](child-protocol.md). Read it with any agent instructions in the child repository, then use that child's folder in [contracts/](../contracts/) for its current rules and tools (`rules.md`, `skills.md`) and its configuration (`setup.md`). This document describes shared requirements; it does not replace child-specific instructions.

## Protocol, transport and tool behavior

The connection standard (handshake, the `baton_*` tools, the manifest, the result envelope) and the process, transport and tool-behavior rules are in [child-protocol.md](child-protocol.md). This page keeps how a child gets its configuration under the Hub.

## Configuration and secrets

- Document required environment variable names and private config key paths, never their values. Hub templates leave secrets as empty strings (see [Configuration sources](#configuration-sources)); use `<SET_BY_USER>` only for a value the child cannot run without and has no local fallback for.
- The child receives only the MCP SDK's safe defaults, names in `inheritEnv`, and values in its configured `env`. Do not assume access to the Hub's private files or the user's entire environment.
- Keep local account files ignored by Git. Do not add credentials to source, fixtures, examples, test output, or the child contract.
- Child errors may be forwarded to the agent or included in Hub error logs. Avoid including secret values in errors; Hub log redaction is defense in depth, not permission to emit secrets.

## Configuration sources

Every child runs both standalone and under the Hub, with one rule for where its configuration comes from:

1. **Standalone**: the child reads its own local files (`.env`, `config/*.env`), as documented in its repository.
2. **Under the Hub**: the child config's `env.CENTRAL_CONFIG_PATH` points to that same private file, `config/private/mcps/<server-id>.json`, written relative to the child repo (e.g. `../batonworks/config/private/mcps/<server-id>.json`). The child reads only its own section of it (`openobserve`/`seq`, `jira`, `bitbucket`, `mssql`).
3. **Priority, per value**: variables already in the child's environment (the config's `env`) > the child's local files > the Hub section > defaults. The child's own configuration wins; the Hub section only fills what the local files leave unset. An empty string counts as unset, so a local value left empty falls through to the Hub section.
4. A relative `CENTRAL_CONFIG_PATH` resolves against the child repo root, not the process working directory.
5. A missing or unreadable Hub file is logged by the child as a warning, and the local files are used (they are used first anyway). A child never writes the Hub file; its own login/setup commands keep writing its local files.
6. `batonctl install`, which Setup runs, creates `config/private/mcps/<server-id>.json` from the template (`private_config.py init`, never overwriting an existing file); Setup step 7 lists the files to fill. Hub templates leave account values as empty strings. `<SET_BY_USER>` would make the Hub skip the child as `credentials required` even when its local files hold an account.
7. The child's read-only check (and its self-check command) reports the source of each value group as `env`, `hub`, `local` or `unset` (a child may add `default` for a group that only has built-in defaults): names only, never values or the Hub file path.

Section key names and the source report of each child are in its `setup.md` in [contracts/](../contracts/).

## Declaring required settings

A child can list the settings it needs in `hub-requirements.json` at the root of its own repository. The Hub reads the file from the child's folder (its `cwd`, or the sibling `../<server-id>`), and the desktop app shows any gap; the child still starts.

```json
{
  "version": 1,
  "groups": [
    {
      "label": "OpenObserve or Seq",
      "id": "log_account",
      "anyOf": [
        ["openobserve.default_env", "openobserve.dev.url", "openobserve.dev.token"],
        ["seq.server_url", "seq.api_key"]
      ]
    }
  ]
}
```

- Each group is satisfied when one of its `anyOf` alternatives has a filled value for every key. Keys are dotted paths into the child's private file (`config/private/mcps/<server-id>.json`).
- A value is empty when it is missing, `null`, blank, or `<SET_BY_USER>`. Numbers and booleans always count as filled.
- The file holds key names only. Never put values in it.
- `id` is optional: a lowercase name (`^[a-z][a-z0-9_]{0,63}$`) that the child's `config_status` tool reports on (see [Reporting configuration sources](#reporting-configuration-sources)). A malformed `id` makes the file `invalid`.
- No file means no requirements. A file that cannot be read or does not follow this format is reported as `invalid`, and the Hub still starts the child.
- The Hub audits `child_config_incomplete` (server ID and key names) when a child starts with a gap, and reports the gap in `config_incomplete` on `GET /dashboard/api/status`. The desktop app shows the same gap in the **Config** settings tab and in the Child MCPs card. A gap does not stop the child, because it may still read the value from its own local files.

## Reporting configuration sources

The Hub file is only one of a child's configuration sources ([Configuration sources](#configuration-sources)). So that the desktop app does not report a gap the child fills from its own local files, a child can offer a `config_status` tool:

- No input. Read-only, idempotent, no network or database call (`readOnlyHint: true`, `openWorldHint: false`).
- It returns one text block (or structured content) `{"groups": {"<group-id>": "env|hub|local|default|unset"}}`, one entry per `id` in its `hub-requirements.json`. Source words only, never values, paths, or emails.
- After each connect, the Hub calls it once in the background, waiting at most `children.configStatusTimeoutSeconds` ([settings.md](settings.md)), and keeps the answer until the next connect.
- A group the child reports as `env`, `hub`, `local`, or `default` is no longer a gap in `config_incomplete` on `GET /dashboard/api/status` or in `missing` on `GET /dashboard/api/settings`. `unset`, an error, a timeout, or another shape keeps the gap read from the Hub file.
- The Hub audits each answer as `child_config_status` (group IDs and source words, or `error_type`).
- `config_status` is for the Hub only: do not add it to a feature allowlist in `config/hub.example.json`, so agents never see it.

`mcp-server-logs` (`log_account`), `mcp-pr-companion` (`bitbucket`), and `mcp-sqlserver` (`mssql_login`) offer it.

## Tests and documentation to update

- Follow the child repository's test instructions. Cover tool schemas, success and failure results, and side effects without calling a real upstream service from unit tests.
- Keep the Hub contract `contracts/<server-id>/` current: `setup.md` (runtime and start command, config names, read-only check, diagnostics), `skills.md` (tool aliases, input/output behavior, read/write effects) and `rules.md` (what an agent must and must never do with the child).
- Update the child config example when launch or configuration requirements change. Update `scripts/smoke.py` and its unit tests when the health tool or success payload changes.
- Update `docs/adding-a-child-mcp.md` only when shared Hub onboarding steps change; update `docs/client-rules.md` or Hub prompt instructions when agent behavior changes.
- After changing Hub files, run the definition-of-done commands in [AGENTS.md](../AGENTS.md). For child-only changes, also run that child repository's required checks and then the Hub smoke check when local private configuration and the upstream service are available.
