# Quickstart: check the playbook standard

1. Run the unit tests and checks:

   ```powershell
   uv run --no-sync python scripts/package_qc.py
   ```

2. Restart the Hub so it reloads the playbooks:

   ```powershell
   .\scripts\batonctl.ps1 restart
   ```

3. From a connected client, plan each playbook and read the answer:
   - It ends with `# Playbook standard`, exactly once (also for `jira-ticket-bug`).
   - `hub__workflow status` shows the new decisions: `no_errors` in `service-errors` stage `logs`, `has_code_reference` in `jira-ticket-bug` stage `ticket`, `check_ticket` and `check_impact` in `pr-review` stage `review`.
4. Plan `pr-review` while one of its three children is disconnected: the plan is refused; plan again with `servers` set to the connected children.
5. Run the connection check:

   ```powershell
   uv run --no-sync python scripts/smoke.py
   ```
