"""Text helpers shared by every layer: folding for matching (lower case, no diacritics) and one ISO-8601 parser.
Leaf module: no mcp_hub imports.
"""
from __future__ import annotations

import unicodedata
from datetime import datetime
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
