"""Merging helpers for plan arguments: missing playbook, servers, environment and time window are filled from hints."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...core.extensions import PlanHints


def merge_plan_arguments(arguments: Mapping[str, Any], hints: PlanHints | None) -> tuple[dict[str, Any], bool]:
    """Copy of arguments with missing playbook/servers/env/since/until filled from hints; (merged, used_any).

    Never overwrites a key the caller gave. Never adds servers when the caller gave a playbook.
    """
    merged = dict(arguments)
    if hints is None:
        return merged, False

    used = False
    if "playbook" not in merged and hints.playbook is not None:
        merged["playbook"] = hints.playbook
        used = True

    if "playbook" not in merged and "servers" not in merged and hints.servers:
        merged["servers"] = list(hints.servers)
        used = True

    if "env" not in merged and hints.env is not None:
        merged["env"] = hints.env
        used = True

    if "since" not in merged and "until" not in merged and hints.since is not None and hints.until is not None:
        merged["since"] = hints.since.isoformat()
        merged["until"] = hints.until.isoformat()
        used = True

    return merged, used


