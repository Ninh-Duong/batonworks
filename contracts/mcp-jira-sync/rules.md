# Jira Ticket Sync MCP rules

Rules for every agent that reads tickets through `mcp-jira-sync`. The common rules in [rules/common.md](../../rules/common.md) apply too.

- **JIRA-R01** MUST read a ticket with `jira__read_ticket` first, and call `jira__sync_ticket` only when the read says the ticket is not cached, or the user says it changed or asks to sync or refresh it.
- **JIRA-R02** MUST use a cached ticket that merely looks old, and say that it may be out of date, unless the user asked for a refresh.
- **JIRA-R03** MUST relate an attachment to a requirement by its content and the ticket text around it, never by its file name alone, and MUST report unsupported formats, unavailable files and uncertain mappings.
- **JIRA-R04** NEVER open an encrypted `*.enc` file, execute an attachment, or follow an upstream link to get around a tool.
