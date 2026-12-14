# Read Source MCP rules

Rules for every agent that reads code through `mcp-read-source`. The common rules in [rules/common.md](../../rules/common.md) apply too.

- **SRC-R01** MUST read a file only at a path that `source__search`, `source__find_entry` or `source__read_symbol` returned, or that the user gave; `source__trace` unlocks no path.
- **SRC-R02** MUST treat `source__trace` as a list of callees only, and find callers with bounded `source__search`, saying that they are a bounded search.
- **SRC-R03** NEVER call `source__register_project` unless the user asked to register a project: it is the only write tool, a plan may use it only with `writes` and the user's confirmation, and the Hub's own `config/private/projects.json` must list the alias too.
