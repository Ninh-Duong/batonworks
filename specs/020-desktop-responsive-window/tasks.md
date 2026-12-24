# Tasks: Resizable batonworks Status window

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md) · **Branch**: `feat/020-desktop-responsive-window`

Gate of every code phase: `run_tests.py --changed`, `health_check.py`, `/ponytail-review`, then a local commit.

- [x] T001 P0: spec, plan and tasks.
- [x] T010 P1: `Row`, `UsageRow`, `FadingLog`, the update summary and the client usage cut text to their real width (FR-005), with tests.
- [x] T020 P2: `shell.py`, pages, navigation, breakpoints, full screen, saved geometry, mini bar (FR-001 to FR-004, FR-006 to FR-009), with tests.
- [x] T030 P3: keyboard rows, heading size, icons, accessible names, tab row alignment, footer gap (FR-010), with tests.
- [x] T040 P4: `--size` for the screenshot review, `docs/desktop-app.md`, resize timing with and without glass.
- [x] T041 P4: `package_qc.py` and `smoke.py`.
