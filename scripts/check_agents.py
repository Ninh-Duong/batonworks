"""Checks the files that define the agent team (spec 011, contracts/files.md).

- `skills/`: exactly one skill file for each of the ten agents, with unique responsibilities, one tool family for each
  reader, the right write scope, a Test agent that takes no code, and the sentence that tool output is data;
- `pipelines/`: every pipeline file has valid steps, agents, gates and budgets.

Exit code 1 and one line per problem when a rule is broken; the last line is `agents_check=PASS` or `agents_check=FAIL`.
`scripts/package_qc.py` runs it.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def skill_problems(folder: Path) -> list[str]:
    from batonworks.agents.roster import roster_problems

    return roster_problems(folder)


def pipeline_problems(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    from batonworks.flow.pipelines import pipelines_problems

    return pipelines_problems(folder)


def main(skills: Path = ROOT / "skills", pipelines: Path = ROOT / "pipelines") -> int:
    problems = [*skill_problems(skills), *pipeline_problems(pipelines)]
    for problem in problems:
        print(problem)
    print("agents_check=" + ("FAIL" if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
