# Source checkout bootstrap and package QC

`batonworks` is distributed as a source checkout. The client-facing stdio entrypoints remain `scripts/start.ps1` on Windows and `scripts/start.sh` on macOS/Linux; there is no separate binary or wheel to install. A ZIP download of the repository works for Setup and the Hub, but it has no Git history: Setup downloads the child MCPs with `git clone` (and installs Git with winget when it is missing), and the status app's Update cannot update a ZIP copy (it reports that the folder is not a Git clone). Clone the repository to receive updates.

## Support matrix

| Feature | Windows | macOS / Linux |
|---|---|---|
| Per-client stdio Hub (`start.ps1` / `start.sh`), child supervision, result cache, audit log | Yes | Yes |
| `scripts/smoke.py`, `scripts/health_check.py`, `scripts/check_child.py`, `scripts/package_qc.py`, `scripts/run_tests.py` | Yes | Yes |
| Shared service (`batonctl.ps1`: Task Scheduler, `pythonw.exe`), stdio bridge, `http_headers.ps1` | Yes | No |
| Dashboard service controls (stop/restart run `batonctl.ps1`) | Yes | No (`503`) |
| Desktop status app (Qt; installer `batonworks-status-setup-<version>.exe`, or `python -m batonworks.desktop` from source) | Yes, per-user installer with Start Menu shortcut and an optional sign-in entry; frosted glass on Windows 10/11 through the acrylic accent | From source only: runs with a display, opaque (no glass), shows **Not installed** without the shared service; no installer, no sign-in entry, and Start Hub reports a failure |
| Investigation jobs (`hub__submit_issue` …; encrypted job blobs) | Yes (Windows DPAPI via shared service) | Job-store encryption works via a user-only `0600` Fernet key (`job_store.key`), though the shared Task Scheduler service itself is Windows-only |
| Preflight runtime install with winget | Yes | No: a missing runtime is reported; install it yourself |

Python 3.12 is required (`.python-version`, `requires-python = ">=3.12"`); the launchers use exactly that minor version and CI tests only 3.12.

## First launch

The launchers prepare the local runtime without prompting, so an AI client can start the Hub directly:

1. Find `uv` in the repo-local `.tools/` first, then on `PATH`; if missing (on Windows, also if older than the pinned version), install the pinned uv version into the ignored repo-local `.tools/` directory (see below).
2. Read the required Python major/minor version from `.python-version`; install it through `uv` if it is unavailable.
3. Run `uv run --locked --no-default-groups`, which creates or synchronizes the environment against `uv.lock` (without the `dev`, `build` and `desktop` groups) before executing the existing `batonworks` entrypoint.

The first launch needs network access to download missing tools, Python, and packages. It also needs write access to the checkout and uv-managed data/cache directories. Bootstrap status and errors go to stderr. If a download, install, or dependency sync fails, the launcher exits before the Hub starts. MCP clients continue to use the same server name, transport, command and arguments documented in [connecting-a-client.md](connecting-a-client.md).

### Pinned uv installer

When no uv is found, the launchers download the installer of one pinned uv release (`https://astral.sh/uv/<version>/install.ps1` or `install.sh`) to `.tools/`, compare its SHA-256 with the value stored in the script (`$uvVersion` / `$uvInstallerSha256` in `start.ps1`, `uv_version` / `uv_installer_sha256` in `start.sh`), and run it only on a match. A mismatch stops the bootstrap with `Bootstrap failed: ... does not match its pinned SHA-256; it was not run.` The pinned installer itself downloads that exact uv release. To move to a newer uv, update the version and both hashes together (download each installer and run `sha256sum`); `tests/repo/test_bootstrap_scripts.py` checks that both launchers pin the same version.

### Dependency groups

