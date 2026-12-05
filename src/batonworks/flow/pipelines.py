"""Pipeline files: `pipelines/<id>.json` declares the steps, agents, gates, budgets and final choices of a run (spec 011).

`parse_pipeline` checks one file's data and lists every problem at once; `pipelines_problems` does that for a folder
(`scripts/check_agents.py` prints it). `waves()` gives the order the engine runs the steps in.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..agents.roster import READERS, TEST_FORBIDDEN_INPUTS
from ..core.config import PIPELINES_ROOT
from ..core.settings import FlowSettings
from ..llm.config import AGENT_NAMES

PIPELINE_IDS = ("analyze-ticket", "ticket-to-pr", "investigate", "review-pr")
RUNNERS = ("worktree", "checks", "remote")
INPUT_KINDS = ("request", "kb", "task", "evidence", "criteria", "signatures", "plan", "tests", "diff", "test-results")
WRITE_ONLY_AGENTS = ("test", "writer")
_CHOICE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_TOP_KEYS = ("id", "writes", "steps", "optional_agents", "gates", "budget", "final_choices")
_OPTIONAL_KEYS = ("description", "requires", "report_standard", "follow_ups")
DEFAULT_REPORT_STANDARD = "ticket-analysis"
# What the user may have to supply, by the name the workflow uses; a pipeline lists what it cannot start without.
INPUT_FIELDS = ("project", "env", "issue_key", "pr_url", "rcid", "service", "window_start", "window_end")
_BUDGET_KEYS = ("max_seconds", "max_calls", "max_rounds_per_agent", "review_rounds")


class PipelineError(ValueError):
    """A pipeline file that breaks a rule; the message names the file and lists every problem."""


@dataclass(frozen=True)
class Step:
    id: str
    agent: str | None
    runner: str | None
    parallel_group: str | None
    needs: tuple[str, ...]
    input: tuple[str, ...]


@dataclass(frozen=True)
class OptionalAgent:
    agent: str
    when: str
    requires: tuple[str, ...] = ()  # inputs the pipeline needs once this agent joins


@dataclass(frozen=True)
class BudgetLimits:
    max_seconds: float
    max_calls: int
    max_rounds_per_agent: int
    review_rounds: int


@dataclass(frozen=True)
class Pipeline:
    id: str
    writes: bool
    steps: tuple[Step, ...]
    optional_agents: tuple[OptionalAgent, ...]
    gates: tuple[str, ...]
    budget: BudgetLimits
    final_choices: tuple[str, ...]
    description: str = ""  # what the Planner reads to choose the pipeline
    requires: tuple[str, ...] = ()  # inputs without which the pipeline cannot start
    report_standard: str = DEFAULT_REPORT_STANDARD  # the file of kb/standards/ (and of flow/defaults/) the report follows
    follow_ups: int = 0  # how many extra rounds the Planner may send to a reader after the first

    def with_optional(self, agents: Iterable[str]) -> Pipeline:
        """This pipeline with the chosen optional readers added next to its first reader, and the steps that wait for
        that reader's group waiting for them too."""
        listed = {o.agent for o in self.optional_agents}
        chosen = [agent for agent in dict.fromkeys(agents) if agent in listed]
        anchor = next((s for s in self.steps if s.agent in READERS), None)
        if not chosen or anchor is None:
            return self
        group = {s.id for s in self.steps if s.parallel_group == anchor.parallel_group} if anchor.parallel_group else {anchor.id}
        added = tuple(replace(anchor, id=agent, agent=agent) for agent in chosen if agent not in {s.id for s in self.steps})
        ids = tuple(step.id for step in added)
        steps = tuple(replace(s, needs=(*s.needs, *ids)) if group <= set(s.needs) else s for s in self.steps)
        return replace(self, steps=(*steps, *added))

    def required_inputs(self, agents: Iterable[str]) -> tuple[str, ...]:
        """The inputs the pipeline needs with these optional agents: its own, then each agent's, without repeats."""
        chosen = set(agents)
        extra = [field for o in self.optional_agents if o.agent in chosen for field in o.requires]
        return tuple(dict.fromkeys((*self.requires, *extra)))

    def waves(self) -> tuple[tuple[Step, ...], ...]:
        """Steps in dependency order. A step in a `parallel_group` runs with the other ready steps of its group; any
        other ready step runs alone, in file order."""
        done: set[str] = set()
        remaining = list(self.steps)
        waves: list[tuple[Step, ...]] = []
        while remaining:
            ready = [s for s in remaining if set(s.needs) <= done]
            first = ready[0]
            wave = tuple(s for s in ready if first.parallel_group is not None and s.parallel_group == first.parallel_group) or (first,)
            waves.append(wave)
            done.update(s.id for s in wave)
            remaining = [s for s in remaining if s not in wave]
        return tuple(waves)


