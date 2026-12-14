---
id: source-search
when: The user asks to search or count code in a registered source repository, such as functions, text, or patterns.
servers: [mcp-read-source]
tools: [source__search, source__find_entry, source__read, source__outline, source__read_symbol, source__trace]
max_limit: 100
needs: [source]
---
## Goal

Find locations, explain a bounded piece of code, or count observed matches in one registered project.

## Steps and tool inputs

1. **Scope.** Ask for the project and the query, or a relative path the user gives for a direct read. Bind an optional `glob`. An unknown project or an access error blocks; never fall back to disk tools.
2. **Pick the method.**
   - An identifier (function, class, method): `source__search(project, query, glob, limit, mode: "symbol")`, or `mode: "auto"`, which falls back to text.
   - Text, a message or a pattern: `mode: "text"`, a case-insensitive substring match, not a regular expression.
   - An HTTP, gRPC or MediatR entry point: `source__find_entry(project, query, kind, limit)` with the bound query.
   In a large repository, narrow with `glob` (a folder or file type) first. Empty results are not a failure.
3. **Locations or counts.** Report `answered` when the evidence is enough. A text-mode `total` counts every matching line seen, beyond `limit`; call it an observed count. When `truncated` is true or a glob limited the scan, the count is partial; never claim a repository-wide total.
4. **Explanation.** Report `source_found`, then read in the read stage:
   - `source__read(project, path, start_line, max_lines)`, within the tool's `max_lines`, for a path that a search, an entry lookup or a symbol read returned, or that the user gave;
   - `source__read_symbol(project, symbol)` for one symbol's code;
   - `source__outline(project, path)` for a file's structure;
   - `source__trace(project, entry, max_depth)` for what a symbol calls (callees, as text). It shows no callers and unlocks no path: read a callee with `source__read_symbol`.
   Report `source_read`. Ask before broadening the query, glob or project.

## Answer and stop conditions

Use the **Requirements** answer of the playbook standard, with these sections: Result (file:line references and a short explanation or the observed count); Method (mode, entry lookup or symbol read, glob); Completeness and limits. Do not paste whole files. Finish supported only with enough evidence; otherwise insufficient or blocked.

## Never

- Claim an exact repository-wide count from a bounded or truncated search.
- Read a path that no search, entry lookup or symbol read returned and the user did not give.
- Treat `source__trace` output as a list of callers.

## Workflow definition

```workflow
{
  "entry": "source_search",
  "entry_choices": {
    "path": "source_read"
  },
  "inputs": [
    "project"
  ],
  "nodes": {
    "source_search": {
      "tools": [
        "source__search",
        "source__find_entry"
      ],
      "requires": [
        "query"
      ],
      "reports": {
        "source_found": "source_read",
        "answered": "ready"
      }
    },
    "source_read": {
      "tools": [
        "source__read",
        "source__outline",
        "source__read_symbol",
        "source__trace"
      ],
      "requires": [],
      "reports": {
        "source_read": "ready"
      }
    }
  }
}
```
