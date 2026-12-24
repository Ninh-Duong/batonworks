# Tasks: Access switches for each child MCP

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md) · **Branch**: `feat/021-mcp-access-switches`

Gate of every code phase: `run_tests.py --changed`, `health_check.py`, `/ponytail-review`, then a local commit.

- [x] T001 A0: spec, plan and tasks.
- [x] T010 A1: `core/access.py`, config, protocol 1.1 (schema, checks, `check_child.py`, template, `docs/child-protocol.md`), with tests (FR-001 to FR-003, FR-009).
- [x] T020 A2: the gate, `hub__plan`, `hub__status`, next pages, audit (FR-004 to FR-007), with tests.
- [x] T030 A3: saving a switch and the settings API (FR-003, FR-008), with tests.
- [x] T040 A4: the five child repositories on protocol 1.1 (one branch and local commit each), the Hub's fixtures, contracts and playbooks.
- [x] T050 A5: the switches in the desktop app (FR-008), with tests and screenshots.
- [x] T060 A6: docs, `AGENTS.md`, `package_qc.py` and `smoke.py`.