def parse_pipeline(data: Any, settings: FlowSettings | None = None, source: str = "pipeline") -> Pipeline:
    """The pipeline in `data`, or a PipelineError that names `source` and lists every problem."""
    settings = settings or FlowSettings()
    problems: list[str] = []
    if not isinstance(data, dict):
        raise PipelineError(f"{source}: the file must be a JSON object")
    problems += [f"unknown key '{key}'" for key in data if key not in (*_TOP_KEYS, *_OPTIONAL_KEYS)]
    problems += [f"missing key '{key}'" for key in _TOP_KEYS if key not in data]
    if problems and any(p.startswith("missing") for p in problems):
        raise PipelineError(f"{source}: " + "; ".join(problems))
    steps = _steps(data["steps"], problems)
    writes = _writes(data, problems)
    problems += _step_rules(steps, writes)
    optional = _optional_agents(data["optional_agents"], steps, problems)
    gates = _gates(data["gates"], writes, problems)
    budget = _budget(data["budget"], settings, problems)
    choices = _choices(data["final_choices"], problems)
    requires = _requires(data.get("requires", []), "requires", problems)
    description = data.get("description", "")
    if not isinstance(description, str):
        problems.append("description must be text")
    standard = data.get("report_standard", DEFAULT_REPORT_STANDARD)
    if not isinstance(standard, str) or not _CHOICE.fullmatch(standard):
        problems.append("report_standard must be the name of a standard (lower case letters, digits and hyphens)")
    follow_ups = data.get("follow_ups", 0)
    if isinstance(follow_ups, bool) or not isinstance(follow_ups, int) or not 0 <= follow_ups < max(budget.max_rounds_per_agent, 1):
        problems.append("follow_ups must be a whole number from 0 to one below budget.max_rounds_per_agent")
    if problems:
        raise PipelineError(f"{source}: " + "; ".join(problems))
    return Pipeline(data["id"], writes, steps, optional, gates, budget, choices, description.strip(), requires, standard, follow_ups)


def load_pipelines(folder: Path = PIPELINES_ROOT, settings: FlowSettings | None = None) -> dict[str, Pipeline]:
    """Every pipeline of the folder by id; an invalid file raises PipelineError with all the problems."""
    found: dict[str, Pipeline] = {}
    problems: list[str] = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        pipeline = _load_file(path, settings or FlowSettings(), problems)
        if pipeline is not None:
            found[pipeline.id] = pipeline
    if problems:
        raise PipelineError("\n".join(problems))
    return found


def pipelines_problems(folder: Path = PIPELINES_ROOT, settings: FlowSettings | None = None) -> list[str]:
    problems: list[str] = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        _load_file(path, settings or FlowSettings(), problems)
    return problems


def _load_file(path: Path, settings: FlowSettings, problems: list[str]) -> Pipeline | None:
    source = f"pipelines/{path.name}"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        problems.append(f"{source}: the file is not valid JSON")
        return None
    try:
        pipeline = parse_pipeline(data, settings, source)
    except PipelineError as error:
        problems.append(str(error))
        return None
    if path.stem != pipeline.id:
        problems.append(f"{source}: the file name must be the id '{pipeline.id}'")
        return None
    return pipeline


# --- parts -------------------------------------------------------------------------------------------------------


def _writes(data: dict[str, Any], problems: list[str]) -> bool:
    pipeline_id, writes = data["id"], data["writes"]
    if pipeline_id not in PIPELINE_IDS:
        problems.append(f"id must be one of: {', '.join(PIPELINE_IDS)}")
    if not isinstance(writes, bool):
        problems.append("writes must be true or false")
        return False
    if writes and pipeline_id != "ticket-to-pr":
        problems.append("only ticket-to-pr writes")
    if pipeline_id == "ticket-to-pr" and not writes:
        problems.append("ticket-to-pr must write")
    return writes


