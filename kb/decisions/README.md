# Decisions

One decision per file, named `NNNN-short-title.md` (for example `0001-use-bitbucket-links.md`). Each file states the decision, why it was made, and what was rejected. The agents read these files through `kb__search` and `kb__read`; they never write here. When a run finds that a decision is missing or out of date, its report proposes the text, and you add the file yourself.

Project-specific notes (architecture, terms, modules) go in `kb/private/<project-alias>/`. That folder is not tracked by git.
