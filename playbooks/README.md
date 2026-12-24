# Playbooks

A playbook is a recipe for one kind of task: which batonworks tools to call, in which order, how narrow each call must be, and when to stop. An agent selects one with `hub__plan` (`playbook: "<id>"`). The Hub returns the steps, together with the project's log targets, and enforces the playbook's limits ([usage-policy.md](../docs/usage-policy.md#playbooks)). The same files serve every client (Antigravity, Codex, Claude Code, …).

## File layout

Keep each playbook in its own file. This README is the shared catalog: summarize when to use each playbook and link to its definition. Edit the individual file to change its tools, steps, limits or answer format; do not duplicate those definitions here.

```text
playbooks/
  README.md            # Catalog of all playbooks
  rcid-bug.md          # Investigate one request or correlation ID
  jira-ticket-bug.md   # Start an investigation from a Jira ticket
  ticket-review.md     # Review requirements and their reverse impact before coding (two gates)
  service-errors.md    # Investigate errors for one service
  pr-review.md         # Review a pull request
  source-search.md     # Search a registered source repository
  change-review.md     # Review local git changes, caller impact, duplicates, and /ponytail
  shared/
    playbook-standard.md  # Evidence, outcomes and confidence for every playbook; points to kb/standards/ for the answer shapes and severity
```

At startup, the Hub loads each Markdown definition in this directory (not its subfolders) and skips README.md. It builds the playbook choices for `hub__plan` from each file's `id` and `when`, and appends `shared/playbook-standard.md` once to every playbook body, after `includes` are merged, so every plan answer carries it. The catalog is for navigation, not a second runtime configuration. Use `includes` to reuse another playbook's definition instead of copying it.

## Catalog

| Playbook | Use it when |
|---|---|
| [rcid-bug](rcid-bug.md) | The user gives an rcid, request ID, or correlation ID. |
| [jira-ticket-bug](jira-ticket-bug.md) | The user gives a Jira issue for a bug. |
| [ticket-review](ticket-review.md) | Review a ticket before coding: requirements with their latest source, signal-driven questions for Product, BE, DB, FE and QC, the current code on the target branch, the reverse impact of each candidate change, and the prod baseline; report in `kb/standards/ticket-review.md`. |
| [service-errors](service-errors.md) | The user names a service, without an rcid. |
| [pr-review](pr-review.md) | The user wants a correctness review of a pull request. |
| [source-search](source-search.md) | The user asks to search or count code in a registered repository. |
| [change-review](change-review.md) | The user wants to review workspace git changes or a newly coded feature for caller impact, duplicate helpers, bug confirmations, `/ponytail` suggestions, and a Mermaid workflow diagram. |

## Writing a playbook

Create `playbooks/<id>.md`. The `id` must match the file name and use lowercase letters, digits, and `-`. Start the file with frontmatter; the Hub reads it at start:

| Key | Required | Meaning |
|---|---|---|
| `id` | yes | The name agents pass to `hub__plan`. |
| `when` | yes | One sentence that says which input this playbook is for. `hub__plan` lists it, so agents choose by it. |
| `servers` | yes | `[a, b]`: the child server IDs the playbook uses. A plan may name only these. |
| `tools` | yes | `[a, b]`: the only Hub tools the plan may call. `hub__batch` is allowed when every call inside it is listed here. |
| `max_limit` | no | The largest `limit` argument any call may pass. |
| `granted_by`, `granted_writes` | no | A workflow input (such as `pr_url`) and the playbook's cache-refreshing readers that need no question once the plan is bound to it: the user gave that item to be read. Only cache refreshes are granted, never another write. |
| `needs` | no | `[logs]`: log stages require a registered project/environment and targets. Workflow plans may wait for missing inputs; Jira can read its ticket before log targets exist. `[source]`: source access requires a registered project. |
| `includes` | no | `[a, b]`: other playbooks whose servers, tools, and steps are added. Included playbooks cannot include others. |

A list value may continue on indented lines.

After the frontmatter, write for the agent with these `##` sections, in this order:

1. `## Goal`: one or two sentences.
2. `## Steps and tool inputs`: numbered steps. Each step names the exact tool and arguments, where each input comes from, the permission it needs, the evidence it expects, the decision to report, and when to stop. Start narrow and say how to widen.
3. Optional extra sections, such as a scope section.
4. `## Answer and stop conditions`: start with "Use the **Investigation**, **Review** or **Requirements** answer of the playbook standard", then the playbook's own required elements and stop conditions.
5. `## Never`: the mistakes this task invites.
6. `## Workflow definition`: the `workflow` block.

Rules for the text:

- Keep it short: every plan answer and every continuation carries the whole body plus the standard. Do not repeat what `shared/playbook-standard.md` says.
- Cite a rule by its ID and never repeat it. Every rule has one home and one ID: `COMMON-Rnn` in [rules/common.md](../rules/common.md), and `LOGS`, `JIRA`, `PR`, `SRC` or `SQL` with `-Rnn` in `contracts/<server-id>/rules.md` ([rules/README.md](../rules/README.md)). The Hub sends the common rules and each planned child's rules with the plan, so a step that needs one writes its ID in parentheses, such as `(LOGS-R02)`, and keeps only what is specific to the playbook: the tool inputs, the decision to report and the stop condition. A `Never` bullet that restates a rule becomes a short pointer to its ID.
- State no number a child owns, such as a row, line or file cap or a scan limit: write "the limit of the tool" and rely on the returned `truncated` and `total`. A playbook may name its own `max_limit` in the frontmatter and its stage limits in the `workflow` block, because the Hub enforces them.
- `scripts/check_rules.py` (run by `package_qc.py`) fails on an unknown rule ID, on a rule sentence copied into a playbook or the playbook standard, and on a number a child owns in the prose.
- Describe each tool as it behaves (its `skills.md` in `contracts/<server-id>/`).
- The answer shapes (Investigation, Review) and the two severity levels, Blocking and Advice, are written once in `kb/standards/`; a playbook points to them through the playbook standard and lists only what it adds.

Name only tools that are in `config/hub.example.json`. `tests/hub/test_playbooks.py` checks this, the section order, the answer shape, and that every playbook loads and carries the standard once.

A playbook change takes effect at the next Hub start (`batonctl restart`).

## Workflow definitions

Each shipped playbook includes one fenced `workflow` block containing JSON with entry, inputs, nodes and optional entry_choices/subflows. Each node declares tools, requires and reports (event to target stage). A ticket stage may set `auto_sync_missing`, so that the Hub syncs a never-synced ticket once inside the read (`force=false`); the ticket stages of jira-ticket-bug, pr-review, ticket-review and change-review do. A report target may be a fixed stage or a data-only input/present/missing branch; this only tests whether a bound input exists, never executes expressions. Optional arguments declares literal per-tool argument constraints, such as Error before related Warning logs. Optional after maps a tool to a prerequisite tool; diff context must follow the same file's diff. Terminal targets are ready or blocked. Invalid tools, targets, references and graph cycles fail startup. There is no script/condition evaluation.

Use explicit subflows to reference another definition: Jira declares rcid-bug and service-errors and reports to @rcid-bug or @service-errors. A target `@<subflow>` enters the subflow's entry stage; a target `<subflow>.<stage>` enters one of its stages directly (Jira's `has_code_reference` enters `service-errors.source_search`). A subflow's playbook must also be in `includes`, so its tools are declared. One level is supported; recursive/nested subflows are rejected. includes still combines tools/prose, not graphs. Keep graph and prose tool names and branches in agreement.

Every step must document its tool, input provenance, required permission, expected evidence, next decision and stop condition. Generic report/finish actions, waiting context, refresh continuation and receipt semantics are defined once in [usage policy](../docs/usage-policy.md#client-workflow-harness).

| Playbook | Branches to maintain and test |
|---|---|
| rcid-bug | Cache hit/miss/insufficient; request error/no error; optional service/source; missing time; access failure; timeline and change context. |
| jira-ticket-bug | Cached/missing/stale ticket; refresh granted/declined; optional listed attachment; rcid/service branch; code-reference branch (`service-errors.source_search`); missing facts; conflicting env. |
| service-errors | Cache hit/miss; service selection; window counts (`logs__list_openobserve_services` in the plan window); no errors (`no_errors` → `warning_logs`); selected error group; request/source follow-up; truncated data. |
| pr-review | Missing URL; readers granted by the `pr_url`, and none before it is known; context/files/test changes/diffs; optional same-file context/threads; revision change; opt-in `check_ticket` and `check_impact` after the review; re-planning without a disconnected child; limited/no findings. |
| source-search | Search (symbol or text mode), entry lookup or direct user path; symbol read, outline and trace in the read stage; locations/explanation/observed count; no matches; truncated/bounded search; unknown project. |
| ticket-review | Requirement inventory and signal-driven gaps; cache permissions; gate 1 (aliases, related keys, target and baseline environments); related tickets; `map_current` (every alias read); `impact` (reverse-impact recipes, its own call required, baseline branch); gate 2 `confirm_findings` (answered or skipped). |
| change-review | Optional Jira ticket/related-ticket context; git collection including staged, untracked and renamed files; `changed_paths` + multi-source impact scan (callers by bounded `source__search`, callees by `source__trace`, tests); Gate 1 risk confirmation (`confirm_risks`); `/ponytail` simplification scan (`ponytail_check`) awaiting approval; end-to-end Mermaid workflow diagram. |

`ticket-review` and `change-review` opt into `multi_source` and `multi_ticket`. In `ticket-review`, an interaction-only confirmation node (`confirm_sources`) requires successful ticket evidence before selecting registered `be_project`/`db_project`/`fe_project` aliases, optional `related_issue_keys` and `baseline_env`, and the target `env` when the plan has none, and a second one (`confirm_findings`) requires source evidence before the report. In `change-review`, `impact_scan` requires `source_selection` and comma-separated relative `changed_paths` (locked after the first `source__*` call), then stops at `confirm_risks` (requiring source evidence via `evidence_any`) before `ponytail_check` and `ready`. `source_coverage` requires source evidence from every selected alias, read in that stage, before reporting stage completion. `baseline_reads` lets a stage read a code tool's branch `env` other than the plan's (in `ticket-review`, only `impact` compares with the baseline branch; `map_current` reads the target). Other playbooks retain their original project and ticket restrictions.
