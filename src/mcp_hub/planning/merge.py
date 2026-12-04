"""Merging and normalization helpers for plan arguments and time windows."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from ..extensions import PlanHints
from ..textnorm import parse_iso


def parse_window(since: Any, until: Any, max_hours: int) -> tuple[datetime, datetime] | None:
    """Parse and validate an ISO-8601 time window into aware UTC datetimes.

    Returns None when both are None. Raises ValueError when only one is given,
    since >= until, or the span exceeds max_hours.
    """
    if since is None and until is None:
        return None
    if since is None or until is None:
        raise ValueError("Both 'since' and 'until' are required for a time window.")

    since_dt = _to_utc_datetime(since, "since")
    until_dt = _to_utc_datetime(until, "until")

    if since_dt >= until_dt:
        raise ValueError("'since' must be strictly before 'until'.")

    span_seconds = (until_dt - since_dt).total_seconds()
    if span_seconds > max_hours * 3600:
        raise ValueError(f"Time window span ({span_seconds / 3600:.1f}h) exceeds limit of {max_hours} hours.")

    return since_dt, until_dt


def _to_utc_datetime(value: Any, name: str) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        dt = parse_iso(value)
        if dt is None:
            raise ValueError(f"Invalid date-time format for '{name}': {value}")
    else:
        raise ValueError(f"Invalid date-time for '{name}': expected string or datetime.")

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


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


