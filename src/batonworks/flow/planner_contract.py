"""The workflow the Planner returns, and the check that makes it trustworthy (spec 011, research R14).

The Planner is a model, so its answer is data to validate, not to trust: `parse_workflow` (below) refuses a pipeline that
does not exist, an optional agent that is not on the pipeline's list or has no reason, and a project or environment that
is not registered. A missing input is never guessed: it becomes a question.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from ..core.projects import ProjectConfig
from .pipelines import INPUT_FIELDS, Pipeline

# The inputs a request may give besides the project and the environment.
REQUEST_INPUTS = ("issue_key", "pr_url", "rcid", "service", "window_start", "window_end")


@dataclass(frozen=True)
class OptionalChoice:
    agent: str
    reason: str


@dataclass(frozen=True)
class Question:
    field: str
    text: str


@dataclass(frozen=True)
class Workflow:
    """What the Planner decided: the pipeline, the scope, who joins and why, and what is still missing."""
    pipeline: str | None = None
    project: str | None = None
    env: str | None = None
    inputs: Mapping[str, str] = field(default_factory=dict)
    optional_agents: tuple[OptionalChoice, ...] = ()
    questions: tuple[Question, ...] = ()
    explanation: str = ""

    def value(self, name: str) -> str | None:
        """The project, the environment, or one of the request inputs; None when it is not set."""
        if name == "project":
            return self.project
        if name == "env":
            return self.env
        return self.inputs.get(name)

    def with_values(self, **values: str) -> Workflow:
        """A copy with these values set (`project`, `env` or a request input) and those questions answered."""
        project, env = values.get("project", self.project), values.get("env", self.env)
        inputs = {**self.inputs, **{key: text for key, text in values.items() if key in REQUEST_INPUTS}}
        questions = tuple(q for q in self.questions if q.field not in values)
        return Workflow(self.pipeline, project, env, inputs, self.optional_agents, questions, self.explanation)

    def to_json(self) -> dict[str, Any]:
        return {
            "pipeline": self.pipeline, "project": self.project, "env": self.env, "inputs": dict(self.inputs),
            "optional_agents": [{"agent": o.agent, "reason": o.reason} for o in self.optional_agents],
            "questions": [{"field": q.field, "text": q.text} for q in self.questions],
            "explanation": self.explanation,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Workflow:
        """A workflow this module wrote earlier (from the run store), not one a model just made."""
        return cls(
            data.get("pipeline"), data.get("project"), data.get("env"), dict(data.get("inputs") or {}),
            tuple(OptionalChoice(item["agent"], item["reason"]) for item in data.get("optional_agents") or ()),
            tuple(Question(item["field"], item["text"]) for item in data.get("questions") or ()),
            data.get("explanation") or "",
        )


class WorkflowInvalid(ValueError):
    """The Planner's answer breaks a rule; the message lists every problem, so the Planner can correct it."""


_KEYS = ("pipeline", "project", "env", "inputs", "optional_agents", "questions", "explanation")


def parse_workflow(
    text: str, pipelines: Mapping[str, Pipeline], projects: Mapping[str, ProjectConfig] | None = None,
    unavailable: Iterable[str] = (),
) -> Workflow:
    """The workflow the Planner's answer says, or WorkflowInvalid. Words around the JSON (a fence, a sentence) are ignored."""
    data = _json_object(text)
    problems = [f"unknown key '{key}'" for key in data if key not in _KEYS] + [f"missing key '{key}'" for key in _KEYS if key not in data]
    if any(problem.startswith("missing") for problem in problems):
        raise WorkflowInvalid("; ".join(problems))
    pipeline = _pipeline(data, pipelines, problems)
    project, env = _scope(data, projects, problems)
    inputs = _inputs(data["inputs"], problems)
    optional = _optional(data["optional_agents"], pipeline, set(unavailable), problems)
    questions = _questions(data["questions"], problems)
    if problems:
        raise WorkflowInvalid("; ".join(problems))
    return Workflow(data["pipeline"], project, env, inputs, optional, questions, str(data["explanation"] or "").strip())


