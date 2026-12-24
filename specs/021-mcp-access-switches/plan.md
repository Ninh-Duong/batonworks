# Implementation Plan: Access switches for each child MCP

**Spec**: [spec.md](spec.md) · **Branch**: `feat/021-mcp-access-switches`

## Design

```
app switch -> POST settings/servers/{id}/access -> hub.json -> runtime.access (at once)
agent call -> call_child_tool -> access gate -> cache / child
```

- `core/access.py` (new, leaf): the groups, the group derived from `kind` and `writes`, `Access` (the stored values of one child: `allows`, `with_value`) and `ToolAccess` (one tool's group and environment arguments: `refused_env`).
- `core/config.py`: `ServerConfig.access` and `ServerSwitch.access`, parsed with the rest of the server entry.
- `core/child_protocol.py`, `schemas/describe.v1.json`: `access` per tool, `unsupported` per child, and the checks of FR-001. `scripts/check_child.py` also reports an environment argument that the manifest does not declare.
- `hub/children/access_runtime.py` (new mixin of `HubRuntime`): what each routed tool needs, the gate, the plan and status text, `set_access`.
- `hub/hub_settings.py`, `hub/admin/settings_api.py`: write one value; `POST /dashboard/api/settings/servers/{server_id}/access`; the groups in `GET /dashboard/api/settings`.
- `desktop/hub_api.py`, `desktop/hub_page.py`: the switches.

A tool without an environment argument: when its group is off in only some environments, a `list` or `check` tool still runs (its results are not evidence); any other tool is refused, because the Hub cannot tell which environment it reads.

## Plan check (AGENTS.md)

`core` imports no other part; the gate reads memory only (no blocking work); the config file is written off the event loop; UI text only in the locale files; docs change with the code. No new dependency.
