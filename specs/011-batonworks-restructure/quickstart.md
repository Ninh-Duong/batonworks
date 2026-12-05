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

Order on the user's machine:

1. Merge the Phase B change. The release workflow publishes `batonworks-status-setup-<version>.exe`.
2. Rename the repository in GitHub (Settings → Repository name → `batonworks`), and update the "About" description to match `pyproject.toml`.
3. In the old folder, run `git pull`, then `git remote set-url origin https://github.com/<owner>/batonworks.git`.
4. Stop the service: `powershell -ExecutionPolicy Bypass -File scripts/hubctl.ps1 stop` (old name, last time).
5. Rename the folder `mcp-hub` → `batonworks`.
6. Double-click `Setup.cmd`. Step "Move from mcp-hub" prints the migration table.
7. Restart each AI client, then check:

```powershell
git grep -i -E "mcp[-_]hub" -- . ":!docs/history" ":!src/batonworks/ops/migrate.py"   # expect only former-name notes
powershell -ExecutionPolicy Bypass -File scripts/batonctl.ps1 status
```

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
