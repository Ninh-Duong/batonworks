# Tasks: One rule hierarchy per MCP and playbook, and one owner per intent

**Spec**: [spec.md](spec.md) · **Plan**: [plan.md](plan.md) · **Branch**: `feat/014-015-hang-fixes-rule-hierarchy`

`[T]` writes a test first (it must fail before the code task). Every phase ends with the same three gate tasks. Paths are relative to the repo root.

## Phase P1 - Rules framework and the check (AC-1)

- [x] T001 [T] `tests/repo/test_check_rules.py` (new): each rule of the check passes on a good temporary tree and fails with a message naming the file for a duplicate ID, a malformed ID, an unknown `Rules:` reference, a child folder with a missing file, a copied 8-word sentence, a child-owned number in playbook prose, and a differing common block.
- [x] T002 `scripts/check_rules.py` (new): the six rules as small functions, a `main`, and `--write` to refresh the common block (Plan §The check).
- [x] T003 `rules/README.md` and `rules/common.md` (new): the levels, the ID format and the number rule; COMMON-R01 to R17 from `docs/client-rules.md` and the playbook standard's shared Never list.
- [x] T004 `docs/client-rules.md`: add the `<!-- common:start/end -->` block (written by `check_rules.py --write`); remove from the prose the rules the block now holds; raise `Version:`.
- [x] T005 `scripts/package_qc.py`, `core/config.py` (`RULES_ROOT`), `scripts/select_tests.py` (map `rules/` to the check and the instructions tests), `docs/packaging-and-qc.md`, `AGENTS.md` (the table row for rules).
- [x] T006 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T007 Gate: `/ponytail-review` on the phase diff; fix valid findings.
- [x] T008 Gate: `uv run python scripts/package_qc.py` passes; commit.

## Phase P2 - Per-MCP rules, skills and setup (AC-2)

- [x] T010 [T] `tests/hub/test_instructions.py` (or the existing instructions test): `child_contract` returns `rules.md` then `skills.md` and no `setup.md` text; `runtime_contract` no longer exists; the `/<server-id>` prompt and `hub__plan` return the same text; the read-source write rule is in a plan's contract.
- [x] T011 Split `contracts/mcp-server-logs.md` into `contracts/mcp-server-logs/{rules,skills,setup}.md` (Plan §Content moves); delete the old file.
- [x] T012 Same for `mcp-jira-sync` (drop the "Task: a ticket key" recipe; one sync rule for C2, C3).
- [x] T013 Same for `mcp-pr-companion` (one refresh rule for C4; "ask before write-capable readers" as a rule).
- [x] T014 Same for `mcp-read-source` (the write rule moves from Setup to `rules.md`, C11).
- [x] T015 Same for `mcp-sqlserver` (add the read-only and personal-data rule; `TOP`, not `LIMIT`, C7).
- [x] T016 `src/batonworks/hub/instructions.py`, `hub/server.py`, `hub/planning/*.py`: the loader change; delete `_SKIP_CONTRACT_PREFIXES` and `runtime_contract`.
- [x] T017 `scripts/check_docs.py`, `scripts/smoke.py`, `scripts/select_tests.py`, `contracts/README.md` (template for the three files), and every doc and test that links `contracts/<id>.md` (`AGENTS.md`, `docs/*.md`, `README.md`, `playbooks/README.md`).
- [x] T018 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T019 Gate: `/ponytail-review` on the phase diff; fix valid findings.
- [x] T020 Gate: `uv run python scripts/package_qc.py` passes; commit.

## Phase P3 - Flow agents load the same rules (AC-3)

- [x] T030 [T] `tests/agents/test_rules.py` (new): `rules_for(("jira",))` is common rules + `contracts/mcp-jira-sync/rules.md` + `skills.md`; an agent with no tool family gets the common rules only; the prompt of each reader starts with the rules and ends with its skill body.
- [x] T031 `src/batonworks/agents/rules.py` (new) and `agents/roster.py`: the prefix; the "data" sentence is checked in `rules/common.md`.
- [x] T032 `skills/{ticket,source,data,runtime,pr}.md`: keep role and output only; add `Rules:` lines where a rule is needed; remove copied rule text (C3, C7, C8).
- [x] T033 `tests/agents/test_agent_prompts.py`, `scripts/check_agents.py`: move the phrase checks to the rule files and the prefix.
- [x] T034 Docs: `docs/agents-and-pipelines.md` (how a reader prompt is built).
- [x] T035 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T036 Gate: `/ponytail-review` on the phase diff; fix valid findings.
- [x] T037 Gate: `uv run python scripts/package_qc.py` passes; commit.