`pyproject.toml` groups the runtime dependencies by purpose: core (MCP, HTTP service, validation), Hub modules (`httpx` for the BitNet client, `cryptography` for the job-store key), investigation providers (`openai`, `anthropic`, `google-genai`, imported only when a role makes its first request; a missing one is shown as "provider package not installed"), and child-shared packages (`python-dotenv`, `tree-sitter`, `tree-sitter-c-sharp`) that `mcp-jira-sync` and `mcp-read-source` use from the Hub's venv. A status app run from source keeps Qt libraries open, so `batonctl` stops it before an environment sync and reopens it afterwards; the installed app has its own copy and is never stopped. The launchers sync exactly these: `start.ps1 -Prepare` runs `uv sync --locked --no-default-groups --inexact`, and `start.ps1` itself runs `uv run --locked --no-default-groups`, so an end user's `.venv` has no QC tools and no Qt (`--inexact` leaves packages that are already installed but not locked for that sync: a developer's `ruff`, `coverage` and Qt survive every `batonctl install`, `start` and `restart`, which an exact sync would strip; the sign-in launcher runs the same `start.ps1 -Prepare`, so its lock stamp and the sync options cannot differ) (the Hub and the bridge never import Qt; `tests/repo/test_bootstrap_scripts.py` checks it). Three dependency groups hold the rest: `desktop` (`PySide6-Essentials` and `pyside6-fluent-widgets`, for running the status app from source or building it), `dev` (the QC tools `ruff` and `coverage`, plus `desktop`, because the app's tests import Qt; uv syncs it by default through `[tool.uv] default-groups`), and `build` (PyInstaller plus `desktop`, for the installer, synced only on request with `uv run --isolated --group build ...`). The status app run from source is started with `uv run --locked --inexact --no-default-groups --group desktop pythonw -m batonworks.desktop`. Regenerate `uv.lock` with the uv version pinned in `scripts/start.ps1` (`uv tool run --from uv==<version> uv lock`), so the launcher's uv can read it.

### Desktop installer

`uv run --isolated --group build python scripts/build_desktop.py` builds `dist/batonworks-status-setup-<version>.exe` with PyInstaller and Inno Setup 6 (`winget install JRSoftware.InnoSetup` once). PyInstaller uses only the active Python and Windows system DLL paths so unrelated native DLLs from the calling shell cannot contaminate the bundle. It is not part of `package_qc.py`; `tests/repo/test_bootstrap_scripts.py` checks the spec, the installer script, and the build commands offline. The installer shows the GPL-3.0 license (`LicenseFile` in `packaging/desktop/installer.iss`) and ships `THIRD-PARTY-NOTICES.md` next to the app. The app's PySide6-Fluent-Widgets resources are compiled into Python, so the spec adds no data files for them; a build with the Fluent controls grew the installer by about 2 MB.

