"""`python -m batonworks.desktop --screenshot DIR`: render sample states and save one PNG each for UI review.

The window shows fixed sample data (never the live Hub), so a review never stops or restarts anything.
On Windows the capture reads the screen as DWM composes it, so the PNGs include the real backdrop
blur; elsewhere the window renders itself (`QWidget.grab`), without a backdrop.
"""
from __future__ import annotations

import ctypes
import itertools
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from collections.abc import Callable
from dataclasses import replace

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from . import accounts, chat_agents, theme, win32
from .chat_agents import ChatAgent, Limit, Model
from .chat_store import Conversation, Message
from .hub_api import AccessGroup, HubSettings, ServerSwitch, WriteRequest
from .status import ChildRow, HubSnapshot
from .update import Release
from .usage import UsageBoard

SETTLE_SECONDS = 0.6
# The window sizes to review: one per layout, the narrow one at the smallest width.
SIZES = {"narrow": (theme.MINIMUM_SIZE[0], 720), "medium": (760, 680), "wide": theme.FIRST_SIZE}
_SAMPLE_TIME = datetime(2026, 10, 31, 9, 30, 0)
_SAMPLE_CHILDREN = (
    ChildRow("mcp-server-logs", "connected", "ok"),
    ChildRow("mcp-jira-sync", "connected", "ok"),
    ChildRow("mcp-pr-companion", "reconnecting", "wait"),
    ChildRow("mcp-read-source", "disabled", "off"),
)
_HEALTHY_CHILDREN = (
    ChildRow("mcp-server-logs", "connected", "ok"),
    ChildRow("mcp-jira-sync", "connected", "ok"),
    ChildRow("mcp-pr-companion", "credentials required", "error"),
    ChildRow("mcp-read-source", "disabled", "off"),
)
# The running version the samples report (the app's own version), and a release newer than it.
SAMPLE_CURRENT = "0.5.0"
SAMPLE_RELEASE = Release((0, 5, 1), "https://example.com/setup.exe", "https://example.com/setup.exe.sha256",
                         "https://example.com/releases")
SAMPLES = {
    "running": HubSnapshot(hub="running", children=_SAMPLE_CHILDREN, checked_at=_SAMPLE_TIME),
    "ui": HubSnapshot(hub="running", activity_ui=True, children=_SAMPLE_CHILDREN,
                      clients=("Codex ×2", "Antigravity"), client_names=("Codex", "Antigravity"),
                      recent=("claude-code",), checked_at=_SAMPLE_TIME),
    "starting": HubSnapshot(hub="starting", checked_at=_SAMPLE_TIME),
    "stopped": HubSnapshot(hub="stopped", checked_at=_SAMPLE_TIME),
    "not_installed": HubSnapshot(hub="not_installed", checked_at=_SAMPLE_TIME),
    "unauthorized": HubSnapshot(hub="unauthorized", checked_at=_SAMPLE_TIME),
    # A newer desktop app version is available.
    "update": HubSnapshot(hub="running", children=_HEALTHY_CHILDREN, checked_at=_SAMPLE_TIME),
}
UPDATE_STATES = ("update",)
# The settings states show the running sample with one Settings tab open.
SETTINGS_TABS = {"settings": "appearance", "settings-hub": "hub", "settings-mcps": "mcps", "settings-config": "config"}
# `compact` shows the `ui` sample as the pinned mini bar.
# `accounts` shows the running sample with the Accounts card open.
# `chat` shows an answer, `chat-busy` the agent at work, `chat-approval` a write that waits for the user, and `chat-new`
# the page before a question.
CHAT_STATES = ("chat", "chat-busy", "chat-approval", "chat-new")
STATES = (*SAMPLES, *SETTINGS_TABS, "accounts", *CHAT_STATES, "compact")
_ON = {"dev": True, "stg": True, "prod": True}
_LOGS_ACCESS = (AccessGroup("read", {**_ON, "prod": False}), AccessGroup("export", _ON), AccessGroup("execute", None))
_JIRA_ACCESS = (AccessGroup("read", {"all": True}), AccessGroup("sync", {"all": True}))
SAMPLE_HUB_SETTINGS = HubSettings(
    activity_ui=False,
    servers=(
        ServerSwitch("mcp-server-logs", True, missing=("openobserve.dev.token",), requirements="declared",
                     config_file_exists=True, access=_LOGS_ACCESS),
        ServerSwitch("mcp-jira-sync", True, access=_JIRA_ACCESS), ServerSwitch("mcp-read-source", False),
        ServerSwitch("mcp-pr-companion", True, "credentials required", missing=("bitbucket.api_token",),
                     requirements="declared", config_file_exists=True),
    ),
    editable=True,
)
SAMPLE_AUTOSTART = {"hub": True, "app": True}


