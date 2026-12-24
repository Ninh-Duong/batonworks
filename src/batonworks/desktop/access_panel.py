"""The access switches of one child MCP on the MCPs page: a row per group, a switch per environment.

Groups, environments and values all come from the Hub, which reads them from what the child declares; this module only
knows their names. A group without environments has one switch; one the child does not support has none.
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QWidget
from qfluentwidgets import SwitchButton

from . import theme
from .hub_api import AccessGroup
from .i18n import Translator
from .widgets import label, set_switch

ENVS = ("dev", "stg", "prod")
ALL_ENVS = "all"  # the switch key of a group without environments
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
_CENTER = Qt.AlignmentFlag.AlignCenter


class AccessPanel(QWidget):
    """Rebuilt only when the groups change. `on_change` gets the group, the environment (or `all`) and the new value."""

    def __init__(self, server_id: str, on_change: Callable[[str, str, bool], None]) -> None:
        super().__init__()
        self.server_id, self.on_change = server_id, on_change
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(theme.SPACE_L, 0, 0, theme.SPACE_S)
        self.grid.setHorizontalSpacing(theme.SPACE_S)
        self.grid.setVerticalSpacing(theme.SPACE_XS)
        self.grid.setColumnStretch(0, 1)
        self.shape: object = ()
        self.switches: dict[tuple[str, str], SwitchButton] = {}
        self.captions: dict[str, QWidget] = {}
        self.unsupported: list[QWidget] = []
        self.hint: QWidget | None = None

    def sync(self, groups: tuple[AccessGroup, ...] | None, editable: bool, t: Translator) -> None:
        shape = None if groups is None else tuple((item.group, tuple(item.switches or ())) for item in groups)
        if shape != self.shape:
            self._rebuild(groups)
            self.shape = shape
        for item in groups or ():
            for env, value in (item.switches or {}).items():
                set_switch(self.switches[item.group, env], value, editable)
        self._apply_texts(t)

    def _rebuild(self, groups: tuple[AccessGroup, ...] | None) -> None:
        while self.grid.count():
            widget = self.grid.takeAt(0).widget()
            widget.setParent(None)
            widget.deleteLater()
        self.switches, self.captions, self.unsupported, self.hint = {}, {}, [], None
        if groups is None:
            self.hint = label(role="caption", wrap=True)
            self.grid.addWidget(self.hint, 0, 0, 1, len(ENVS) + 1)
            return
        if any(env in (item.switches or ()) for item in groups for env in ENVS):
            for column, env in enumerate(ENVS, 1):
                self.grid.addWidget(label(env.upper(), role="caption"), 0, column, _CENTER)
        for row, item in enumerate(groups, 1):
            self.captions[item.group] = label(role="caption")
            self.grid.addWidget(self.captions[item.group], row, 0)
            if item.switches is None:
                self.unsupported.append(label(role="caption"))
                self.grid.addWidget(self.unsupported[-1], row, 1, 1, len(ENVS), _RIGHT)
            for env in item.switches or ():
                column = len(ENVS) if env == ALL_ENVS else ENVS.index(env) + 1
                self.grid.addWidget(self._switch(item.group, env), row, column, _CENTER)

    def _switch(self, group: str, env: str) -> SwitchButton:
        switch = SwitchButton(self)
        switch.setOnText("")  # the column and the row already say what it is
        switch.setOffText("")
        switch.setSpacing(0)
        switch.setCursor(Qt.CursorShape.PointingHandCursor)
        switch.checkedChanged.connect(lambda value: self.on_change(group, env, value))
        self.switches[group, env] = switch
        return switch

    def _apply_texts(self, t: Translator) -> None:
        for group, caption in self.captions.items():
            caption.setText(t(f"desktop.settings.access.{group}"))
        for (group, env), switch in self.switches.items():
            where = "" if env == ALL_ENVS else f" {env.upper()}"
            name = f"{self.server_id}: {t(f'desktop.settings.access.{group}')}{where}"
            switch.setToolTip(name)
            switch.setAccessibleName(name)
            switch.indicator.setAccessibleName(name)  # the part that takes the keyboard focus
        for note in self.unsupported:
            note.setText(t("desktop.settings.access.unsupported"))
        if self.hint is not None:
            self.hint.setText(t("desktop.settings.access.notConnected"))