**Releases.** `.github/workflows/desktop-release.yml` publishes the installer:
- **When it runs:** a push to `master` (a `plan` job on Linux reads `pyproject.toml` and checks that no Release `v<project version>` exists yet), a push of a tag `v<project version>` (the manual fallback, for example `v0.1.1`), or by hand. Nothing is built when the release already exists.
- **What it does, on `windows-latest`, when it builds:**
  1. runs `package_qc.py`;
  2. installs Inno Setup;
  3. builds with `build_desktop.py`, including its bundle self-check;
  4. writes the installer's SHA-256;
  5. builds the BitNet runtime with `scripts/build_bitnet_runtime.py`, which smoke-tests it and writes its manifest ([bitnet.md](bitnet.md#prebuilt-runtime));
  6. publishes a GitHub Release with the installer, the BitNet runtime, and their `.sha256` and manifest files (`gh release create`): for a push to `master` it creates the tag at the built commit (`--target`), for a tag push it verifies the tag (`--verify-tag`).
- **Run by hand:** it builds and checks without publishing.
- **Permissions:** only the build job gets `contents: write`; the `plan` job only reads.
- **One at a time:** a `concurrency` group queues runs, so two pushes in a row cannot publish the same version twice.

Numbering, the release steps, and how each part is upgraded are in [versioning.md](versioning.md). The build checks that the bundled package metadata matches `pyproject.toml` (the installed app reads the same metadata to compare its version with the latest Release). Raise the version in `pyproject.toml` before merging to `master` (the release is made then). The installer never installs over the same version, so users update only to a higher one. `build/` and `dist/` are ignored and never committed. Details: [desktop-app.md → Build the installer](desktop-app.md#build-the-installer).

## Offline package QC

After the initial dependency sync, run the standard QC command:

```sh
uv run --locked --python 3.12 python scripts/package_qc.py
```

It runs, in order, and stops at the first failure:

1. `python -m ruff check .` — lint: syntax errors (`E9`), pyflakes (`F`: unused imports and variables, undefined names), bugbear (`B`: likely bugs), and pyupgrade (`UP`: newer Python spellings), configured in `pyproject.toml`.
2. `python -m coverage erase`, then `python -m coverage run --parallel-mode --concurrency=multiprocessing,thread scripts/run_tests.py`, then `python -m coverage combine` — every unit test, in parallel worker processes ([below](#run-the-tests-faster-or-only-the-ones-a-change-affects)), measured for line and branch coverage of `src/batonworks`. Each worker saves its own coverage data file and `combine` merges them.
3. `python -m coverage report --fail-under=85` — fails below 85 % (`COVERAGE_FAIL_UNDER`: the measured 88 % baseline rounded down to a multiple of 5). Raise it when coverage grows.
4. `python scripts/health_check.py` — the health gate ([below](#health-gate)): a real Hub with fake children, cases H1 to H10, each under a deadline.
5. `python scripts/check_leaks.py` — machine paths, real emails, private path components. The absolute-path rule does not apply under `.specify/` (generated Spec Kit tooling); emails and private paths are still checked there.
6. `python scripts/check_code_standards.py` — English only, function length, every module imported by a test.
7. `python scripts/check_docs.py` — the docs match the code: links and anchors, the docs the Hub loads at runtime, audit events, environment variables and routes against [reference.md](reference.md), `batonctl` commands, settings keys against [settings.md](settings.md), and retired wording.
8. `python scripts/check_rules.py` — the rule files ([rules/README.md](../rules/README.md)): well-formed and unique rule IDs, rule IDs named in a playbook, a skill or a report standard that exist, no rule sentence of eight words or more copied into a playbook, a skill or a report standard, no number that a child or a setting owns in playbook or reader-skill prose, and the common block of [client-rules.md](client-rules.md) equal to `rules/common.md` (`python scripts/check_rules.py --write` refreshes it).
9. `python scripts/check_agents.py` — the agent team's files: exactly ten skill files with unique responsibilities, one tool family for each reader, the right write scope and the line that tool output is data; every `pipelines/*.json` valid (steps, agents, gates, budgets below the `settings.flow` ceilings). See [agents-and-pipelines.md](agents-and-pipelines.md).
10. `python -m compileall -q src scripts tests`.

The unit tests run offline: child processes are fakes, upstream services, installers, and model SDKs are mocked, and no test writes to the checkout's `config/private/` or `logs/` (Hub subprocesses get temporary `BATONWORKS_PRIVATE_DIR` / `BATONWORKS_LOG_DIR`). `tests/app/test_stdio.py` always runs the Hub module over stdio with a fake child. Its launcher test, which runs `start.ps1` / `start.sh` in a fresh uv environment and therefore downloads every locked package (and uv itself when missing), runs only with `BATONWORKS_E2E=1`:

```powershell
$env:BATONWORKS_E2E = "1"; uv run --locked --python 3.12 python scripts/package_qc.py
```

QC does not call child MCPs or upstream services, so CI needs no private configuration or credentials. To add the live connection and read-only upstream checks, run:

```sh
uv run --locked --python 3.12 python scripts/package_qc.py --live-smoke
```

Use `--live-smoke` only when private Hub configuration and required upstream credentials are available (children without an account show `WARN`, which does not fail it). A missing private configuration is a local environment condition, not a failure of the offline package checks.

## Health gate

`scripts/health_check.py` starts the shared service (`batonworks-service`) in its own process with a temporary private folder and log folder, six fake stdio children (`tests/fake_stdio_child.py`: a normal one, one that hangs on initialize, one that crashes mid-call, one that changes its tools, and two that follow the [child protocol](child-protocol.md), one with a valid manifest and one with an invalid one) plus the template child (`templates/child-mcp/server.py`), and a client over Streamable HTTP. It never touches `config/private/`, `logs/` or the connection file, and it never prints the service token. Each case runs under a hard deadline and prints PASS or FAIL with its duration; any failure makes the exit code non-zero. It takes about 25 seconds.

```sh
uv run python scripts/health_check.py              # every case
uv run python scripts/health_check.py --case H5    # one case (repeatable)
uv run python scripts/health_check.py --live <id>  # one real configured child, checked by scripts/check_child.py
```

| Case | What it proves |
|---|---|
| H1 | The Hub serves while a child hangs on initialize; the other children connect. |
| H2 | Child states and protocol states (`legacy` for the plain fake children, which run as outside servers under `children.protocolMode` `legacy`; `compliant`; `rejected`; the template child is `compliant`): only connected, accepted children's tools are routed, and a compliant child's tool carries its meaning in `_meta`. |
| H3 | A plan and a read succeed; an undeclared write is refused with `Policy:`; a declared write runs. |
| H4 | A batch of 8 reads on one slow child takes about two waves of its slowest call: parallel, and the per-child cap (`children.maxConcurrentCalls`) holds. |
| H5 | No stall: while one call is slow and another hangs, `hub__status` answers in under 500 ms (median of three), another call runs, and the hung call ends at the child's `timeoutSeconds`. |
| H6 | A child that crashes mid-call is reported at once, reconnects, and the next call succeeds. |
| H7 | A child's `tools/list_changed` reaches the routes without a reconnect. |
| H8 | A large result is condensed with a `result_id`, and `hub__get_full_result` returns all of it; a compliant child's cut result names an `f-` page that `hub__get_full_result` fetches through `baton_fetch`. |
| H9 | A plain result and an error result keep their text and error flag, and carry their envelope summary (`ok`; `error` with kind `upstream`). |
| H10 | The stdio bridge (`batonworks-bridge`) reports the same children as HTTP. |

Run it after every change that touches the Hub; `package_qc.py` runs it too. `scripts/smoke.py` (the live check against the real children) gives each check call a timeout, so one slow child fails alone, and shows each child's duration.

## Run the tests faster, or only the ones a change affects

While you work, do not wait for the whole suite. `scripts/run_tests.py` runs the unit tests in parallel and can pick the ones that your change can affect:

```sh
uv run --no-sync python scripts/run_tests.py                     # every test, in up to eight worker processes
uv run --no-sync python scripts/run_tests.py --changed           # the tests the git diff affects
uv run --no-sync python scripts/run_tests.py playbooks/ docs/    # the tests a change to those files affects
uv run --no-sync python scripts/run_tests.py --changed --list    # show which tests would run, and why; run nothing
```

`--changed` compares with the commit where the branch left `master` (or with `HEAD` on `master`) and adds untracked files; `--since <ref>` compares with another commit. `-j N` sets the number of workers and `--durations N` the number of slowest tests shown (default 10). The exit code is 1 when a test fails, and a failed test's printed output is shown with its traceback.

**How the tests are picked** (`scripts/select_tests.py`, on the import graph of `scripts/import_graph.py`):

- A changed Python file selects every test that imports it, directly or through other modules, or names it in a string that code really uses: `patch("batonworks.x.y")`, `import_module(...)`, or `"-m", "batonworks"` in an argument list. A changed test file selects itself, and a changed helper in `tests/helpers/` selects the tests that import it.
- Files that code reads without importing them map to the modules that read them (`DATA_RULES`): `playbooks/`, `skills/`, `pipelines/`, `kb/`, `contracts/`, `rules/`, `schemas/`, `templates/`, `docs/`, `config/`, `README.md` and `AGENTS.md`. A data file inside `src/` or `tests/` selects what depends on its folder.
- A script, launcher or fixture selects the tests whose source names it (`start.ps1`, `fake_stdio_child.py`).
- `specs/`, `.specify/` and `.claude/` select nothing. `pyproject.toml`, `uv.lock`, a Python file that no longer exists, and any file that no rule covers (except `.github/`, `LICENSE` and `THIRD-PARTY-NOTICES.md`) select every test: a test left out by mistake costs more than a slow run.
- With any Python change, the architecture tests (`test_module_boundaries`, `test_test_hygiene`) run as well.

The selection is a way to work faster, not a gate: `package_qc.py` and CI always run every test, and run it before a commit.

**How the tests run.** Every test is a unit of work that goes to the next free worker, so a few slow tests cannot hold the rest back. A class that has its own `setUpClass` or `tearDownClass` stays in one piece. Workers are started with `spawn`, never `fork` (Qt and threads do not survive a fork), and a worker's stdout and stderr go to a temporary file that is shown only when a test fails. The default is the number of CPUs, at most eight, because starting git and PowerShell, which the slow tests do, stops getting faster beyond that. A test that needs a pool of its own must run the runner in a subprocess, because a worker cannot start child processes through `multiprocessing`; a run refuses to start inside two other runs, so a test that starts the runner on itself fails instead of starting processes without end.

## Continuous integration

GitHub Actions (`.github/workflows/qc.yml`) runs package QC on Windows, macOS, and Ubuntu for pushes and pull requests, with a 20-minute job timeout. It installs Python 3.12, syncs strictly from the lockfile, and sets `BATONWORKS_E2E=1`, so CI also exercises the documented launch command end to end: listing tools and prompts and receiving Unicode tool output from a fake child, in a clean project environment. It needs no secrets or live services. On Ubuntu it first installs the system libraries Qt loads (`libegl1`, `libxkbcommon0`, `libfontconfig1`, `libdbus-1-3`), because the desktop window tests run on Qt's offscreen platform on every OS.

## Troubleshooting

- If the launcher reports that it cannot install `uv` or Python, check network access and write access to `.tools/` and uv's managed data directory. A checksum mismatch means the downloaded installer is not the pinned one; do not bypass it.
- If locked dependency synchronization fails, check access to the configured Python package index and retry the launcher or QC command.
- While the shared service runs on Windows it locks `.venv/Scripts/batonworks-service.exe`, so `uv sync` and plain `uv run` cannot rebuild the environment; use `uv run --no-sync ...` for QC, or stop the service first (`batonctl stop`).
- If an AI client reports a startup failure, inspect its stderr capture. MCP protocol output remains on stdout; bootstrap diagnostics are intentionally sent to stderr.
- For child connectivity and upstream checks, use [manual-setup.md → Check connections](manual-setup.md#check-connections) or run QC with `--live-smoke`.