def sample_usage(now: datetime) -> UsageBoard:
    """Two clients on the logs child right now, and claude-code on Jira a moment ago (the `ui` sample)."""
    board = UsageBoard()
    for call_id, client in ((1, "Codex"), (2, "Antigravity")):
        board.apply_event({"server_id": "mcp-server-logs", "call_id": call_id, "state": "started",
                           "client": client, "tool": "query_logs"}, now)
    board.apply_event({"server_id": "mcp-jira-sync", "call_id": 3, "state": "succeeded", "client": "claude-code",
                       "tool": "jira_read_ticket", "at": (now - timedelta(seconds=20)).isoformat()}, now)
    return board


class SampleSettings:
    """Fixed Hub settings for screenshots; changes are ignored, so hub.json is never written."""

    def read_settings(self) -> HubSettings:
        return SAMPLE_HUB_SETTINGS

    def set_activity_ui(self, _enabled: bool) -> None:
        return None

    def set_server_enabled(self, _server_id: str, _enabled: bool) -> None:
        return None

    def set_access(self, _server_id: str, _group: str, _env: str, _enabled: bool) -> None:
        return None


def _sample_profiles(agent: accounts.Agent, *folders: str) -> tuple[accounts.Profile, ...]:
    return tuple(accounts.Profile(accounts.profile_name(agent, folder), Path("sample") / folder) for folder in folders)


SAMPLE_ACCOUNTS = (
    accounts.AgentState(accounts.CLAUDE, _sample_profiles(accounts.CLAUDE, ".claude", ".claude-acc2"), "acc2", "default"),
    accounts.AgentState(accounts.CODEX, _sample_profiles(accounts.CODEX, ".codex", ".codex-work"), None, "work"),
)


class SampleAccounts:
    """Fixed agent profiles for screenshots; a switch changes nothing on the machine."""

    def read_states(self) -> tuple[accounts.AgentState, ...]:
        return SAMPLE_ACCOUNTS

    def switch(self, agent_id: str, name: str, _targets: object) -> accounts.SwitchResult:
        return accounts.SwitchResult(agent_id, name, SAMPLE_ACCOUNTS, ())


SAMPLE_WRITE = WriteRequest("sample", "jira__sync_ticket", "mcp-jira-sync", {"issue_key": "ABC-123", "env": "dev"})
_SAMPLE_ANSWER = """**14 columns.** The first ones are:

| Column | Type |
|---|---|
| `order_id` | int |
| `status` | varchar(20) |

To list the open orders:

```sql
SELECT order_id, status FROM dbo.Orders WHERE status <> 'closed' ORDER BY order_id
```

- Source: `sql__describe_table`, dev."""
_SAMPLE_TOOLS = ["hub__plan (dev)", "sql__describe_table (dev)", "sql__describe_table (dev)"]
_SAMPLE_CHATS = tuple(
    Conversation("claude:default", "sonnet", "low", input_tokens=31200, output_tokens=214, id=f"sample-{index}",
                 messages=[Message("user", question), Message("agent", _SAMPLE_ANSWER, _SAMPLE_TOOLS, "31.2k in · 214 out · 12 s")])
    for index, question in enumerate(("How many columns does the orders table have in dev?", "Which service writes to the orders table?",
                                      "Summarize ABC-123", "Why did the export fail last night?"))
)


