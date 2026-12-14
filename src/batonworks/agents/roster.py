"""The ten agents: what each one is, read from `skills/` (spec 011 FR-010, FR-020).

`roster_problems` holds the QC rules of specs/011-batonworks-restructure/contracts/files.md. `scripts/check_agents.py` prints its answer, and
`load_roster` refuses a folder that has any problem, so an agent never starts from a broken skill file.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..core.config import SKILLS_ROOT
from ..llm.config import AGENT_NAMES
from .rules import reader_rules
from .skill_file import TOOL_OUTPUT_SENTENCE, SkillFile, SkillFileError, parse_skill

READERS = ("ticket", "source", "data", "runtime", "pr")
CHILD_FAMILIES = ("jira", "source", "sql", "logs", "pr")  # the tool prefixes of the readers' children, one per reader (skills/)
WRITES = {"analyst": "report", "test": "tests", "writer": "code"}  # every other agent writes nothing
TEST_FORBIDDEN_INPUTS = ("evidence", "diff", "code")


class RosterError(ValueError):
    """The skills folder breaks a rule; the message lists every problem."""


@dataclass(frozen=True)
class AgentSpec:
    name: str
    responsibility: str
    tool_families: tuple[str, ...]
    writes: str
    inputs: tuple[str, ...]
    output: str
    prompt: str

    @property
    def family(self) -> str:
        """The child tool prefix a reader may use (for example `source`)."""
        return self.tool_families[0] if self.tool_families else ""


def load_roster(folder: Path = SKILLS_ROOT) -> dict[str, AgentSpec]:
    problems = roster_problems(folder)
    if problems:
        raise RosterError("; ".join(problems))
    skills = _parse_all(folder)[0]
    return {
        name: AgentSpec(name, skill.responsibility, skill.tool_families, skill.writes, skill.inputs, skill.output, _prompt(skill))
        for name, skill in skills.items()
    }


def _prompt(skill: SkillFile) -> str:
    """A reader's prompt is the rules of its child in front of its role; any other agent's is its role."""
    rules = reader_rules(skill.tool_families)
    return f"{rules}\n\n{skill.body}" if rules else skill.body


def roster_problems(folder: Path = SKILLS_ROOT) -> list[str]:
    """Every rule the skills folder breaks, as plain sentences; empty when it is sound."""
    skills, problems = _parse_all(folder)
    problems += _own_rules(skills)
    problems += _shared_rules(skills)
    return problems


def _parse_all(folder: Path) -> tuple[dict[str, SkillFile], list[str]]:
    skills: dict[str, SkillFile] = {}
    problems: list[str] = []
    for name in AGENT_NAMES:
        path = folder / f"{name}.md"
        if not path.is_file():
            problems.append(f"skills/{name}.md is missing (there must be one file per agent)")
            continue
        try:
            skills[name] = parse_skill(path.read_text(encoding="utf-8"), f"skills/{name}.md")
        except SkillFileError as error:
            problems.append(str(error))
    problems += [f"skills/{path.name} is not one of the ten agents" for path in sorted(folder.glob("*.md"))
                 if path.stem not in AGENT_NAMES]
    return skills, problems


def _own_rules(skills: dict[str, SkillFile]) -> list[str]:
    problems: list[str] = []
    for name, skill in skills.items():
        where = f"skills/{name}.md"
        if skill.agent != name:
            problems.append(f"{where}: agent is '{skill.agent}', not '{name}'")
        expected = WRITES.get(name, "none")
        if skill.writes != expected:
            problems.append(f"{where}: {name} must have writes: {expected}")
        if name in READERS and len(skill.tool_families) != 1:
            problems.append(f"{where}: {name} must declare exactly one tool family")
        if name == "test":
            problems += [f"{where}: test must not take '{kind}' as input" for kind in TEST_FORBIDDEN_INPUTS if kind in skill.inputs]
        if TOOL_OUTPUT_SENTENCE not in skill.body:
            problems.append(f"{where}: the body must say: {TOOL_OUTPUT_SENTENCE}")
    return problems


def _shared_rules(skills: dict[str, SkillFile]) -> list[str]:
    responsibilities = {name: skill.responsibility for name, skill in skills.items()}
    families = {name: skill.tool_families[0] for name, skill in skills.items()
                if name in READERS and len(skill.tool_families) == 1}
    return ([f"responsibility '{value}' is used by {_names(group)}" for value, group in _shared(responsibilities)]
            + [f"tool family '{value}' is used by {_names(group)}" for value, group in _shared(families)])


def _shared(values: dict[str, str]) -> list[tuple[str, list[str]]]:
    """The values that more than one agent declares, with the agents (sorted)."""
    by_value: dict[str, list[str]] = {}
    for name, value in values.items():
        by_value.setdefault(value, []).append(name)
    return [(value, sorted(names)) for value, names in by_value.items() if len(names) > 1]


def _names(names: list[str]) -> str:
    return f"{', '.join(names[:-1])} and {names[-1]}" if len(names) > 2 else " and ".join(names)
