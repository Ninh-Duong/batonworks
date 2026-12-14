language: request

# Investigation report

The Analyst writes every `##` section below, in this order, and keeps the headings as they are. This file is the report standard of the `investigate` pipeline: edit the headings, their order or the `language:` line above (`request`, `en`, or `vi`) and the next report follows. `request` writes in the language of the user's request.

A section with nothing to report says so in one line. Every finding cites an evidence ID in square brackets, for example `[runtime-3f2a9c1d]`. A claim with no evidence is labeled **Hypothesis**.

## Summary

Two to four sentences: what failed, the most likely cause, and how sure you are.

## What happened

The errors, failing requests and their times, with request IDs and the services involved. Put the times in UTC and in order, as a short timeline, when the evidence gives them. Quote the shortest log lines that prove it.

## Likely cause

Where in the code or the data the failure comes from, and why the evidence points there. Name files and symbols. Separate what the evidence shows from what you suspect.

## Other evidence

Findings of the Ticket, PR and Data agents when they took part: the ticket's history, a related pull request, schema or rows that matter. Add the change context when a source shows it: a deploy, a configuration or flag change, or a code change near the incident.

## Gaps and hypotheses

What the evidence does not show, what stayed unproven, and which reads were limited by a budget or a missing log time window.

## Questions and next steps

What to check next, who to ask, and which fix to try.
