"""Text helpers shared by every layer: folding for matching (lower case, no diacritics), one ISO-8601 parser, and
the time-window check built on it.
Leaf module: no batonworks imports.
"""
from __future__ import annotations

import unicodedata
from datetime import UTC, datetime
from typing import Any


def fold(text: str) -> str:
    """Casefold and strip diacritics (for example 'H\u00f4m nay' -> 'hom nay').

    The two legacy copies (bitnet/rules.py and the old plan_merge.py) mapped U+0110 to "d" and "D" respectively; casefold makes
    both the same, so one definition serves both.
    """
    text = text.replace("\u0111", "d").replace("\u0110", "D")
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c)).casefold()


def parse_iso(value: Any) -> datetime | None:
    """An ISO-8601 date-time (a trailing `Z` means UTC) as the parser reads it, naive when it has no offset; None when it is not one."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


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
