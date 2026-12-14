# Read Source MCP rules

Rules for every agent that reads code through `mcp-read-source`. The common rules in [rules/common.md](../../rules/common.md) apply too.

- **SRC-R01** MUST read a file only at a path that `source__search`, `source__find_entry`, `source__locate`, `source__read_symbol` or `source__callers` returned, or that the user gave; `source__trace` unlocks no path.
- **SRC-R02** MUST treat `source__trace` as a list of callees only, and find callers with `source__callers`, or with a bounded `source__search` when the plan does not offer it, saying that a search is bounded.
- **SRC-R03** NEVER register a project or search an alias the Hub refuses: adding an alias to the child's and the Hub's project config is the user's work (COMMON-R12).
