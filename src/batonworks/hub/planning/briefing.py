"""Guidance sent when a workflow stage first needs it: the playbook, an included playbook, a child's contract, and at
`ready` the report standard. `plan.briefed` holds what was sent, so a continuation or a Hub restart repeats nothing."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from ...core.rule_files import child_contract
from .workflow_definition import TERMINALS


def needed(plan: Any, server_of: Mapping[str, str]) -> list[str]:
    """The sections the active stage rests on, in the order they are read."""
    playbook, workflow = plan.playbook, plan.workflow
    if workflow.stage in TERMINALS:
        return ["report"] if workflow.stage == "ready" and playbook.report else []
    # An included playbook without stages of its own is only prose, so it belongs to the first stage.
    included = [f"included:{name}" for name in playbook.included if workflow.stage.startswith(f"{name}.")
                or not any(node.startswith(f"{name}.") for node in workflow.definition.nodes)]
    servers = sorted({server_of[tool] for tool in workflow.node()["tools"] if tool in server_of})
    return ["playbook", *included, *(f"server:{server_id}" for server_id in servers)]


async def briefing(plan: Any, server_of: Mapping[str, str]) -> str:
    """The text of the needed sections that were not sent yet; an empty string when there is none."""
    names = [name for name in needed(plan, server_of) if name not in plan.briefed]
    if not names:
        return ""
    text = await asyncio.to_thread(lambda: "\n\n".join(filter(None, (_section(plan.playbook, name) for name in names))))
    plan.briefed.update(names)
    return text


def _section(playbook: Any, name: str) -> str:
    kind, _, key = name.partition(":")
    if kind == "playbook":
        return f"# Playbook {playbook.id}\n\n{playbook.body}"
    if kind == "included":
        return f"# Included: {key}\n\n{playbook.included[key]}"
    if kind == "report":
        return f"# Report standard\n\n{playbook.report}"
    contract = child_contract(key)
    return f"## {key}\n{contract}" if contract else ""
