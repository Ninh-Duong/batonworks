# Feature Specification: Access switches for each child MCP

**Feature Branch**: `feat/021-mcp-access-switches` (spec folder `021-mcp-access-switches`)
**Created**: `2026-12-24`
**Status**: `Implemented`
**Author**: Claude (agent), for the batonworks maintainer
**Input**: Maintainer request of 2026-12-24: in Settings → MCPs, show what each MCP can do and turn it on or off, for DEV, STG and PROD. When something is off, the Hub refuses the AI agent's call and says it is not turned on.

## 1. Problem

A child MCP is on or off as a whole. The user cannot allow reading table structure in production while refusing its rows, and nothing shows what a child can do.

## Clarifications

### Session 2026-12-24

- Q: One switch per tool or per group? → A: Per group; SQL splits reading into schema and data.
- Q: Defaults? → A: As today: everything on. `execute` is off everywhere.
- Q: Real SQL execute now? → A: No. This feature builds the switches; no write tool is added.
- Q: Does a switch change the config file? → A: Yes, `config/private/hub.json`, and it applies at once.
- Q: Must every child follow one standard? → A: Yes, Batonworks Child Protocol 1.1. All five child repositories are updated.

## 2. Access groups

| Group | Tools | Default |
|---|---|---|
| `read` | `kind` `read`, `list`, `search`, `check` | on |
| `schema`, `data` | a child may split `read` into these two | on |
| `sync` | `kind: cache_sync` | on |
| `export` | `kind: write` that writes local files | on |
| `execute` | `writes: external` | off |

## 3. Requirements

- **FR-001** From protocol 1.1 every tool declares `access`. It must fit its `kind` and `writes`; `writes: external` is always `execute`. The Hub rejects a manifest that breaks this. For protocol 1.0 the Hub derives the group; for an outside server without a manifest, a `readOnlyHint` tool is `read` and any other is `execute`.
- **FR-002** A child may list groups it does not support (`unsupported`), so the app can say so.
- **FR-003** `servers.<id>.access` in the Hub config holds only what the user clicked: `true`, `false`, or one value per environment. A malformed value is a configuration error, never "on".
- **FR-004** One gate in the Hub checks every child call: direct, batch, workflow, internal agent and the next page of a result; before the cache, and whatever `policy.mode` says.
- **FR-005** When a group is off in some environment, a call that names no environment or an unknown one is refused. The environment is compared without case. An argument that picks a git branch is not an environment.
- **FR-006** A refusal names the MCP, the group, the environment and where the user turns it on, tells the agent not to work around it, and is read as `no_access` (a workflow stops as `blocked`). It is audited with `reason=access:<group>`.
- **FR-007** `hub__plan` lists what is off for the plan's environment and refuses a plan when every tool a planned child would use is off. `hub__status` shows what is off.
- **FR-008** The desktop app shows each connected child's groups with a switch per environment (one switch when the child has no environments). A click is saved and applied at once, without a restart. When saving fails nothing changes and the app says so.
- **FR-009** `schema` and `data` follow a stored `read` value until they are set, so a child that starts to split reading does not turn anything back on.
- **NFR-001** A new child that follows the protocol gets its switches with no change to Hub or app code.

## 4. Acceptance criteria

- **AC-1** With `data` off in PROD, a data call to PROD is refused, one to DEV runs, and a schema call to PROD runs.
- **AC-2** `PROD`, a missing `env` and an unknown `env` are refused in AC-1's setup.
- **AC-3** A config without `access` behaves as before this feature, except that `execute` tools are off.
- **AC-4** Turning a group back on allows the next call without a restart.
- **AC-5** Each of the five children passes its own tests and `scripts/check_child.py` with protocol 1.1.

## 5. Limits and out of scope

- The switches cover calls through the Hub only. A client connected straight to a child, or a program that edits `hub.json`, is not stopped.
- The Hub trusts what a child declares; `security.toolPinMode` covers a changed declaration.
- Not here: a real SQL execute, a switch per tool, an approval per statement.