## Phase P4 - Thin playbooks, one report standard (AC-4)

- [x] T040 `playbooks/{rcid-bug,service-errors,jira-ticket-bug,pr-review,source-search,ticket-review,change-review}.md`: replace copied rules with `Rules:` lines; remove child-owned numbers (C5, C6); keep stage limits in the workflow JSON.
- [x] T041 `playbooks/change-review.md`: `auto_sync_missing` on the ticket node (C13); `tests/hub/test_change_review.py`.
- [x] T042 `playbooks/shared/playbook-standard.md`, `kb/standards/{investigation,pr-review,ticket-analysis}.md` and `src/batonworks/flow/defaults/`: one set of shapes and one severity scale (C9, C10); copies stay equal.
- [x] T043 `tests/hub/test_playbooks.py`, `tests/flow/test_pipelines.py`: update to the new text.
- [x] T044 Docs: `playbooks/README.md` (the `Rules:` line, no numbers in prose), `docs/usage-policy.md`.
- [x] T045 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T046 Gate: `/ponytail-review` on the phase diff; fix valid findings.
- [x] T047 Gate: `uv run python scripts/package_qc.py` passes; commit.

## Phase P5 - Routing and BitNet (AC-5, AC-6)

- [x] T050 [T] `tests/hub/test_server_instructions.py`: the built instructions, cut at 4096, contain the whole routing table and `COMMON-R01`; the first 512 characters hold the routing summary.
- [x] T051 `docs/client-rules.md`, `src/batonworks/hub/instructions.py` (`INSTRUCTIONS_SUMMARY`): the routing table first; remove "may fill ... time window" (C1).
- [x] T052 `docs/clients/templates/batonworks/SKILL.md`, `batonworks.toml`, `docs/connecting-a-client.md`, `README.md`: route by the table; catalog written once (C14, FR-033).
- [x] T053 [T] `tests/agents/` Planner test: an anchored request yields "use playbook X"; `skills/planner.md` gets the rule.
- [x] T054 [T] `tests/hub/test_bitnet_rules.py`, `test_bitnet_planner.py`: no window from "today", "24h", "yesterday", "this week"; seven playbooks known; a Jira key with "review" gives `ticket-review`.
- [x] T055 `src/batonworks/hub/ext/bitnet/rules.py`, `planner.py`, `core/extensions.py` (hints without a window), `hub/planning/merge.py`; `docs/bitnet.md`, `docs/usage-policy.md`.
- [x] T056 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T057 Gate: `/ponytail-review` on the phase diff; fix valid findings.
- [x] T058 Gate: `uv run python scripts/package_qc.py` passes; commit.

## Phase P6 - Code dedupe (AC-7)

- [x] T060 [T] `tests/core/test_tool_meta.py`, `tests/hub/test_policy.py`: `CONTINUE_REFRESH_TOOLS` equals `CACHE_SYNC_TOOLS` plus `pr__get_pr_sync_status` and is the only list; `hub__provide_job_input` accepts `uat` for a project that allows it and refuses one it does not.
- [x] T061 `core/tool_meta.py`, `hub/planning/policy.py`, `flow/compat_jobs.py`.
- [x] T062 Gate: `uv run python scripts/run_tests.py --changed` passes.
- [x] T063 Gate: `/ponytail-review` on the phase diff; fix valid findings.
- [x] T064 Gate: `uv run python scripts/package_qc.py` passes; commit.

## Phase Close (AC-8)

- [x] T070 `/speckit-converge`: check the code against `spec.md`; fix gaps or record deviations.
- [x] T071 `uv run python scripts/package_qc.py` and `uv run python scripts/smoke.py` pass (the SQL `stg` and `prod` smoke failure is environmental).
- [x] T072 Spec status `Implemented`; commit; push the branch; merge into `master`; push `master`.