def _steps(raw: Any, problems: list[str]) -> tuple[Step, ...]:
    if not isinstance(raw, list) or not raw:
        problems.append("steps needs at least one step")
        return ()
    steps: list[Step] = []
    seen: set[str] = set()
    for item in raw:
        step = _step(item, problems)
        if step is None:
            continue
        if step.id in seen:
            problems.append(f"step '{step.id}' appears twice")
        seen.add(step.id)
        steps.append(step)
    return tuple(steps)


def _step(item: Any, problems: list[str]) -> Step | None:
    if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
        problems.append("a step needs a text id")
        return None
    name, agent, runner = item["id"], item.get("agent"), item.get("runner")
    if (agent is None) == (runner is None):
        problems.append(f"step '{name}' has {'both an agent and a runner' if agent else 'neither an agent nor a runner'}: "
                        "use exactly one of agent and runner")
    if agent is not None and agent not in AGENT_NAMES:
        problems.append(f"step '{name}' has unknown agent '{agent}'")
    if runner is not None and runner not in RUNNERS:
        problems.append(f"step '{name}' has unknown runner '{runner}'")
    inputs = tuple(item.get("input", ()))
    problems += [f"step '{name}' has unknown input '{kind}'" for kind in inputs if kind not in INPUT_KINDS]
    group = item.get("parallel_group")
    return Step(name, agent, runner, group if isinstance(group, str) else None, tuple(item.get("needs", ())), inputs)


def _step_rules(steps: tuple[Step, ...], writes: bool) -> list[str]:
    problems: list[str] = []
    if steps and steps[0].agent != "planner":
        problems.append("the first step must be the planner")
    ids = {step.id for step in steps}
    for step in steps:
        problems += [f"step '{step.id}' needs itself" if need == step.id else f"step '{step.id}' needs '{need}', which is not a step"
                     for need in step.needs if need == step.id or need not in ids]
        if step.agent == "test":
            problems += [f"step '{step.id}' (agent test) must not take '{kind}' as input" for kind in TEST_FORBIDDEN_INPUTS if kind in step.input]
        if not writes:
            problems += _write_only(step)
    if writes:
        problems += _write_rules(steps)
    problems += _group_problems(steps)
    if not problems and _has_cycle(steps):
        problems.append("the steps have a cycle in their needs")
    return problems


# What a pipeline that writes must contain, in order: the engine runs the write phase from these kinds (flow/write_run.py).
WRITE_PHASE = (("analyst", None), (None, "worktree"), ("test", None), ("writer", None), (None, "checks"), ("code-reviewer", None), (None, "remote"))


def _write_rules(steps: tuple[Step, ...]) -> list[str]:
    """A pipeline that writes has the analysis, the worktree, the tests, the writer, the checks, the review and the push, once each, in order."""
    positions: list[int] = []
    problems: list[str] = []
    for agent, runner in WRITE_PHASE:
        found = [i for i, step in enumerate(steps) if (step.agent == agent if agent else step.runner == runner)]
        label = f"the {agent} agent" if agent else f"the {runner} runner"
        if len(found) != 1:
            problems.append(f"a pipeline that writes needs exactly one step for {label}")
        else:
            positions.append(found[0])
    if not problems and positions != sorted(positions):
        problems.append("the steps of a pipeline that writes must be in this order: analyst, worktree, test, writer, checks, code-reviewer, remote")
    return problems


def _write_only(step: Step) -> list[str]:
    if step.agent in WRITE_ONLY_AGENTS:
        return [f"a pipeline that does not write cannot have the '{step.agent}' agent (step '{step.id}')"]
    if step.runner in RUNNERS:  # every runner writes
        return [f"a pipeline that does not write cannot have the '{step.runner}' runner (step '{step.id}')"]
    return []


def _group_problems(steps: tuple[Step, ...]) -> list[str]:
    needs: dict[str, set[tuple[str, ...]]] = {}
    for step in steps:
        if step.parallel_group is not None:
            needs.setdefault(step.parallel_group, set()).add(tuple(sorted(step.needs)))
    return [f"parallel group '{group}' mixes steps with different needs" for group, kinds in needs.items() if len(kinds) > 1]


