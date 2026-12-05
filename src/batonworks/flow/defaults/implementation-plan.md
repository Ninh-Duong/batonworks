language: request

# Implementation plan

The Analyst writes every `##` section below, in this order, and keeps the headings as they are. This file is the report standard of the `ticket-to-pr` pipeline: the report is the plan you approve before any code is written. Edit the headings, their order or the `language:` line above (`request`, `en`, or `vi`) and the next plan follows. `request` writes in the language of the user's request.

A section with nothing to report says so in one line. Every statement about the ticket or the code cites an evidence ID in square brackets, for example `[source-3f2a9c1d]`. A claim with no evidence is labeled **Hypothesis**.

## Summary

Two to four sentences: what the ticket asks and the approach in one line.

## Acceptance criteria

The ticket's acceptance criteria as a numbered list, in the ticket's own terms. The Test agent works from the criteria the Ticket reader found and the public signatures only, and the tests are locked before the Writer starts.

## What changes

The files, functions and flows to change or add, one bullet each, with the reason. Name files and symbols. Keep the change as small as the criteria allow.

## Tests to write first

The cases the tests must cover: the behavior, the inputs and the expected result, one bullet each.

## Risks and open questions

What could break (shared callers, data, performance), and what stays unclear in the ticket. A question here is a reason to reject the plan and ask.
