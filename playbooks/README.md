# Playbooks

A playbook is a recipe for one kind of task: which batonworks tools to call, in which order, how narrow each call must be, and when to stop. An agent selects one with `hub__plan` (`playbook: "<id>"`). The Hub returns the steps, together with the project's log targets, and enforces the playbook's limits ([usage-policy.md](../docs/usage-policy.md#playbooks)). The same files serve every client (Antigravity, Codex, Claude Code, …).

## File layout

Keep each playbook in its own file. This README is the shared catalog: summarize when to use each playbook and link to its definition. Edit the individual file to change its tools, steps, limits or answer format; do not duplicate those definitions here.

```text
playbooks/
  README.md            # Catalog of all playbooks
  log-errors.md        # Investigate one request (an rcid) or the errors of one service
  jira-ticket-bug.md   # Start an investigation from a Jira ticket
  ticket-review.md     # Review requirements and their reverse impact before coding (two gates)
  pr-review.md         # Review a pull request
  source-search.md     # Search a registered source repository
  change-review.md     # Review local git changes, caller impact, duplicates, and /ponytail
  shared/
    playbook-standard.md  # Evidence, outcomes and confidence for every playbook; points to kb/standards/ for the answer shapes and severity
```

At startup, the Hub loads each Markdown definition in this directory (not its subfolders) and skips README.md. It builds the playbook choices for `hub__plan` from each file's `id` and `when`, and appends `shared/playbook-standard.md` once to every playbook body. The catalog is for navigation, not a second runtime configuration. Use `includes` to reuse another playbook's definition instead of copying it.

A plan with a workflow is told in stages. It answers with its own playbook, the standard and the child contracts that the first stage needs. The Hub removes the `workflow` JSON block from what it sends, because every workflow answer already names the stage, its tools and its report options. An included playbook and another child's contract follow once, when a stage first needs them; a continuation (`continue_from`) repeats nothing; and the report standard that `report` names arrives when the workflow reaches `ready`.

## Catalog

| Playbook | Use it when |
|---|---|
| [log-errors](log-errors.md) | The user gives an rcid, request ID or correlation ID, or names a service, and wants to know what failed. |
| [jira-ticket-bug](jira-ticket-bug.md) | The user gives a Jira issue for a bug. |
| [ticket-review](ticket-review.md) | Review a ticket before coding: requirements with their latest source, signal-driven questions for Product, BE, DB, FE and QC, the current code on the target branch, the reverse impact of each candidate change, and the prod baseline; report in `kb/standards/ticket-review.md`. |
| [pr-review](pr-review.md) | The user wants a correctness review of a pull request. |
| [source-search](source-search.md) | The user asks to search or count code in a registered repository. |
| [change-review](change-review.md) | The user wants to review workspace git changes or a newly coded feature for caller impact, duplicate helpers, missing tests, bug confirmations, `/ponytail` suggestions, and a Mermaid workflow diagram. |

## Writing a playbook

Create `playbooks/<id>.md`. The `id` must match the file name and use lowercase letters, digits, and `-`. Start the file with frontmatter; the Hub reads it at start:

| Key | Required | Meaning |
|---|---|---|
| `id` | yes | The name agents pass to `hub__plan`. |
| `when` | yes | One sentence that says which input this playbook is for. `hub__plan` lists it, so agents choose by it. |
| `servers` | yes | `[a, b]`: the child server IDs the playbook uses. A plan may name only these. |
| `tools` | yes | `[a, b]`: the only Hub tools the plan may call. `hub__batch` is allowed when every call inside it is listed here. |
| `max_limit` | no | The largest `limit` argument any call may pass. |
| `needs` | no | `[logs]`: log stages require a registered project/environment and targets. Workflow plans may wait for missing inputs; Jira can read its ticket before log targets exist. `[source]`: source access requires a registered project. |
| `includes` | no | `[a, b]`: other playbooks whose servers, tools, and steps are added. Included playbooks cannot include others. |
| `report` | no | `<name>`: the report standard `kb/standards/<name>.md` that the Hub sends when the workflow reaches `ready`. |

A list value may continue on indented lines.

After the frontmatter, write for the agent with these `##` sections, in this order:

1. `## Goal`: one or two sentences.
2. `## Steps and tool inputs`: numbered steps, each with the name of its workflow stage. Each step names the exact tool and arguments, where each input comes from, the permission it needs, the evidence it expects, the decision to report, and when to stop. Start narrow and say how to widen.
3. Optional extra sections, such as a scope section.
4. `## Answer and stop conditions`: start with "Use the **Investigation**, **Review** or **Requirements** answer of the playbook standard", then the playbook's own required elements and stop conditions.
5. `## Never`: the mistakes this task invites.
6. `## Workflow definition`: the `workflow` block.

Rules for the text:

- Keep it short: the plan answer carries the whole body plus the standard. Write for an agent that does not see the JSON: name every decision exactly as in `reports` (`need_source`, `sufficient`). Do not repeat what `shared/playbook-standard.md` says.
- Cite a rule by its ID and never repeat it. Every rule has one home and one ID: `COMMON-Rnn` in [rules/common.md](../rules/common.md), and `LOGS`, `JIRA`, `PR`, `SRC` or `SQL` with `-Rnn` in `contracts/<server-id>/rules.md` ([rules/README.md](../rules/README.md)). The Hub sends the common rules and each planned child's rules with the plan, so a step that needs one writes its ID in parentheses, such as `(LOGS-R02)`, and keeps only what is specific to the playbook: the tool inputs, the decision to report and the stop condition. A `Never` bullet that restates a rule becomes a short pointer to its ID.
- State no number a child owns, such as a row, line or file cap or a scan limit: write "the limit of the tool" and rely on the returned `truncated` and `total`. A playbook may name its own `max_limit` in the frontmatter and its stage limits in the `workflow` block, because the Hub enforces them.
- `scripts/check_rules.py` (run by `package_qc.py`) fails on an unknown rule ID, on a rule sentence copied into a playbook or the playbook standard, and on a number a child owns in the prose.
- Write every argument the Hub checks in a call signature, such as `source__read(project, env, path, start_line, max_lines)`. `env` belongs in every log, SQL and source call: a plan with an environment refuses a call without it. A test runs each source, log and SQL signature through the policy checks.
- List in `tools` only what a stage of the workflow offers.
- Describe each tool as it behaves (its `skills.md` in `contracts/<server-id>/`).
- The answer shapes (Investigation, Review) and the two severity levels, Blocking and Advice, are written once in `kb/standards/`; a playbook points to them through the playbook standard and lists only what it adds.

Name only tools that are in `config/hub.example.json`. `tests/hub/test_playbooks.py` checks this, the section order, the answer shape, and that every playbook loads and carries the standard once.

A playbook change takes effect at the next Hub start (`batonctl restart`).

## Workflow definitions

Each shipped playbook includes one fenced `workflow` block containing JSON with entry, inputs, nodes and optional entry_choices/subflows. Each node declares tools, requires and reports (event to target stage). A ticket stage may set `auto_sync_missing`, so that the Hub syncs a never-synced ticket once inside the read (`force=false`); the ticket stages of jira-ticket-bug, pr-review, ticket-review and change-review do. A report target may be a fixed stage or a data-only input/present/missing branch; this only tests whether a bound input exists, never executes expressions. Optional arguments declares literal per-tool argument constraints, such as Error before related Warning logs. Optional after maps a tool to a prerequisite tool; diff context must follow the same file's diff. Terminal targets are ready or blocked. Invalid tools, targets, references and graph cycles fail startup. There is no script/condition evaluation.

Use explicit subflows to reference another definition: Jira declares log-errors and reports to @log-errors. A target `@<subflow>` enters the subflow's entry stage; a target `<subflow>.<stage>` enters one of its stages directly (Jira's `has_code_reference` enters `log-errors.source`). A subflow's playbook must also be in `includes`, so its tools are declared. One level is supported; recursive/nested subflows are rejected. includes still combines tools/prose, not graphs. Keep graph and prose tool names and branches in agreement.

Every step must document its tool, input provenance, required permission, expected evidence, next decision and stop condition. Generic report/finish actions, waiting context, refresh continuation and receipt semantics are defined once in [usage policy](../docs/usage-policy.md#client-workflow-harness).

| Playbook | Branches to maintain and test |
|---|---|
| log-errors | Cache hit/miss/insufficient; start from an rcid, a service or neither (`logs__list_openobserve_services`, then bind the service); no Error rows (`no_errors` to `warnings`, which needs a service); follow one error's request; optional source; missing time; access failure; truncated data. |
| jira-ticket-bug | Cached/missing/stale ticket; refresh granted/declined; optional listed attachment; rcid/service branch (`@log-errors`); code-reference branch (`log-errors.source`); data branch (read-only SQL); missing facts; conflicting env. |
| pr-review | Missing URL; permission for the write-capable readers in the first plan; context/files/test changes/diffs; optional same-file context/threads; revision change; opt-in `check_ticket` and `check_impact` after the review; re-planning without a disconnected child; limited/no findings. |
| source-search | Search (symbol or text mode), entry lookup or direct user path; symbol read, outline and trace in the read stage; locations/explanation/observed count; no matches; truncated/bounded search; unknown project. |
| ticket-review | Requirement inventory and signal-driven gaps; cache permissions; gate 1 (aliases, related keys, target and baseline environments); related tickets; `map_current` (every alias read); `impact` (reverse-impact recipes, its own call required, baseline branch for the files with candidate changes); gate 2 `confirm_findings` (answered or skipped). |
| change-review | Optional Jira ticket/related-ticket context; git collection including staged, untracked and renamed files; `changed_paths` + multi-source impact scan (changed code from the workspace only; callers by `source__callers`, then bounded `source__search`; duplicates; tests); Gate 1 risk confirmation (`confirm_risks`); `/ponytail` simplification scan (`ponytail_check`) awaiting approval; end-to-end Mermaid workflow diagram. |

`ticket-review` and `change-review` opt into `multi_source` and `multi_ticket`. In `ticket-review`, an interaction-only confirmation node (`confirm_sources`) requires successful ticket evidence before selecting registered `be_project`/`db_project`/`fe_project` aliases, optional `related_issue_keys` and `baseline_env`, and the target `env` when the plan has none, and a second one (`confirm_findings`) requires source evidence before the report. In `change-review`, `impact_scan` requires `source_selection` and comma-separated relative `changed_paths` (locked after the first `source__*` call), then stops at `confirm_risks` (requiring source evidence via `evidence_any`) before `ponytail_check` and `ready`. `source_coverage` requires source evidence from every selected alias, read in that stage, before reporting stage completion. `baseline_reads` lets a stage read a code tool's branch `env` other than the plan's (in `ticket-review`, only `impact` compares with the baseline branch; `map_current` reads the target). Other playbooks retain their original project and ticket restrictions.
