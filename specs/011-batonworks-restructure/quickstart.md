# Quickstart: verifying batonworks phase by phase

Run every command from the repository root. Use `uv run --no-sync` while the shared service is running (AGENTS.md).

## Every phase

```powershell
uv run python scripts/package_qc.py
uv run python scripts/smoke.py
```

## A — Restructure (old name)

```powershell
# Forbidden import fails QC: add `from mcp_hub.flow import engine` to a hub module, run the boundary test, expect "hub -> flow", revert.
uv run python -m unittest discover -s tests -p "test_module_boundaries.py"
# No runtime files left under docs/
git ls-files docs/agents docs/playbooks docs/mcps      # expect no output
```

The client tool list and `hub__plan` results are the same as before the change (the test suite compares them).

## B — Rename and migration

Order on the user's machine (the same as [contracts/migration.md](contracts/migration.md#order-on-the-users-machine)):

1. Merge the Phase B change. The release workflow publishes `batonworks-status-setup-<version>.exe`.
2. Close the AI clients. Stop the old Hub with `powershell -ExecutionPolicy Bypass -File scripts/hubctl.ps1 stop` (old name, last time) and close the old Status app. Do this before the pull: the pull removes `hubctl.ps1`.
3. In the old folder, run `git pull`.
4. Rename the repository in GitHub (Settings → Repository name → `batonworks`), update the "About" description to match `pyproject.toml`, then run `git remote set-url origin https://github.com/<owner>/batonworks.git`.
5. Rename the folder `mcp-hub` → `batonworks`.
6. Double-click `Setup.cmd`. Step "Move from mcp-hub" prints the migration table. A client file whose paths still go through the old folder stays `manual` until step 5 is done; run Setup again after it.
7. Restart each AI client, run `batonctl pins` to accept the child tool definitions that changed with the rename, then check:

```powershell
git grep -i -E --untracked "mcp[-_]hub|hubctl" -- . ":!specs" ":!docs/history" ":!README.md" ":!docs/architecture.md" ":!docs/connecting-a-client.md" ":!docs/manual-setup.md" ":!docs/operations/shared-agent-hub.md" ":!packaging/desktop/installer.iss" ":!scripts/batonctl.ps1" ":!scripts/setup.ps1" ":!src/batonworks/ops/migrate.py" ":!tests/helpers/profile.py" ":!tests/ops/test_migrate.py" ":!tests/repo/test_bootstrap_scripts.py" ":!tests/repo/test_old_name_gone.py" ":!tests/repo/test_setup_script.py"   # expect no output
powershell -ExecutionPolicy Bypass -File scripts/batonctl.ps1 status
```

The `git grep` excludes exactly what `tests/repo/test_old_name_gone.py` allows (`specs/`, `docs/history/` and its `ALLOWED` files), so it prints nothing when that test passes; run the test to check the file names too.

In Claude Code, `/mcp` lists `batonworks`, and `/batonworks` is available.

## C — Analyze a ticket

```text
/batonworks read ticket AB-123 and analyze it for me
```

Expected:
1. The workflow is shown, with Planner → Ticket + Source → Analyst and a reason for each optional agent.
2. No approval prompt appears.
3. The report follows `kb/standards/ticket-analysis.md`, and every finding cites a `source_id`.
4. The run ends with "What next?" and the options implement, investigate-more, write-tests and stop.

```powershell
uv run python scripts/private_config.py agent-status   # 10 agents, readiness only, no values
```

## D — Investigate and review

The existing `hub__submit_issue` flow works unchanged. `/batonworks review <PR URL>` reports cited findings and posts nothing.

## E — Implement

1. Pick "implement" after an analysis. The run waits at gate `plan`.
2. Approve it in batonworks Status or with `baton approve <run_id> plan`.
3. Expected: a worktree under `.batonworks/worktrees/<run_id>/`, locked test files, at most 2 review rounds, and then gate `diff`.
4. Approve with `baton approve <run_id> diff`. Expected: the branch is pushed, the prefilled pull request link is printed, and nothing is merged.
