# Feature Specification: Efficient playbooks

**Feature Branch**: `feat/022-playbook-efficiency` (spec folder `022-playbook-efficiency`)
**Created**: `2026-12-25`
**Status**: `In progress`
**Author**: Claude (agent), for the batonworks maintainer
**Input**: Maintainer request of 2026-12-25: review every playbook for strengths, weaknesses, speed, accuracy and token cost, then optimize them; merge playbooks that duplicate each other.

## 1. Problem

Measured on the audit log of 2026-12-06 to 2026-12-25 (39 playbook plans) and by running the Hub's own code:

- Every `hub__workflow` answer repeats every receipt with all its paths and evidence IDs. In `ticket-review` that is about 123k of about 130k overhead tokens.
- 102 of 161 batched code reads were condensed; the condenser keeps about 20% of a 200-line read. 43 of 56 such client calls were followed by a full-result fetch. A long ticket is grouped and reordered.
- The source calls written in `rcid-bug`, `service-errors` and `source-search` omit `env`, so the Hub refuses them. The plan says `limit` up to 200 where the Hub enforces 50 on log searches.
- A plan sends every child contract, every included playbook and the Hub's own JSON graph at once, although 11 of 14 `jira-ticket-bug` plans used only the ticket stage.
- `rcid-bug` and `service-errors` share all but one tool, and every stage of the first has a counterpart in the second.

Overhead tokens are an estimate: characters / 3.5, with 10 matches a search. Evidence results are not counted.

## Clarifications

### Session 2026-12-25

- Q: Scope? → A: The playbooks and the Hub. The speed of `mcp-read-source` is separate work.
- Q: Merge `rcid-bug` and `service-errors`? → A: Yes, into `log-errors`. The old IDs stop working.

## 2. Requirements

- **FR-001** Only the `status` action lists receipts, without paths, evidence IDs, attachments, timings or empty fields. The other workflow answers and the plan carry the active stage, its tools and options, missing inputs, limitations and `calls_left`.
- **FR-002** `refs` is optional. Omitted, a report cites the stage's successful calls, and a finish the plan's; when no call succeeded, or for `access_blocked` and `cache_missing`, failed calls count too. Every check on receipts stays.
- **FR-003** A result of a tool whose manifest says `kind: read` with `file` or `ticket` evidence is returned whole, up to `results.wholeReadChars` for one answer (shared by the reads of a batch). A longer one is cut at its end, in order, with a `result_id`. It does not shrink the other results of its batch.
- **FR-004** The Hub's JSON graph is not sent to clients.
- **FR-005** With a workflow, the plan sends its own playbook, the standard and the contracts the first stage needs. The contract of another child, and an included playbook, are sent once, when a stage first needs them. A continuation or a Hub restart repeats nothing. A plan without a workflow gets everything at once.
- **FR-006** At `ready` the Hub sends the report standard that the playbook's `report` key names.
- **FR-007** The plan states the limit the Hub enforces on log searches.
- **FR-008** Plan assistance does not wait for the local model when the rules already found the playbook.
- **FR-009** `log-errors` replaces `rcid-bug` and `service-errors`.
- **FR-010** Every call signature a playbook shows passes the Hub's own checks, and every tool a playbook lists is usable in one of its stages.
- **FR-011** `change-review` takes changed code from the diff and the workspace, because the source tools may read a remote branch.

## 3. Success criteria

- **SC-001** Tests bound the size of each playbook's plan answer and of a report after 100 calls.
- **SC-002** Overhead per run falls by at least half for every playbook, measured the same way as in section 1.

## 4. Result

One modelled run per playbook, with the same script and the same calls on the commit before the change and after it (2026-12-25). Tokens are characters / 3.5 of the plan, every workflow answer and the report standard; evidence results are not counted. The script replaces the one behind the first estimate, so its "before" differs from the figures in section 1.

| Playbook | Calls | Before | After |
|---|---|---|---|
| log-errors, from an rcid (was `rcid-bug`) | 10 | 12.0k | 6.0k |
| log-errors, from a service (was `service-errors`) | 10 | 12.4k | 6.0k |
| jira-ticket-bug | 11 | 18.8k | 8.5k |
| source-search | 6 | 7.7k | 3.6k |
| pr-review | 20 | 24.5k | 8.0k |
| ticket-review | 64 | 86.3k | 10.9k |
| change-review | 20 | 27.3k | 5.2k |
