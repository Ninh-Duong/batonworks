# Research: Playbook standard and weakness fixes

## Standards applied

| Standard | Rule taken | Applied in |
|---|---|---|
| [Anthropic skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) | Concise text, one consistent structure, checklists for fragile steps, no repeated blocks | FR-001–FR-006, FR-042 |
| [Google engineering practices: what to look for in a code review](https://google.github.io/eng-practices/review/reviewer/looking-for) | Design, functionality (edge cases, concurrency), complexity, tests, naming, comments, documentation | FR-032, FR-033 |
| [Conventional Comments](https://conventionalcomments.org/) | A label on each finding (issue, suggestion, question, nitpick) and a blocking or non-blocking decoration | FR-002, FR-033 |
| Incident triage practice ([GitLab runbooks](https://runbooks.gitlab.com/tutorials/diagnosis/), [Last9](https://last9.io/blog/incident-response-automation-playbook/)) | Ask "what changed" early, build a timeline, point every claim at evidence | FR-020–FR-026 |
| INVEST, Definition of Ready, Given/When/Then, ISO 25010 quality characteristics | Testable, small, independent requirements; explicit non-functional requirements | FR-040 |
| OWASP code review guidance | Injection, authorization, secrets and personal data in logs | FR-033, FR-041 |

## Decisions

- **D1: Shared standard appended by the Hub, not in `kb/`.** The user asked for the most explicit form with no knowledge-base dependency. `kb__read` creates no receipt and depends on the client choosing to read it; a copy in each playbook would appear four times in a `jira-ticket-bug` plan. The loader appends `playbooks/shared/playbook-standard.md` once to each final body. The loader reads only top-level files, so the subfolder is never parsed as a playbook.
- **D2: Optional `pr-review` stages after `review`.** A client passes `project` with every playbook, so branching on a bound input would force the impact stage. An access error blocks a workflow, so a Jira read before the diff review could block the review itself. Opt-in decisions after `review` keep `review_complete → ready` unchanged.
- **D3: No renamed stages, decisions or `when` lines.** Plans persist in `config/private/plans.json` for two hours; a renamed stage would strand them. `when` lines are part of the surface baseline.
- **D4: Jira code branch targets `service-errors.source_search`.** Including `source-search` would lower `max_limit` from 200 to 100 (the minimum wins), add `needs: [source]`, lock `query`, and add a whole body to every plan. The validator accepts the dotted name of a compiled subflow stage.
- **D5: Two small scope checks.** `logs__list_openobserve_services` defaults `from` to one hour and the Hub did not check its window, so a count could come from the wrong window. `source__find_entry` was not tied to the bound `query`, unlike `source__search`.

## Tool facts verified (2026-12-06)

| Tool | Fact | Source |
|---|---|---|
| `source__trace(project, entry, max_depth?)` | Callees only, as text; unlocks no path | child `server.py`, `workflow_scope.py` `_extract_paths` |
| `source__find_entry` | Returns `matches[].path`, which unlocks reads | child `server.py` |
| `source__read_symbol` | Returns a top-level `path`, which unlocks reads | child `server.py` |
| `source__search` | `mode` auto, symbol or text; text `total` counts all matching lines; the text scan stops at 20,000 files and sets `truncated` | child `server.py` |
| `logs__get_openobserve_service_logs` | `total` is the number of rows returned; no `offset` | child `openobserve.ts` |
| `logs__list_openobserve_services` | Server-side counts per service and level; `from` defaults to one hour | child `openobserve.ts` |
| `pr__get_pr_context_pack` | Title, description, one ticket key, build status counts, commit subjects, risk | `contracts/mcp-pr-companion.md` |
| `pr__search_pr_files` | `change_kind: "test_only"` selects test changes | `contracts/mcp-pr-companion.md` |
| `jira__read_ticket` | Parent, subtasks and issue links; history; no versions, environment, components or comments | child `sync_service.py` |
| any tool | No tool exposes git history, deployments or merge dates | contracts |

## Backlog for the child-MCP feature

- `mcp-read-source`: re-expose `source__callers`; add git history or blame for "what changed".
- `mcp-server-logs`: error counts by pattern in a window without an export; `offset`; deploy markers.
- `mcp-pr-companion`: merged pull requests by date range with merge dates and authors; several ticket keys.
- `mcp-jira-sync`: versions, environment, components, comments; duplicate search.
- Hub: optional servers for a playbook; `multi_ticket` for `jira-ticket-bug` (subflow flags must match); a real-model evaluation harness.
