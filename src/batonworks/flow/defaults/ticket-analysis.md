language: request

# Ticket analysis report

The Analyst writes every `##` section below, in this order, and keeps the headings as they are. This file is the report standard: edit the headings, their order or the `language:` line above (`request`, `en`, or `vi`) and the next report follows. `request` writes in the language of the user's request.

A section with nothing to report says so in one line. Every finding cites an evidence ID in square brackets, for example `[source-3f2a9c1d]`. A claim with no evidence is labeled **Hypothesis**.

## Summary

Two to four sentences: what the ticket asks, what the code does today, and the main gap.

## Ticket requirements

The requirements and acceptance criteria of the ticket, in the ticket's own terms, with the linked tickets that change them.

## What the code does today

The modules, functions and flows that the ticket touches, and how they behave now. Name files and symbols.

## Gaps, risks and hypotheses

Where the ticket and the code disagree, what could break (shared callers, data, performance), and what stays unproven.

## Other evidence

Findings of the Data, Runtime and PR agents when they took part: schema and stored procedures, log errors with their request IDs, related pull requests.

## Questions and next steps

What is missing or unclear in the ticket, and what to do next.
