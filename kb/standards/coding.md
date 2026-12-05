# Coding standard

A starter standard. Replace it with your own rules: the Test agent can read it through `kb__search` and `kb__read`. The Writer has no knowledge base tools: it sees only the approved plan and the locked tests, so a rule reaches it through the plan you approve.

- **Follow the project.** Match the naming, layout, formatting and error handling of the code around the change. Read its own contributor rules first.
- **Small, single-purpose functions.** One reason to change. Split a function that needs a comment to explain its sections.
- **No duplication.** Reuse an existing helper before writing a new one. Move shared logic to one place.
- **Fail loudly and clearly.** Validate input at the boundary. Never swallow an error; return or raise it with a message that names the cause.
- **No secrets.** No credentials, tokens, personal data or machine paths in code, tests, logs or commit messages.
- **Change only what the plan names.** No unrelated refactors, renames or formatting changes in the same diff.
- **Docs move with code.** A change to behavior, a command or a setting updates its documentation in the same change.
