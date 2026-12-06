"""Checks the files that define the agent team (spec 011, specs/011-batonworks-restructure/contracts/files.md).

- `skills/`: exactly one skill file for each of the ten agents, with unique responsibilities, one tool family for each
  reader, the right write scope, a Test agent that takes no code, and the sentence that tool output is data;
- `pipelines/`: every pipeline file has valid steps, agents, gates and budgets, and names a report standard that has a
  built-in default.

Exit code 1 and one line per problem when a rule is broken; the last line is `agents_check=PASS` or `agents_check=FAIL`.
`scripts/package_qc.py` runs it.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / "src" / "batonworks" / "flow" / "defaults"


def skill_problems(folder: Path) -> list[str]:
    from batonworks.agents.roster import roster_problems

    return roster_problems(folder)


def pipeline_problems(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    from batonworks.flow.pipelines import pipelines_problems

    return pipelines_problems(folder)


def standard_problems(folder: Path) -> list[str]:
    """A valid pipeline whose report standard has no built-in default fails when its Analyst runs, so QC says so now."""
    from batonworks.flow.pipelines import load_pipelines

    if not folder.is_dir() or pipeline_problems(folder):
        return []  # an invalid file is already reported
    return [f"pipelines/{pipeline.id}.json: report_standard '{pipeline.report_standard}' has no default in {DEFAULTS.relative_to(ROOT).as_posix()}"
            for pipeline in load_pipelines(folder).values() if not (DEFAULTS / f"{pipeline.report_standard}.md").is_file()]


def main(skills: Path = ROOT / "skills", pipelines: Path = ROOT / "pipelines") -> int:
    problems = [*skill_problems(skills), *pipeline_problems(pipelines), *standard_problems(pipelines)]
    for problem in problems:
        print(problem)
    print("agents_check=" + ("FAIL" if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
