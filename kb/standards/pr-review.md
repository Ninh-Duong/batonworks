language: request

# Pull request review report

The Analyst writes every `##` section below, in this order, and keeps the headings as they are. This file is the report standard of the `review-pr` pipeline: edit the headings, their order or the `language:` line above (`request`, `en`, or `vi`) and the next report follows. `request` writes in the language of the user's request.

A section with nothing to report says so in one line. Every finding names the file and the line (or the hunk) and cites an evidence ID in square brackets, for example `src/orders.py:42 [pr-3f2a9c1d]`. A claim with no evidence is labeled **Hypothesis**. The review posts nothing to Bitbucket or Jira.

## Summary

Two to four sentences: what the pull request changes and whether the diff looks ready.

## Findings

Blocking findings first, then advice. Mark each finding **Blocking** (a defect that must be fixed before the change is merged: wrong behavior, data loss, a security hole or a broken contract) or **Advice** (a suggestion that never blocks: a missing test for changed behavior, maintainability, clarity or style). For each: the file and line, the impact, and a suggested fix. No findings is not proof that the change is safe: say what was and was not read.

## Does it match the ticket

How the diff compares with the Jira ticket's requirements when a ticket took part, and what the ticket asks for that the diff does not do.

## Review coverage and limits

Which files and diff pages were read, which were skipped or truncated, and what a budget or a missing tool kept out of the review. Add the build status and the tests that the change adds, changes or lacks, when they are known.

## Questions and next steps

What to ask the author, and what to check before merging.
