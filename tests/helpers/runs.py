"""Shared fakes for the run store and the flow engine tests (spec 011 T061, T063)."""
from __future__ import annotations

import asyncio
import copy
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from batonworks.flow.engine import AgentCall, AgentResult, Evidence
from batonworks.flow.pipelines import parse_pipeline
from batonworks.flow.planner_contract import Workflow


class FakeProtector:
    """Marks every sealed blob so a test can see what reached the file; unprotect reverses it."""
    available = True

    def protect(self, data: bytes) -> bytes:
        return b"SEALED:" + bytes(reversed(data))

    def unprotect(self, data: bytes) -> bytes:
        assert data.startswith(b"SEALED:"), "a blob was stored without protect"
        return bytes(reversed(data[len(b"SEALED:"):]))


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


ANALYZE = {
    "id": "analyze-ticket", "writes": False,
    "description": "Read a ticket and the code, and compare them.",
    "requires": ["issue_key", "project"],
    "steps": [
        {"id": "plan", "agent": "planner", "input": ["request", "kb"]},
        {"id": "ticket", "agent": "ticket", "parallel_group": "read", "needs": ["plan"], "input": ["task"]},
        {"id": "source", "agent": "source", "parallel_group": "read", "needs": ["plan"], "input": ["task"]},
        {"id": "analyze", "agent": "analyst", "needs": ["ticket", "source"], "input": ["evidence", "kb"]},
    ],
    "optional_agents": [
        {"agent": "data", "when": "the ticket names a table", "requires": ["env"]},
        {"agent": "runtime", "when": "the ticket names an error", "requires": ["env", "window_start", "window_end"]},
        {"agent": "pr", "when": "the ticket links a pull request"},
    ],
    "gates": [], "budget": {"max_seconds": 30, "max_calls": 5, "max_rounds_per_agent": 3, "review_rounds": 0},
    "final_choices": ["implement", "investigate-more", "write-tests", "stop"],
}


def analyze_pipeline(**changes: Any):
    data = copy.deepcopy(ANALYZE)
    data.update(changes)
    return parse_pipeline(data)


def workflow(**changes: Any) -> Workflow:
    base: dict[str, Any] = {"pipeline": "analyze-ticket", "project": "orders", "env": None, "inputs": {"issue_key": "AB-123"}}
    return Workflow(**{**base, **changes})


class FakeTeam:
    """Scripted agents. Each call is recorded; a reader saves one piece of evidence and answers with a summary."""

    def __init__(self) -> None:
        self.calls: list[AgentCall] = []
        self.script: dict[str, Callable[[AgentCall], Awaitable[AgentResult]]] = {}
        self.started: dict[str, asyncio.Event] = {}

    def agents(self, *names: str) -> dict[str, Callable[[AgentCall], Awaitable[AgentResult]]]:
        return {name: self._agent(name) for name in names}

    def _agent(self, name: str) -> Callable[[AgentCall], Awaitable[AgentResult]]:
        async def run(call: AgentCall) -> AgentResult:
            self.calls.append(call)
            self.started.setdefault(name, asyncio.Event()).set()
            if name in self.script:
                return await self.script[name](call)
            return await (self._analyst(call) if name == "analyst" else self._reader(name, call))
        return run

    async def _reader(self, name: str, call: AgentCall) -> AgentResult:
        source_id = f"{name}-1"
        await call.add_evidence(Evidence(source_id, name, f"{name}__read", f"{name} evidence text"))
        return AgentResult(output={"summary": f"{name} found it [{source_id}]", "limitation": None, "evidence_ids": [source_id]}, calls=1)

    async def _analyst(self, call: AgentCall) -> AgentResult:
        findings = call.inputs["evidence"]
        return AgentResult(output="# Report\n" + "; ".join(f"{item['agent']} said: {item['summary']}" for item in findings))

    def count(self, name: str) -> int:
        return sum(1 for call in self.calls if call.step.agent == name)

    def of(self, name: str) -> AgentCall:
        return next(call for call in self.calls if call.step.agent == name)
