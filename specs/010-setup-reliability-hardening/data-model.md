# Data Model: Setup Reliability & Runtime Hardening

**Date**: `2026-12-02` | **Spec**: [spec.md](spec.md)

## Setup step and sub-step (PowerShell, in memory)

| Field | Type | Notes |
|---|---|---|
| `Number` | int 1–6 | Top-level step. |
| `Title` | string | Plain English. |
| `SubSteps` | list | Each: `Name`, `UsualDuration` (string, e.g. "1-5 minutes"), `Status`, `Duration`, `Why`, `Next`, `Tail` (last lines). |
| `Status` | enum | `OK`, `WARN`, `FAILED`, `SKIPPED`. Step status = worst sub-step status. |
| `Duration` | TimeSpan | Printed as `4s`, `1m 52s`. |

Transitions: `pending → running → OK | WARN | FAILED`; a `FAILED` step that blocks later steps marks them `SKIPPED` with a `Why` naming the blocking step.

## Setup log file

- Path: `logs/setup-<yyyyMMdd-HHmmss>.log` (repo-local, gitignored; agents never open it — AGENTS.md "Private files").
- Line: `<ISO-8601 local time> <LEVEL> [<step>/<sub-step>] <text>`; `LEVEL` ∈ `INFO`, `OUT`, `ERR`, `WARN`, `FAIL`.
- Retention: the 5 newest files are kept; older ones are deleted at Setup start.
- Content rule: process output and Setup messages only; never configuration values (Setup never reads them).

## Known failure classes (`Resolve-SetupFailure`)

| Class | Detection (examples) | Why | Next |
|---|---|---|---|
| `network` | `Could not create SSL/TLS secure channel`, `No such host is known`, `timed out` | No internet connection, or a proxy blocks it. | Check the connection, then run Setup again. |
| `rate_limit` | HTTP 403 with `X-RateLimit-Remaining: 0` | GitHub limits downloads from this network for an hour. | Wait one hour or download the installer from the Releases page. |
| `no_winget` | `Get-Command winget` empty | Windows Package Manager is not installed. | Install "App Installer" from Microsoft Store or Git from git-scm.com, then run Setup again. |
| `not_admin` | winget exit code / message for elevation refused | Windows did not allow installing <runtime>. | Ask an administrator to install <runtime>, then run Setup again. |
| `files_locked` | uv `os error 32` / access denied under `.venv` | AI clients or the status app are using Hub files. | Close the AI clients and the status app, then run Setup again. |
| `no_acl` | `icacls` failure on the drive | This drive does not support Windows permissions. | Setup continued; move mcp-hub to an NTFS drive for better protection. |
| `unknown` | anything else | (last 10 output lines) | See the full log: `<path>`. |

## Provisioned configuration files

| Template (tracked) | Target (private, create-only) | Condition |
|---|---|---|
| `config/mcps/<id>.example.json` | `config/private/mcps/<id>.json` | each server in `config/hub.example.json` that has a template |
| `config/projects.example.json` | `config/private/projects.json` | always |
| `config/agents.example.json` | `config/private/agents.json` | always |
| `../mcp-read-source/config/projects.example.json` | `../mcp-read-source/config/private/projects.json` | when the child folder exists |

Manifest entry (Python, `src/mcp_hub/private_templates.py`): `TemplateTarget(template: Path, target: Path, label: str, fill_hint: str)`. `copy_if_missing(entry) -> Literal["created", "exists", "no_template"]`.

### Template key additions

- `config/mcps/mcp-sqlserver.example.json` → `mssql`: `connect_timeout`, `query_timeout`, `lock_timeout_ms`, `masked_column_patterns`, `context_directory` (empty or child defaults).
- `config/agents.example.json` → per role: `base_url` (empty unless `provider` is `opencode`); `_comment` lists valid providers.

## Job store (`jobs.sqlite3`)

- `pending_calls.code_hash TEXT NOT NULL`: kept; new rows write `''`. No migration.
- New indexes (`CREATE INDEX IF NOT EXISTS`): `idx_jobs_state(state)`, `idx_jobs_created(created_at)`, `idx_jobs_expires(expires_at)`.
- Job state transitions unchanged; rejection additionally cancels the in-process task.

## Dependency groups (`pyproject.toml`)

| Group | Contents | Installed by |
|---|---|---|
| runtime (`[project].dependencies`) | Hub service dependencies, without Qt | end users (`start.ps1 -Prepare` with `--no-default-groups`) |
| `desktop` | `PySide6-Essentials`, `pyside6-fluent-widgets` | app-from-source fallback (`uv run --group desktop`) |
| `dev` (default) | test and lint tools + `{include-group = "desktop"}` | developers (`uv run`) |
| `build` | PyInstaller + `{include-group = "desktop"}` | `scripts/build_desktop.py` |
