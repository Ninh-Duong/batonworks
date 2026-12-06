# Contract: the playbook standard

## Playbook file

1. Frontmatter as described in `playbooks/README.md` (unchanged keys).
2. Body sections, in this order:
   - `## Goal`
   - `## Steps and tool inputs`
   - optional extra `##` sections (for example a scope or report section)
   - `## Answer and stop conditions`: names the answer shape of the standard it uses, then its own required elements
   - `## Never`
   - `## Workflow definition`: exactly one `workflow` fence
3. No numeric limit that a child owns; refer to `truncated` and `total`.

## Shared standard file

- Path: `playbooks/shared/playbook-standard.md`.
- The loader appends `\n\n# Playbook standard\n\n<file text>` once to every playbook's final body, after `includes` are merged.
- The file holds: evidence citation, outcomes, confidence scale, severity scale, the Investigation, Review and Requirements answer shapes, and the shared Never rules.
- It holds no `workflow` fence, no absolute path, and English only.

## Workflow targets

A report target is a stage of the playbook, `ready`, `blocked`, `@<subflow>` (the subflow's entry), or `<subflow>.<stage>` (a stage of a declared subflow).
