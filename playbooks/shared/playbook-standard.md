The Hub appends this standard to every playbook. It applies to every step and every answer above. The rules are in `rules/common.md` and `contracts/<server-id>/rules.md`; the shapes of the answers and the severity scale are in `kb/standards/`, the one report standard for playbooks and flows. When the workflow reaches `ready`, the Hub sends the standard of this playbook's report: do not read it with `kb__read`.

## Evidence

- Cite each claim with the receipt it rests on and the record itself: a ticket key, a log timestamp (UTC) with its service, `alias:path:line` for source, `file:line` for a pull request.
- Keep what the evidence shows apart from what you infer (COMMON-R14, COMMON-R15).

## Outcomes

- `supported`: the stage is `ready` and the answer rests on successful evidence.
- `insufficient`: the evidence does not settle the question; say what is missing and the next check.
- `blocked`: access or configuration stopped the work; name the tool and the error, and stop (COMMON-R12).

## Confidence

- **High**: direct evidence links the symptom to its cause (log or data, and code), and nothing contradicts it.
- **Medium**: consistent evidence with one link not verified.
- **Low**: a hypothesis that fits the evidence but is not shown by it.

## Severity (review findings)

Two levels, **Blocking** and **Advice**, defined in `kb/standards/pr-review.md`.

## Answer shapes

Answer in the user's language and keep technical identifiers as they are. A section with nothing to report says so in one line.

- **Investigation**: the sections of `kb/standards/investigation.md`. Put the timeline (UTC) in What happened, and the change context in Other evidence, saying "not verified" when no tool shows a change.
- **Review**: the sections of `kb/standards/pr-review.md`.
- **Requirements**: the sections the playbook lists, each with its evidence, open confirmations and limitations; for `ticket-review`, the sections, verdict rules and bounds of `kb/standards/ticket-review.md`.

## Never

- Claim that nothing changed, that a count is complete, or that code is unused, without evidence (COMMON-R14, COMMON-R15).
