# Contracts: Setup Reliability & Runtime Hardening

**Date**: `2026-12-02` | **Spec**: [spec.md](spec.md)

Surface changes. Each one updates its owning doc and, where present, `tests/contract_baseline/`.

## MCP tools

| Change | Tool | Details |
|---|---|---|
| Removed | `hub__approve_job` | Approval is admin-only: mcp-hub Status, `hubctl approvals -JobId <id> -Action approve|reject`, `POST /dashboard/api/jobs/{job_id}/decision` (unchanged). A client calling the old name gets the existing unknown-tool refusal. |
| Changed | `hub__get_full_result` | Requires a valid `hub_plan_id` when called directly, under the same rule as inside `hub__batch` (policy `enforce`). Input `regex` longer than `results.fullResultMaxRegexChars` is refused with an input error. |
| Changed | all child tools | Result redaction also covers `structuredContent` and embedded resource text. |
| Changed | `hub__batch` | An item that raised returns `error` with the exception type instead of "Timed out". |

## Audit events

| Change | Event |
|---|---|
| Removed | `approval.code_issued` |
| Changed | `hub__get_full_result` refusals and input errors are written as `tool.call.failed` (previously `tool.call.succeeded`). |
| Added | `plan.snapshot.failed` (`error_type`) when the debounced plan snapshot write fails. |

## Settings

| Key | Default | Purpose |
|---|---|---|
| `results.fullResultMaxRegexChars` | `256` | Maximum length of a client-supplied regex for `hub__get_full_result`. |

## CLI

### `scripts/private_config.py init [--server <id>]`

- Creates every missing private file from its template (see [data-model.md](../data-model.md#provisioned-configuration-files)); never opens an existing target.
- Output, one line per file: `created <repo-relative target>` | `exists  <repo-relative target>` | `no template for <id>`.
- Then prints the ordered "files to fill" list with one hint each.
- Exit code `0` unless a template is unreadable or a target directory cannot be created (`1`).
- `private_config.py keys|set --server <id>` call `init --server <id>` first instead of failing with "No private config for server".

### `scripts/hubctl.ps1`

- `install` runs `private_config.py init` after preparing the environment.
- `install|start|restart` stream child process output (stdout and stderr) and heartbeat lines; exit codes unchanged.
- Updater path: `restart` accepts `-KeepPid <int>`; `Stop-VenvProcesses` never stops that PID.

### `Setup.cmd` / `scripts/setup.ps1`

- Exit code: `0` all steps `OK`/`WARN`; `1` any step `FAILED`. `Setup.cmd` propagates it after `pause`.
- Console format:

```text
mcp-hub setup. Log: logs\setup-20261202-101500.log
[3/6] Install and start the Hub
  -> Install Python 3.12 and Hub libraries (usually 1-5 minutes)
     <streamed output, indented>
     ... still working: Install Python 3.12 and Hub libraries (2m 40s). Do not close this window.
  -> Install Python 3.12 and Hub libraries ..... OK (2m 52s)
  -> Prepare mcp-sqlserver (.NET build) ........ FAILED
     Why: Windows did not allow installing the .NET SDK.
     Next: Ask an administrator to install the .NET 10 SDK, then run Setup again.
```

- Summary:

```text
Summary                                   Status   Time
[1/6] Download child MCPs                 OK       12s
[2/6] Install the status app              OK       35s
[3/6] Install and start the Hub           WARN     6m 02s
...
What to do now:
  1. Fill config\private\mcps\mcp-jira-sync.json (Jira address, email, API token)
  2. Fill config\private\projects.json (project aliases and log targets)
  ...
Full log: logs\setup-20261202-101500.log
```

## Status app (desktop)

- Config tab lists `projects.json` and `agents.json`; "Open" works while the Hub is stopped (local `os.startfile` on the provisioned path).
- New locale keys in `src/mcp_hub/desktop/locales/en.json` and `vi.json`: `config.cannot_check`, `config.child_file_priority`, `config.projects_file`, `config.agents_file`.
- `/dashboard/api/settings` child config status: `"state": "unchecked"` for a child without `config_status` (previously reported as missing).

## Packaging

- `packaging/desktop/installer.iss`: unchanged entries; Setup invokes it with `/SILENT /SUPPRESSMSGBOXES /NORESTART /LOG=<logs path>`.
- `pyproject.toml`: new `desktop` dependency group; `dev` and `build` include it; runtime dependencies no longer include Qt.
