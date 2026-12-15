"""The rule files that agents are told (spec 015): `rules/common.md` and `contracts/<server-id>/rules.md` and `skills.md`.

A leaf module: it reads text and nothing else, so the Hub (for clients) and the agents (for readers) load the same files.
"""
from __future__ import annotations

import json
from functools import cache

from .config import CONTRACTS_ROOT, HUB_ROOT, RULES_ROOT


def common_rules() -> str:
    """The rules every client and agent obeys: the rule lines of `rules/common.md`, without its introduction."""
    lines = (RULES_ROOT / "common.md").read_text(encoding="utf-8").splitlines()
    return "\n".join(["## Common rules", "", *(line for line in lines if line.startswith("- **"))])


def child_contract(server_id: str) -> str:
    """What an agent that uses the child is told: `contracts/<server-id>/rules.md`, then `skills.md`, whole.

    `setup.md` is for the person who installs the child and is never sent. An empty string when the child has no folder.
    """
    folder = CONTRACTS_ROOT / server_id
    parts = [(folder / name).read_text(encoding="utf-8").rstrip("\n") for name in ("rules.md", "skills.md") if (folder / name).is_file()]
    return "\n\n".join(parts)


@cache
def family_servers() -> dict[str, str]:
    """Tool family (a feature of the default catalog, `config/hub.example.json`) -> the child that serves it, so a
    reader's skill names a family and never a child."""
    catalog = json.loads((HUB_ROOT / "config" / "hub.example.json").read_text(encoding="utf-8"))
    return {feature: tools[0]["server"] for feature, block in catalog.get("features", {}).items()
            if (tools := block.get("tools")) and isinstance(tools[0].get("server"), str)}
