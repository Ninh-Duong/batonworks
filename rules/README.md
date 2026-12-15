# Rules

Every rule an agent must follow lives in one place and has one ID. Clients, flow agents, playbooks and pipelines point to a rule by its ID; they never copy it.

## Levels

From the strongest to the weakest. A lower level may only tighten a higher one, never loosen it.

1. **Hub enforcement:** `policy.py`, `settings.py` and the workflow JSON. The Hub refuses what breaks them, whatever any file says.
2. **Common rules:** [common.md](common.md), IDs `COMMON-Rnn`. They apply to every client and every agent.
3. **Per-MCP rules and skills:** `contracts/<server-id>/rules.md` (IDs `LOGS`, `JIRA`, `PR`, `SRC`, `SQL` and `-Rnn`), `skills.md` (how to use the tools well) and `setup.md` (for people; never sent to an agent).
4. **Playbooks and pipelines:** the steps of one intent; where a step needs a rule, it cites the rule's ID instead of repeating it.
5. **Agent skills:** `skills/<agent>.md` holds the agent's role and output. The code adds the common rules and its child's rules and skills in front of it.

The reports follow one standard in `kb/standards/`, whoever writes them.

## Rule format

One line per rule: `- **<ID>** MUST ...` or `- **<ID>** NEVER ...`. An ID is the prefix, `-R` and two digits, is unique, and is never reused for another rule. To change a rule, edit its line. To drop it, delete the line and every mention of its ID.

`skills.md` explains and recommends; it adds no MUST or NEVER. `setup.md` is for the person who installs or repairs a child.

## A number has one owner

A limit, a default or a timeout is written where it is owned: the frontmatter of a playbook (`max_limit`), a setting in `core/settings.py`, or the child (its `skills.md`). Prose elsewhere says "the limit of the tool" and relies on the `truncated` and `total` the tool returns.

## Adding a child

Create `contracts/<server-id>/` with `rules.md`, `skills.md` and `setup.md` (the child's own `baton_describe` gives the Hub its manifest), choose an ID prefix in `scripts/check_rules.py`, and list the child's tools in `skills.md`. `uv run python scripts/check_rules.py` says what is missing.

## The check

`uv run python scripts/check_rules.py` (run by `package_qc.py`) lists what it checks in its own header; `--write` refreshes the common block of `docs/client-rules.md`.
