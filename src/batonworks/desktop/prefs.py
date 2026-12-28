"""The app's remembered choices in its own `%APPDATA%/batonworks-status/desktop.json`: look, language, the window's place, the mini bar,
which targets an account switch changes, and what the last chat used.

No secrets, and nothing of the Hub: the app keeps its own file outside the Hub's checkout.
"""
from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path

from .accounts import TARGETS
from .constants import APP_DATA_DIR
from .i18n import LANGUAGES
from .theme import CARD_OPACITY_RANGE, GLASS_STYLES, THEMES, TINT_RANGE

PREFS_PATH = Path(os.environ.get("APPDATA") or Path.home() / ".config") / APP_DATA_DIR / "desktop.json"


def _integers(value: object, count: int) -> bool:
    return isinstance(value, list) and len(value) == count \
        and all(isinstance(item, int) and not isinstance(item, bool) for item in value)


def _in_range(bounds: tuple[int, int]) -> Callable[[object], bool]:
    return lambda value: isinstance(value, int) and not isinstance(value, bool) and bounds[0] <= value <= bounds[1]


# Every key the file may hold, with the rule its value must meet; anything else is dropped.
_RULES: dict[str, Callable[[object], bool]] = {
    "theme": lambda value: value in THEMES,
    "language": lambda value: value in LANGUAGES,
    "glass": lambda value: isinstance(value, bool),
    "card_opacity": _in_range(CARD_OPACITY_RANGE),
    "tint": _in_range(TINT_RANGE),
    "glass_style": lambda value: value in GLASS_STYLES,
    "compact": lambda value: isinstance(value, bool),
    "compact_pos": lambda value: _integers(value, 2),
    # The full window without its frame: x, y, width, height.
    "window_rect": lambda value: _integers(value, 4) and min(value[2:]) > 0,
    "maximized": lambda value: isinstance(value, bool),
    "account_targets": lambda value: isinstance(value, list) and all(item in TARGETS for item in value)
    and len(set(value)) == len(value),
    # The Chat page's last agent, model, effort, and plan mode.
    "chat": lambda value: isinstance(value, dict) and set(value) <= {"agent", "model", "effort", "mode"}
    and all(isinstance(item, str) for item in value.values()),
}


def valid_prefs(value: object) -> dict[str, object]:
    """Known keys with valid values only."""
    if not isinstance(value, dict):
        return {}
    return {key: value[key] for key, rule in _RULES.items() if key in value and rule(value[key])}


def load_prefs(path: Path | None) -> dict[str, object]:
    """The saved choices; a missing or broken file means none."""
    if path is None:
        return {}
    try:
        return valid_prefs(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def save_prefs(path: Path | None, prefs: dict[str, object]) -> bool:
    """Write atomically; False when the file cannot be written (the choice then lasts for this session)."""
    if path is None:
        return False
    temp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(json.dumps(valid_prefs(prefs), indent=2) + "\n", encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        temp.unlink(missing_ok=True)
        return False
    return True
