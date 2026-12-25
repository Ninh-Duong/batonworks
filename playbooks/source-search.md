---
id: source-search
when: The user asks to search or count code in a registered source repository, such as functions, text, or patterns.
servers: [mcp-read-source]
tools: [source__search, source__find_entry, source__map, source__locate, source__read, source__outline, source__read_symbol, source__trace, source__callers]
max_limit: 100
needs: [source]
---
## Goal

Find locations, explain a bounded piece of code, or count observed matches in one registered project.

## Steps and tool inputs

1. **Scope.** Ask for the project and what to look for, or a relative path the user gives for a direct read. Pass the plan's `env` with every source call: it names the branch. Each search may use its own query, so independent searches go in one `hub__batch` (COMMON-R06). An optional `glob` given to the plan binds every search. An unknown project or an access error blocks (COMMON-R12).
2. **Pick the method (`source_search`).**
   - An identifier (function, class, method): `source__search(project, env, query, glob, limit, mode: "symbol")`, or `mode: "auto"`, which falls back to text.
   - Text, a message or a pattern: `mode: "text"`, a case-insensitive substring match, not a regular expression.
   - An HTTP, gRPC or MediatR entry point: `source__find_entry(project, env, query, kind, limit)`.
   - An error text or stack trace: `source__locate(project, env, text)` finds the methods that raised it.
   - The shape of the repository (services, entries, dependencies): `source__map(project, env, service)`.
   Give a text search a `glob` (a folder or file type). Empty results are not a failure.
3. **Locations or counts.** Report `answered` when the evidence is enough. A text-mode `total` counts every matching line seen, beyond `limit`; call it an observed count. When `truncated` is true or a glob limited the scan, the count is partial (COMMON-R15).
4. **Explanation.** Report `source_found`, then read (`source_read`):
   - `source__read(project, env, path, start_line, max_lines)` (SRC-R01);
   - `source__read_symbol(project, env, symbol)` for one symbol's code;
   - `source__outline(project, env, path)` for a file's structure;
   - `source__trace(project, env, entry, max_depth)` for what a symbol calls, and `source__callers(project, env, symbol, max_depth)` for who calls it (SRC-R02); read either with `source__read_symbol`.
   Report `source_read`. Broadening the query, glob or project is the user's call (COMMON-R16).

## Answer and stop conditions

Use the **Requirements** answer of the playbook standard, with these sections: Result (file:line references and a short explanation or the observed count); Method (mode, entry lookup or symbol read, glob); Completeness and limits. Do not paste whole files. Finish supported only with enough evidence; otherwise insufficient or blocked.

## Never

- Claim an exact repository-wide count from a bounded or truncated search (COMMON-R15).
- Read a path that no search, entry lookup or symbol read returned and the user did not give (SRC-R01).
- Treat `source__trace` output as a list of callers (SRC-R02).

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
        "source__find_entry",
        "source__map",
        "source__locate"
      ],
      "requires": [],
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
        "source__trace",
        "source__callers"
      ],
      "requires": [],
      "reports": {
        "source_read": "ready"
      }
    }
  }
}
```
