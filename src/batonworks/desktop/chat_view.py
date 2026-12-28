"""What the Chat page shows, and what the user can do on it. No Qt: the page and its parts draw it, the controller fills it."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from .chat_agents import ChatAgent, Limit, Model
from .chat_runner import Usage
from .chat_store import Conversation
from .hub_api import WriteRequest
from .i18n import Translator


@dataclass(frozen=True)
class ChatView:
    """Everything the page shows but the messages."""

    agents: tuple[ChatAgent, ...] | None = None  # None while they are being found
    agent: str = ""  # ChatAgent.key
    begun: bool = False  # the chat has messages, so there is something to delete
    models: tuple[Model, ...] | None = None  # None while they are being read
    model: str = ""
    effort: str = ""
    auto: bool = True
    limits: tuple[Limit, ...] | None = None
    used: Usage = Usage()
    hub_running: bool = False
    busy: bool = False
    activity: str = ""  # the tool called last
    approval: WriteRequest | None = None
    notice: str = ""  # a locale key
    hotkey_taken: bool = False

    @property
    def ready(self) -> bool:
        return self.hub_running and not self.busy and bool(self.models) and bool(self.model)


@dataclass(frozen=True)
class ChatActions:
    """What the user can do on the page."""

    choose: Callable[..., None]  # agent=, model=, effort=, or auto=
    send: Callable[[str], bool]  # False: not sent, so the text stays in the box
    stop: Callable[[], None]
    new: Callable[[], None]
    history: Callable[[], list[Conversation]]
    open: Callable[[Conversation], None]
    delete: Callable[[], None]
    clear: Callable[[], None]
    decide: Callable[[WriteRequest, bool], None]


def short_count(value: int) -> str:
    return f"{value / 1000:.1f}k" if value >= 1000 else str(value)


def window_name(minutes: int | None) -> str:
    if minutes is None:
        return ""
    return f"{minutes // 1440}d " if minutes % 1440 == 0 else f"{round(minutes / 60)}h "


def limits_text(limits: tuple[Limit, ...] | None, t: Translator) -> tuple[str, str]:
    """`5h 32% · 7d 12%` and when each resets; only what the agent itself reports."""
    if not limits:
        return t("desktop.chat.limits.none"), t("desktop.chat.limits.noneTip")
    shown = " · ".join(f"{window_name(limit.minutes)}{limit.used:.0%}" for limit in limits)
    resets = [t("desktop.chat.limits.reset", window=window_name(limit.minutes).strip(),
                time=datetime.fromtimestamp(limit.resets_at).strftime("%d/%m %H:%M"))
              for limit in limits if limit.resets_at is not None]
    return t("desktop.chat.limits.used", limits=shown), "\n".join(resets)
