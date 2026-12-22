# Read Source MCP setup

For the person who installs, configures or repairs this child; the Hub never sends this file to an agent. The rules are in [rules.md](rules.md) and the tools in [skills.md](skills.md).

- **Repository:** sibling `../mcp-read-source` (Python 3.11+; it runs on the Hub's 3.12), maintained as a separate repository from `batonworks`.
- **Purpose:** read-only text search and bounded file reads from repositories the user explicitly registers. It does not execute repository code or write project files.
- **Transport:** Hub starts this child over stdio using the Hub's locked Python environment and the sibling source package. Its implementation, project-root config, and tests live in `../mcp-read-source`.
- **Configuration:** copy the child's `config/projects.example.json` to its ignored `config/private/projects.json`; add alias-to-local-root entries there. Separately add the same alias to `config/private/projects.json` in the Hub with `default_env` and `allowed_envs`. The Hub does not need or read local repository roots. Use `uv run python scripts/private_config.py project-status` in the Hub to check aliases and environments without printing roots. The child's `env` picks a git branch, not a data environment: write the config as `"version": 2` and give each project `environments` (`{"dev": "<branch>", "stg": "<branch>", "prod": "<branch>"}`), one key for every entry of the Hub's `allowed_envs`, plus `default_env`; `url` is optional (without it the `origin` remote is used), and `fetch.mode: auto` reads the latest commit of the branch. Every source call still names an `env`. The child's manifest declares it as the `branch` entity, so the Hub lets it name any environment that the project's Hub entry allows (`allowed_envs`), not only the plan's: a review may read the target branch and the prod branch in one plan. In a plan with an environment the Hub refuses the raw `branch` argument: a branch is read through the environment that declares it. An `env` the project does not declare fails with `Unknown environment`; `source__check_connection` lists the declared `environments`, and `scripts/smoke.py` warns when a Hub project has no branch for one of its allowed environments.
- A missing root is omitted from `source__check_connection`. An unknown alias returns a safe error. The health tool returns alias names only, never paths.

## Hub result cache

Shared rules: [Hub result cache](../README.md#hub-result-cache). Defaults here: 120 s for `source__check_connection`; none for `source__index`, `source__find_entry`, `source__trace`, `source__outline`, `source__read_symbol`, `source__search`, and `source__read`, because the user may be editing the files. Never repeat an identical search or read within a task, and call `source__check_connection` only to explain a failed call.

## Setup and diagnostics

See [the shared-service runbook](../../docs/operations/shared-agent-hub.md#2-configure-projects-and-agents). The source repository has its own `README.md`, `AGENTS.md`, lockfile, and tests. Run `uv run --locked python -m unittest discover tests` there. From the Hub, `uv run python scripts/smoke.py` checks that the child tool is reachable without requiring a registered project root (it shows `WARN` until the user registers one).


The Hub's Source agent (`skills/source.md`) can call only the read-only `source__*` tools and the knowledge base tools. Adding or changing another child is covered by [adding a child MCP](../../docs/adding-a-child-mcp.md).