def fill_hints(workflow: Workflow, hints: Mapping[str, str]) -> Workflow:
    """Add the hints read from the request (a Jira key, a pull request URL) to the inputs the Planner left out."""
    if workflow.pipeline is None:
        return workflow
    missing = {key: value for key, value in hints.items() if key in REQUEST_INPUTS and key not in workflow.inputs}
    return replace(workflow, inputs={**workflow.inputs, **missing}) if missing else workflow


def _json_object(text: str) -> dict[str, Any]:
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start:end + 1]) if 0 <= start < end else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise WorkflowInvalid("the answer is not a JSON object: answer with one JSON object and nothing else")
    return data


def _pipeline(data: dict[str, Any], pipelines: Mapping[str, Pipeline], problems: list[str]) -> Pipeline | None:
    name = data["pipeline"]
    if name is None:
        if not str(data["explanation"] or "").strip():
            problems.append("with pipeline null, explanation must say why no pipeline fits and name the pipelines that can run")
        return None
    if name not in pipelines:
        problems.append(f"pipeline '{name}' is not one of: {', '.join(pipelines)}")
        return None
    return pipelines[name]


def _scope(data: dict[str, Any], projects: Mapping[str, ProjectConfig] | None, problems: list[str]) -> tuple[str | None, str | None]:
    project, env = data["project"] or None, data["env"] or None
    if projects is None:
        return project, env
    if project is not None and project not in projects:
        problems.append(f"project '{project}' is not registered (use one of: {', '.join(projects)}, or null and ask)")
        project = None
    allowed = projects[project].allowed_envs if project else None
    if env is not None and allowed is not None and env not in allowed:
        problems.append(f"env '{env}' is not allowed for project '{project}' (use one of: {', '.join(allowed)}, or null and ask)")
    return project, env


def _inputs(raw: Any, problems: list[str]) -> dict[str, str]:
    if not isinstance(raw, dict):
        problems.append("inputs must be an object")
        return {}
    inputs: dict[str, str] = {}
    for key, value in raw.items():
        if key not in REQUEST_INPUTS:
            problems.append(f"unknown input '{key}' (use: {', '.join(REQUEST_INPUTS)})")
        elif value in (None, ""):
            continue
        elif not isinstance(value, str):
            problems.append(f"input '{key}' must be text")
        else:
            inputs[key] = value.strip()
    return inputs


def _optional(raw: Any, pipeline: Pipeline | None, unavailable: set[str], problems: list[str]) -> tuple[OptionalChoice, ...]:
    if not isinstance(raw, list):
        problems.append("optional_agents must be a list")
        return ()
    allowed = {o.agent for o in pipeline.optional_agents} if pipeline else set()
    chosen: list[OptionalChoice] = []
    for item in raw:
        agent = item.get("agent") if isinstance(item, dict) else None
        reason = item.get("reason") if isinstance(item, dict) else None
        problem = _optional_problem(agent, reason, allowed, unavailable, chosen)
        if problem:
            problems.append(problem)
        else:
            chosen.append(OptionalChoice(agent, reason.strip()))
    return tuple(chosen)


def _optional_problem(agent: Any, reason: Any, allowed: set[str], unavailable: set[str], chosen: list[OptionalChoice]) -> str | None:
    if agent not in allowed:
        return f"optional agent '{agent}' is not one the pipeline allows (allowed: {', '.join(sorted(allowed)) or 'none'})"
    if agent in unavailable:
        return f"optional agent '{agent}' is unavailable: leave it out"
    if any(other.agent == agent for other in chosen):
        return f"optional agent '{agent}' appears twice"
    if not isinstance(reason, str) or not reason.strip():
        return f"optional agent '{agent}' needs a reason"
    return None


def _questions(raw: Any, problems: list[str]) -> tuple[Question, ...]:
    if not isinstance(raw, list):
        problems.append("questions must be a list")
        return ()
    questions: list[Question] = []
    for item in raw:
        name = item.get("field") if isinstance(item, dict) else None
        text = item.get("text") if isinstance(item, dict) else None
        if name not in (*INPUT_FIELDS, "input"):
            problems.append(f"question field '{name}' is not an input (use: {', '.join(INPUT_FIELDS)}, input)")
        elif not isinstance(text, str) or not text.strip():
            problems.append("a question needs its text")
        else:
            questions.append(Question(name, text.strip()))
    return tuple(questions)