def _has_cycle(steps: tuple[Step, ...]) -> bool:
    needs = {step.id: set(step.needs) for step in steps}
    done: set[str] = set()
    while len(done) < len(needs):
        ready = {name for name, deps in needs.items() if name not in done and deps <= done}
        if not ready:
            return True
        done |= ready
    return False


def _optional_agents(raw: Any, steps: tuple[Step, ...], problems: list[str]) -> tuple[OptionalAgent, ...]:
    if not isinstance(raw, list):
        problems.append("optional_agents must be a list")
        return ()
    used = {step.agent for step in steps}
    found: list[OptionalAgent] = []
    for item in raw:
        agent = item.get("agent") if isinstance(item, dict) else None
        when = item.get("when") if isinstance(item, dict) else None
        problem = _optional_problem(agent, when, used, found)
        if problem is not None:
            problems.append(problem)
        else:
            found.append(OptionalAgent(agent, when.strip(), _requires(item.get("requires", []), f"optional agent '{agent}' requires", problems)))
    return tuple(found)


def _optional_problem(agent: Any, when: Any, used: set[str | None], found: list[OptionalAgent]) -> str | None:
    if agent not in READERS:
        return f"optional agent '{agent}' must be a reader ({', '.join(READERS)})"
    if agent in used:
        return f"optional agent '{agent}' is already a step"
    if any(other.agent == agent for other in found):
        return f"optional agent '{agent}' appears twice"
    if not isinstance(when, str) or not when.strip():
        return f"optional agent '{agent}' needs a reason in 'when'"
    return None


def _requires(raw: Any, label: str, problems: list[str]) -> tuple[str, ...]:
    if not isinstance(raw, list) or any(field not in INPUT_FIELDS for field in raw):
        problems.append(f"{label} must be a list of: {', '.join(INPUT_FIELDS)}")
        return ()
    return tuple(raw)


def _gates(raw: Any, writes: bool, problems: list[str]) -> tuple[str, ...]:
    gates = tuple(raw) if isinstance(raw, list) else None
    if gates is None:
        problems.append("gates must be a list")
        return ()
    if writes and gates != ("plan", "diff"):
        problems.append("gates must be plan and diff for a pipeline that writes")
    if not writes and gates:
        problems.append("gates must be empty for a pipeline that does not write")
    return gates


def _budget(raw: Any, settings: FlowSettings, problems: list[str]) -> BudgetLimits:
    empty = BudgetLimits(0, 0, 0, 0)
    if not isinstance(raw, dict):
        problems.append("budget must be an object")
        return empty
    missing = [key for key in _BUDGET_KEYS if key not in raw]
    if missing:
        problems.append(f"budget is missing {', '.join(missing)}")
        return empty
    ceilings = {"max_seconds": settings.max_seconds, "max_calls": settings.max_calls,
                "max_rounds_per_agent": settings.max_rounds_per_agent, "review_rounds": settings.review_rounds}
    values = {key: _number(key, raw[key], problems) for key in _BUDGET_KEYS}
    for key, value in values.items():
        if value is not None and value > ceilings[key]:
            problems.append(f"budget.{key} is above the setting ({value:g} > {ceilings[key]:g}); raise settings.flow to allow it")
    return BudgetLimits(*(values[key] or 0 for key in _BUDGET_KEYS))


def _number(key: str, value: Any, problems: list[str]) -> float | None:
    seconds = key == "max_seconds"
    low = 0 if key == "review_rounds" else 1e-9
    valid = isinstance(value, (int, float)) and not isinstance(value, bool) and (seconds or isinstance(value, int))
    if not valid or value < low:
        what = "a positive number" if seconds else f"a whole number of {0 if key == 'review_rounds' else 1} or more"
        problems.append(f"budget.{key} must be {what}")
        return None
    return value


def _choices(raw: Any, problems: list[str]) -> tuple[str, ...]:
    if not isinstance(raw, list) or not raw:
        problems.append("final_choices needs at least one choice")
        return ()
    seen: set[str] = set()
    for choice in raw:
        if not isinstance(choice, str) or not _CHOICE.fullmatch(choice):
            problems.append(f"choice '{choice}' is not an id (lower case letters, digits and hyphens)")
        elif choice in seen:
            problems.append(f"choice '{choice}' appears twice")
        seen.add(str(choice))
    if "stop" not in seen:
        problems.append("final_choices must include stop")
    return tuple(raw)
