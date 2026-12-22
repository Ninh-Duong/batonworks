language: request

# Ticket review report

The client writes every `##` section below, in this order, and keeps the headings as they are. This file is the report standard of the `ticket-review` playbook: edit the headings, their order, the bounds or the `language:` line above (`request`, `en`, or `vi`) and the next review follows. `request` writes in the language of the user's request.

A section with nothing to report says so in one line. Cite every claim: the ticket key with the section, comment (author and date) or field it comes from, and `alias:path:line@env` for code. A claim with no evidence is labeled **Hypothesis**. A finding is **Blocking** or **Advice**, as in `kb/standards/pr-review.md`. Each table lists at most 10 rows, blocking rows first, and ends with `+N more` when rows were left out.

**Short form.** When the user asks for a short review, write only Verdict, Blocking questions and Limitations, and the requirement trace without its test column.

## Verdict

**Ready**, **Needs confirmation** or **Insufficient**, then one line on why. Then the ticket key and its `updated` time; each environment read, as `env: branch@commit`; the confirmed aliases and related keys; and whether gate 2 was answered or skipped.

- **Ready**: no open Blocking gap; every requirement has a testable acceptance criterion; the scope and what must not change are stated; every candidate change has impact evidence or a stated limitation; every dependency is done or accepted by the user.
- **Needs confirmation**: at least one Blocking gap is open.
- **Insufficient**: evidence the review needs is missing (an unreadable ticket or alias, declined sources).

When the ticket's comments or the changes of its description were not available, or a branch read reported its remote as `unreachable` or `branch missing on remote` (the code may be stale), the verdict is at most **Needs confirmation**, and Limitations says so.

## Requirement trace

| R# | Requirement (the ticket's words) | Source | Code today (`alias:path:line@env`) | Gap | Test idea |
|---|---|---|---|---|---|

A requirement whose description was changed by a later comment or history entry cites the latest one and names the change.

## Blocking questions

| G# | Owner (Product, BE, DB, FE, QC) | Question | Why it matters | Evidence | Blocking or Advice | Answer (gate 2) |
|---|---|---|---|---|---|---|

## Scope and what must not change

What is in scope, by role, market, channel, screen, API, import and job. What must stay as it is, each with the code that does it today.

## Candidate changes and impact

| C# | Kind | Target | Callers and consumers found (method and bounds) | Risk (Breaking, Needs check, Safe) | Evidence |
|---|---|---|---|---|---|

Kinds: stored procedure or function, status or enum, API or DTO, configuration, market or data, other. End with one line naming the consumers outside the registered aliases that were not covered.

## Cross-ticket risks

Acceptance criteria that conflict with a related or sibling ticket; dependencies that are not done or ship in another fix version; the branch differences in both directions: code only on the target branch (another ticket's unreleased work, which this change must not break) and code only on the baseline branch (a hotfix the target lacks, which this change would erase: **Blocking** until the user decides); and known pitfalls from `kb/private/<alias>/pitfalls.md`.

## Test and regression matrix

| R# or C# | Given / When / Then | Expected result | Test data | Regression scope |
|---|---|---|---|---|

Cover existing, null and boundary data, permissions, errors and concurrency where the signals call for them, and each caller or ticket rated Breaking or Needs check. Never use production personal data.

## Limitations

What was not read or not available (comments, fields, a branch, an alias, a related ticket, the project knowledge in `kb/private/<alias>/`), that searches are bounded, which consumers were outside the registered aliases, and that the database was compared only with its repository, not with the live database. State that nothing was implemented, posted or written to Jira.
