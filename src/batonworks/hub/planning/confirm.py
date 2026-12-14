"""Playbook confirmation for `hub__plan`: the Hub offers the playbooks that fit a task, and plans only after the
user picks one.

The offer carries a `confirm_token`. A token is single use, bound to the task text, limited to the offered
choices, and expires after `policy.confirmTokenSeconds`. Pure logic: the Hub runtime makes the offer, the
refusal, and the audit events.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from ...core.client_profiles import ClientProfile
from .playbooks import Playbook
from .policy import PolicyRefused

CONFIRM_ARG = "confirm_token"
# The user chose a plan without a playbook: the servers and steps the agent declares.
NONE_CHOICE = "none"

_WORD = re.compile(r"[a-z0-9]{3,}")
# Words that match every playbook's wording and so say nothing about the task.
_STOP = frozenset({"the", "and", "for", "with", "that", "this", "from", "user", "wants", "gives", "when", "what"})


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower())) - _STOP


def _scores(task: str, playbooks: Mapping[str, Playbook]) -> dict[str, int]:
    words = _words(task)
    return {pb_id: len(words & _words(playbook.when)) for pb_id, playbook in playbooks.items()}


def choices(task: str, playbooks: Mapping[str, Playbook]) -> list[tuple[str, str]]:
    """(playbook ID or NONE_CHOICE, what it is for), best match first; the no-playbook choice is always last."""
    scores = _scores(task, playbooks)
    ranked = sorted(playbooks, key=lambda pb_id: (-scores[pb_id], pb_id))
    listed = [(pb_id, playbooks[pb_id].when) for pb_id in ranked]
    return [*listed, (NONE_CHOICE, "no playbook: a custom plan with the child servers and steps you declare")]


def needs_confirmation(mode: str, task: str, playbooks: Mapping[str, Playbook]) -> bool:
    """`always`: every plan without a confirmed choice; `ambiguous`: unless exactly one playbook matches; `off`: never."""
    if mode == "off":
        return False
    if mode == "always":
        return True
    return sum(1 for score in _scores(task, playbooks).values() if score > 0) != 1


def single_match(task: str, playbooks: Mapping[str, Playbook]) -> str | None:
    """The one playbook whose wording matches the task, or None when none or several do."""
    matched = [pb_id for pb_id, score in _scores(task, playbooks).items() if score > 0]
    return matched[0] if len(matched) == 1 else None


def offer_text(token: str, options: Iterable[tuple[str, str]]) -> str:
    listed = "\n".join(f"- {choice}: {what}" for choice, what in options)
    return (
        "No plan yet: confirm the playbook with the user first. Ask which of these fits their request, then call "
        f"hub__plan again with the same task, the chosen playbook (omit it for {NONE_CHOICE}), and "
        f"{CONFIRM_ARG}: {token}.\n"
        f"Choices:\n{listed}"
    )


def _format_choices(items: tuple[str, ...], default: str) -> str:
    return ", ".join(f"{item} (recommended)" if item == default else item for item in items)


def session_offer_text(
    token: str,
    options: Iterable[tuple[str, str]] | None,
    profile: ClientProfile | None,
    known_clients: Iterable[str] = (),
    *,
    shared_service: bool = True,
) -> str:
    """Format the confirmation offer for playbook and/or client execution setup."""
    if profile is None or not profile.has_choices:
        base = offer_text(token, options or ())
        clients = list(known_clients)
        if clients:
            base += f"\nTip: if running inside [{', '.join(clients)}], pass client='<id>' to confirm its model options."
        return base
    lines = [
        "No plan yet: confirm the session setup with the user first, then call hub__plan again with the same task, "
        "their choices, and",
        f"{CONFIRM_ARG}: {token}.",
    ]
    if options is not None:
        listed = "\n".join(f"- {choice}: {what}" for choice, what in options)
        lines.append(f"Playbook choices (omit playbook for {NONE_CHOICE}):\n{listed}")
    exec_lines = [
        f"Execution setup for client '{profile.key}' (mechanism: {profile.mechanism}):",
        f"- execution_mode: {_format_choices(profile.modes, profile.default_mode)}",
        f"- orchestrate_model (planning, user confirmation, synthesis): {_format_choices(profile.orchestrate_models, profile.default_orchestrate_model)}",
    ]
    if "multi_agent" in profile.modes:
        exec_lines.append(
            f"- execute_model (fast subagent stages when multi_agent): {_format_choices(profile.execute_models, profile.default_execute_model)}"
        )
    elif not shared_service:
        exec_lines.append("- note: multi_agent requires the shared service; only single_agent is available on isolated stdio.")
    lines.append("\n".join(exec_lines))
    return "\n\n".join(lines)


def _digest(task: str) -> str:
    return hashlib.sha256(task.strip().encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ConfirmOffer:
    """Single-use confirmation offer bound to one task, optional playbook choices, and optional client profile."""

    expires: float
    digest: str
    playbooks: frozenset[str] | None = None
    profile_key: str | None = None


class ConfirmTokens:
    """Issued offers by token: each one is used once, for one task, and only for the choices it offered."""

    def __init__(self, ttl_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl_seconds = ttl_seconds
        self.clock = clock
        self._issued: dict[str, ConfirmOffer] = {}

    def issue(self, task: str, offered: Iterable[str] | None = None, *, profile_key: str | None = None) -> str:
        self._prune()
        token = secrets.token_urlsafe(16)
        playbooks = frozenset(offered) if offered is not None else None
        self._issued[token] = ConfirmOffer(self.clock() + self.ttl_seconds, _digest(task), playbooks, profile_key)
        return token

    def redeem(self, token: object, task: str, choice: str | None = None) -> ConfirmOffer:
        """Use a token for one choice; PolicyRefused says what to do when it does not fit."""
        entry = self._issued.pop(token, None) if isinstance(token, str) else None
        if entry is None or self.clock() > entry.expires:
            raise PolicyRefused(
                f"'{CONFIRM_ARG}' is unknown, already used, or expired. Ask the user again: call hub__plan "
                "without it to get a new offer."
            )
        if entry.digest != _digest(task):
            raise PolicyRefused(f"'{CONFIRM_ARG}' was issued for another task. Ask the user again for this one.")
        if entry.playbooks is not None and choice not in entry.playbooks:
            raise PolicyRefused(f"'playbook' must be one of the offered choices: {', '.join(sorted(entry.playbooks))}.")
        return entry

    def _prune(self) -> None:
        now = self.clock()
        for token in [token for token, entry in self._issued.items() if now > entry.expires]:
            del self._issued[token]


# The two answers to the once-per-session question of `policy.confirmPlaybook = session`.
AUTO_MODE, PLAN_MODE = "auto", "plan"
MODE_ARG = "confirm_mode"
MODE_CHOICES = (AUTO_MODE, PLAN_MODE)
# A session's mode is forgotten after the MCP SDK's session idle time (30 minutes) without a plan.
MODE_IDLE_SECONDS = 1800.0


def mode_offer_text(token: str) -> str:
    return (
        "No plan yet: ask the user one question for this session, then call hub__plan again with the same task, "
        f"{MODE_ARG} set to their answer, and {CONFIRM_ARG}: {token}.\n"
        f"- {AUTO_MODE}: plan automatically from now on: the playbook that matches the task (or the one you pass) and the "
        "client profile's default models; ask again only when no single playbook fits.\n"
        f"- {PLAN_MODE}: confirm the playbook and the models before every plan."
    )


class SessionModes:
    """The mode each session chose, keyed by `core.clients.session_key`; forgotten after `idle_seconds` without a
    plan, because a stateless client never says that its session ended."""

    def __init__(self, idle_seconds: float = MODE_IDLE_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self._modes: dict[str | None, tuple[str, float]] = {}
        self._idle = idle_seconds
        self._clock = clock

    def get(self, key: str | None) -> str | None:
        now = self._clock()
        held = self._modes.get(key)
        if held is None or now - held[1] > self._idle:
            self._modes.pop(key, None)
            return None
        self._modes[key] = (held[0], now)
        return held[0]

    def set(self, key: str | None, mode: str) -> None:
        now = self._clock()
        self._modes = {k: v for k, v in self._modes.items() if now - v[1] <= self._idle}
        self._modes[key] = (mode, now)