class SampleChat:
    """Fixed agents and a few chats for screenshots; it starts no program and saves nothing."""

    def agents(self) -> tuple[ChatAgent, ...]:
        return (ChatAgent(chat_agents.CLAUDE, "Claude Code", Path("sample")), ChatAgent(chat_agents.CODEX, "Codex", Path("sample")))

    def models(self, _agent: ChatAgent) -> tuple[Model, ...]:
        return (Model("sonnet", "Sonnet", ("low", "medium", "high")),)

    @property
    def store(self) -> SampleChat:
        return self

    def load_all(self) -> list[Conversation]:
        return list(_SAMPLE_CHATS)


def _show_chat(window: Any, state: str) -> None:
    window.show_page("chat")
    window.process_results()
    window.chat_limits["claude:default"] = (Limit(300, 0.32), Limit(10080, 0.12))
    chat = _SAMPLE_CHATS[0]
    if state == "chat-new":
        chat = Conversation(chat.agent, chat.model, chat.effort)
    elif state == "chat-busy":
        chat = replace(chat, id=state, messages=[chat.messages[0], Message("agent", "", _SAMPLE_TOOLS[:2])])
    window.open_conversation(chat)
    window.chat_approvals = (SAMPLE_WRITE,) if state == "chat-approval" else ()
    window._show_chat(busy=state == "chat-busy", activity=_SAMPLE_TOOLS[1])


def window_image(window: Any, screen_capture: bool | None = None) -> QImage:
    """The window as shown on screen (Windows, with the blur), or as it renders itself elsewhere."""
    if screen_capture is None:
        screen_capture = hasattr(ctypes, "WinDLL")
    if not screen_capture:
        return window.grab().toImage()
    width, height, pixels = win32.capture_screen(win32.window_rect(int(window.winId())))
    return QImage(pixels, width, height, width * 4, QImage.Format.Format_RGB32).copy()


def save_window_png(window: Any, path: Path) -> None:
    if not window_image(window).save(str(path), "PNG"):
        raise OSError(f"could not write {path.name}")


def _settle(_window: Any) -> None:
    """Let Qt lay out and paint, and DWM compose the backdrop, before the capture. Nested layouts take several rounds."""
    deadline = time.monotonic() + SETTLE_SECONDS
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


def _show_settings(window: Any, tab: str | None) -> None:
    if tab is None:
        window.show_page("overview")
        return
    window.show_tab(tab)
    window.process_results()
    if tab == "mcps":  # the review shows the access switches too
        for opener, panel in window.mcps_page.panels.values():
            if panel.isHidden():
                opener.click()


def capture_all(
    window: Any,
    directory: Path,
    states: list[str],
    languages: list[str],
    themes: list[str],
    sizes: list[str],
    *,
    capture: Callable[[Any, Path], None] = save_window_png,
    settle: Callable[[Any], None] = _settle,
) -> list[Path]:
    """Save `<state>-<language>-<theme>-<size>.png` for every combination; returns the paths written."""
    directory.mkdir(parents=True, exist_ok=True)
    window.show_for_capture()
    window.load_accounts()  # the mini bar shows the sample profile; the window is never started
    window.process_results()
    saved: list[Path] = []
    for size, theme_name in itertools.product(sizes, themes):
        window.set_compact(False)  # the mini bar cannot be resized
        window.resize(*SIZES[size])
        window.set_theme(theme_name)
        for language in languages:
            window.set_language(language)
            for state in states:
                window.set_compact(state == "compact")
                window.apply(SAMPLES["ui"] if state == "compact" else SAMPLES.get(state, SAMPLES["running"]))
                window.preview_usage(sample_usage(window.now()) if state in ("ui", "compact") else UsageBoard())
                window.preview_update(SAMPLE_RELEASE if state in UPDATE_STATES else None)
                _show_settings(window, SETTINGS_TABS.get(state))
                if state == "accounts":
                    window.show_page("accounts")
                elif state in CHAT_STATES:
                    _show_chat(window, state)
                settle(window)
                path = directory / f"{state}-{language}-{theme_name}-{size}.png"
                capture(window, path)
                saved.append(path)
    return saved
