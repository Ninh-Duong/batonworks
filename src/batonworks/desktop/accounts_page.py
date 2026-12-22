"""The Accounts tab: each AI agent's profiles, the profile VS Code and new terminals use, and a switch.

A profile is a signed-in agent folder in the user's home (accounts.py). The page only reports choices through
callbacks; StatusWindow runs the switch off the Qt thread and passes the states back through `sync`. Only profile
names are shown, never a path.
"""
from __future__ import annotations

from collections.abc import Callable, Collection

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import ComboBox, FluentIcon

from . import accounts, theme
from .i18n import Translator
from .widgets import Page, button, icon_button, label, set_props, set_switch

# The outcome of the last switch: a tone (`ok`, `error`), a locale key, and its values.
Feedback = tuple[str, str, tuple[tuple[str, str], ...]]


def _shown(name: str | None, t: Translator, *, missing_key: str) -> str:
    if name is None:
        return t(missing_key)
    return t("desktop.accounts.other") if name == accounts.OTHER else name


def active_text(state: accounts.AgentState, t: Translator) -> str:
    """`VS Code: acc2 · Terminal: default`, with a note when the two differ."""
    parts = []
    if state.agent.vscode_key is not None:
        missing = "desktop.accounts.unreadable" if state.vscode_error else "desktop.accounts.unavailable"
        parts.append(t("desktop.accounts.active.vscode", name=_shown(state.vscode, t, missing_key=missing)))
    parts.append(t("desktop.accounts.active.terminal",
                   name=_shown(state.terminal, t, missing_key="desktop.accounts.unavailable")))
    text = " · ".join(parts)
    if state.vscode is not None and state.terminal is not None and state.vscode != state.terminal:
        text += " " + t("desktop.accounts.mismatch")
    return text


def active_profile(state: accounts.AgentState) -> str | None:
    """The profile the agent uses now: VS Code's when it names a found profile, else the terminal's."""
    names = {profile.name for profile in state.profiles}
    return next((name for name in (state.vscode, state.terminal) if name in names), None)


class AgentSection(QWidget):
    """One agent: its title, a list of its profiles with a Switch button, and the profile each target uses."""

    def __init__(self, agent: accounts.Agent, on_switch: Callable[[str, str], None]) -> None:
        super().__init__()
        self.agent = agent
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_XS, 0, 0)
        layout.setSpacing(theme.SPACE_XS)
        self.title = label(agent.title)
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_XS)
        self.profiles = ComboBox(self)
        self.switch_button = button(lambda: on_switch(agent.id, self.profiles.currentText()))
        row.addWidget(self.profiles, 1)
        row.addWidget(self.switch_button)
        self.active = label(role="caption", wrap=True)
        layout.addWidget(self.title)
        layout.addLayout(row)
        layout.addWidget(self.active)

    def show_state(self, state: accounts.AgentState, enabled: bool, t: Translator) -> None:
        names = [profile.name for profile in state.profiles]
        with QSignalBlocker(self.profiles):
            if names != [self.profiles.itemText(index) for index in range(self.profiles.count())]:
                self.profiles.clear()
                self.profiles.addItems(names)
            current = active_profile(state)
            if current is not None:
                self.profiles.setCurrentText(current)
        self.switch_button.setText(t("desktop.accounts.switch"))
        self.switch_button.setEnabled(enabled)
        self.active.setText(active_text(state, t))


class AccountsPage(Page):
    """The two targets (VS Code, Terminal), a refresh button, one section per agent, and the outcome of the last switch."""

    def __init__(
        self,
        *,
        on_switch: Callable[[str, str], None],
        on_target: Callable[[str, bool], None],
        on_refresh: Callable[[], None],
    ) -> None:
        super().__init__()
        self.on_switch = on_switch
        header = QHBoxLayout()
        self.intro = label(role="caption", wrap=True)
        self.refresh_button = icon_button(FluentIcon.SYNC, on_refresh)
        header.addWidget(self.intro, 1)
        header.addWidget(self.refresh_button)
        self.content.addLayout(header)
        self.target_labels, self.target_switches = {}, {}
        for target in accounts.TARGETS:
            caption, switch = self.switch_row(lambda value, chosen=target: on_target(chosen, value))
            self.target_labels[target], self.target_switches[target] = caption, switch
        self.sections_layout = QVBoxLayout()
        self.sections_layout.setSpacing(theme.SPACE_XS)
        self.content.addLayout(self.sections_layout)
        self.note = label(role="caption", wrap=True)
        self.content.addWidget(self.note)
        self.sections: dict[str, AgentSection] = {}
        self.t: Translator | None = None
        self._last: tuple = (None, frozenset(accounts.TARGETS), False, None)

    def retranslate(self, t: Translator) -> None:
        self.t = t
        self.intro.setText(t("desktop.accounts.intro"))
        for target in accounts.TARGETS:
            self.target_labels[target].setText(t(f"desktop.accounts.target.{target}"))
        for switch in self.target_switches.values():
            switch.setOnText(t("desktop.settings.on"))
            switch.setOffText(t("desktop.settings.off"))
        self.refresh_button.setToolTip(t("desktop.accounts.refresh"))
        self.refresh_button.setAccessibleName(t("desktop.accounts.refresh"))
        self.sync(*self._last)

    def sync(
        self,
        states: tuple[accounts.AgentState, ...] | None,
        targets: Collection[str],
        busy: bool,
        feedback: Feedback | None,
    ) -> None:
        """Show the states and choices without reporting them back as new changes."""
        self._last = (states, frozenset(targets), busy, feedback)
        for target, switch in self.target_switches.items():
            set_switch(switch, target in targets, True)
        ids = tuple(state.agent.id for state in states or ())
        if ids != tuple(self.sections):
            self._rebuild(states or ())
        if self.t is None:
            return
        for state in states or ():
            self.sections[state.agent.id].show_state(state, not busy and bool(targets), self.t)
        self._show_note(states, targets, feedback)

    def _show_note(self, states: tuple | None, targets: Collection[str], feedback: Feedback | None) -> None:
        if feedback is not None:
            tone, key, values = feedback
            role, text = ("error" if tone == "error" else "caption"), self.t(key, **dict(values))
        elif states is None:
            role, text = "caption", self.t("desktop.settings.loading")
        elif not states:
            role, text = "caption", self.t("desktop.accounts.empty")
        elif not targets:
            role, text = "caption", self.t("desktop.accounts.noTargets")
        else:
            role, text = "caption", ""
        self.note.setText(text)
        self.note.setVisible(bool(text))
        set_props(self.note, role=role)

    def _rebuild(self, states: tuple[accounts.AgentState, ...]) -> None:
        for section in self.sections.values():
            section.setParent(None)
            section.deleteLater()
        self.sections = {}
        for state in states:
            section = AgentSection(state.agent, self.on_switch)
            self.sections_layout.addWidget(section)
            self.sections[state.agent.id] = section

