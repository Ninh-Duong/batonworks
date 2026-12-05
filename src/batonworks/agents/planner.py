"""The Planner agent: turns the user's request into a workflow answer (spec 011, research R14).

It runs one conversation on the shared model loop. Its only tools are the knowledge base tools. The caller supplies the
check (`validate`) that decides whether an answer is a usable workflow: an invalid answer is sent back once with the
problem, and a second invalid answer ends in PlannerExhausted. This part knows no pipeline file or project registry, so
it never imports `flow`.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..core.hub_client import HubClient
from ..core.settings import JobSettings
from ..core.tool_meta import is_read_only_tool
from ..llm.harness import Exchange
from ..llm.loop import LoopError, minimize_model_content, run_model_loop, validate_tool_call
from ..llm.providers import ModelProvider, ModelToolCall
from .roster import AgentSpec

KB_PREFIX = "kb__"
_ISSUE_KEY = re.compile(r"\b([A-Z][A-Z0-9]{1,9})-(\d{1,6})\b")
_PR_URL = re.compile(r"https://bitbucket\.org/[\w.-]+/[\w.-]+/pull-requests/\d+")
# Letters before a dash and digits that are not a Jira project (UTF-8, ISO-8601, SHA-256).
_NOT_PROJECTS = frozenset({"UTF", "ISO", "SHA", "RFC", "TLS", "SSL", "AES", "RSA", "TCP", "UDP", "HTTP", "RPC", "SQL", "PDF", "USB"})


class PlannerRejected(Exception):
    """Raised by the caller's `validate`: the message names what is wrong with the Planner's answer."""


class PlannerExhausted(Exception):
    """The Planner answered invalidly twice; the message is the last problem."""


@dataclass(frozen=True)
class PlannerContext:
    """What the Planner is told besides the request: what it may choose, and what it must not use."""
    pipelines: list[dict[str, Any]]
    projects: dict[str, list[str]]  # alias -> allowed environments
    unavailable_agents: tuple[str, ...] = ()
    hints: dict[str, str] = field(default_factory=dict)


def request_hints(request: str) -> dict[str, str]:
    """The Jira key and the Bitbucket pull request URL that the request names, when it names one (the first of each)."""
    hints: dict[str, str] = {}
    key = next((m.group(0) for m in _ISSUE_KEY.finditer(request) if m.group(1) not in _NOT_PROJECTS), None)
    if key is not None:
        hints["issue_key"] = key
    url = _PR_URL.search(request)
    if url is not None:
        hints["pr_url"] = url.group(0)
    return hints


async def run_planner[T](
    spec: AgentSpec, provider: ModelProvider, hub: HubClient, request: str, context: PlannerContext,
    validate: Callable[[str], T], *, max_attempts: int = 2, max_rounds: int = JobSettings().specialist_max_rounds,
    output_tokens: int = JobSettings().provider_output_tokens, result_chars: int = JobSettings().tool_result_chars,
) -> T:
    """Ask for a workflow; return what `validate` makes of the answer, or raise PlannerExhausted."""
    await hub.plan("Plan the user's request", families=[], steps=["read the knowledge base when a term needs explaining"])
    tools = [tool for tool in await hub.list_tools() if tool.name.startswith(KB_PREFIX) and is_read_only_tool(tool)]
    payload = {"request": request, "pipelines": context.pipelines, "projects": context.projects,
               "unavailable_agents": list(context.unavailable_agents), "hints": {**request_hints(request), **context.hints}}
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": spec.prompt},
        {"role": "user", "content": minimize_model_content(json.dumps(payload, ensure_ascii=False), limit=20 * result_chars)},
    ]

    async def handle(call: ModelToolCall) -> tuple[Exchange, None]:
        try:
            validate_tool_call(call, tools)
        except LoopError as error:
            return Exchange(call.call_id, "", f"Error: {error}."), None
        result = await hub.call(call.name, call.arguments)
        return Exchange(call.call_id, "", minimize_model_content(result, limit=result_chars)), None

    problem = ""
    for _ in range(max_attempts):
        outcome = await run_model_loop(provider, messages, tools, handle, max_rounds=max_rounds, output_tokens=output_tokens)
        try:
            return validate(outcome.text)
        except PlannerRejected as rejected:
            problem = str(rejected)
            messages = [*messages, {"role": "assistant", "content": outcome.text},
                        {"role": "user", "content": f"Your answer was not valid: {problem}. Answer again with one JSON object."}]
    raise PlannerExhausted(problem)
