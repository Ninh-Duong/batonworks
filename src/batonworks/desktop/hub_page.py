"""The Hub and MCPs pages of the Settings card.

Hub: start, restart, or stop the service; track AI clients (the saved activity-UI mode); the Hub's
sign-in task and the app's own sign-in entry. MCPs: each child on or off, and what it may do. The Hub keeps these settings
and changes them through its API, so they show only while it runs. A child switch and an access
switch apply at once; tracking and BitNet apply at the next Hub start, so the Settings card then offers a restart. Secrets (API keys, child credentials) are never shown here.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QVBoxLayout
from qfluentwidgets import FluentIcon, SwitchButton

from . import theme
from .access_panel import AccessPanel
from .hub_api import HubSettings
from .i18n import Translator
from .status import BitnetInfo
from .widgets import ConfirmButton, Page, Spinner, button, icon_button, label, set_switch, tone_pixmap


def _switch_texts(switches: Iterable[SwitchButton], t: Translator) -> None:
    """A switch's own On and Off words (switch_row has no translator)."""
    for switch in switches:
        switch.setOnText(t("desktop.settings.on"))
        switch.setOffText(t("desktop.settings.off"))


class HubPage(Page):
    def __init__(
        self,
        *,
        on_start: Callable[[], None],
        on_restart: Callable[[], None],
        on_stop: Callable[[], None],
        on_tracking: Callable[[bool], None],
        on_autostart: Callable[[str, bool], None],
        on_bitnet: Callable[[bool], None] | None = None,
        on_install_bitnet: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._build_control(on_start, on_restart, on_stop)
        self.content.addSpacing(theme.SPACE_XS)
        self.tracking_label, self.tracking_switch = self.switch_row(on_tracking)
        self.tracking_hint = label(role="caption", wrap=True)
        self.content.addWidget(self.tracking_hint)
        self.content.addSpacing(theme.SPACE_XS)
        self.bitnet_label, self.bitnet_switch = self.switch_row(on_bitnet or (lambda _: None))
        self.bitnet_hint = label(role="caption", wrap=True)
        self.content.addWidget(self.bitnet_hint)
        self._build_bitnet_status(on_install_bitnet or (lambda: None), on_restart)
        self.content.addSpacing(theme.SPACE_XS)
        self.autostart_switches: dict[str, SwitchButton] = {}
        self.autostart_labels = {}
        for target in ("hub", "app"):
            caption, switch = self.switch_row(lambda value, chosen=target: on_autostart(chosen, value))
            self.autostart_labels[target], self.autostart_switches[target] = caption, switch
        self.app_hint = label(role="caption", wrap=True)
        self.content.addWidget(self.app_hint)
        self.loading = label(role="caption")
        self.needs_hub = label(role="caption", wrap=True)
        self.content.addWidget(self.loading)
        self.content.addWidget(self.needs_hub)
        self._bitnet_state: str | None = None
        self._bitnet: BitnetInfo | None = None
        self._bitnet_saved: bool | None = None
        self._t: Translator | None = None

    def _build_control(self, on_start: Callable[[], None], on_restart: Callable[[], None], on_stop: Callable[[], None]) -> None:
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_XS)
        self.control_label = label(role="caption")
        self.start_button = button(on_start)
        self.restart_button, self.stop_button = ConfirmButton(on_restart), ConfirmButton(on_stop)
        row.addWidget(self.control_label)
        row.addStretch(1)
        for widget in (self.start_button, self.restart_button, self.stop_button):
            row.addWidget(widget)
        self.content.addLayout(row)

    def _build_bitnet_status(self, on_install: Callable[[], None], on_restart: Callable[[], None]) -> None:
        """A tone icon (turning while it installs), what BitNet is doing, and the one action it needs now."""
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_S)
        self.bitnet_glyph = QLabel()
        self.bitnet_glyph.setFixedWidth(theme.GLYPH_COLUMN_WIDTH)
        self.bitnet_spinner = Spinner(self.bitnet_glyph)
        self.bitnet_status = label(role="caption", wrap=True)
        self.bitnet_action = button(self._bitnet_pressed)
        self._actions = {"install": on_install, "restart": on_restart}
        self.bitnet_action_kind: str | None = None
        row.addWidget(self.bitnet_glyph)
        row.addWidget(self.bitnet_status, 1)
        row.addWidget(self.bitnet_action)
        self.content.addLayout(row)

    def _bitnet_pressed(self) -> None:
        action = self._actions.get(self.bitnet_action_kind or "")
        if action is not None:
            self.bitnet_action.setEnabled(False)  # one click; the next status read enables it again
            action()

    def _bitnet_view(self) -> tuple[str, str, str | None]:
        """(tone, text key or text, action) for the BitNet line; action is install, retry, restart, or None."""
        info, t = self._bitnet, self._t
        if info is None:
            state = self._bitnet_state or "off"
            return "off", t(f"desktop.bitnet.state.{state}"), None
        if info.installing:
            percent = info.progress if info.progress is not None else 0
            return "wait", t(f"desktop.bitnet.step.{info.step or 'prepare'}", percent=percent), None
        if not info.installed:
            if info.error:
                return "error", t(f"desktop.bitnet.error.{info.error}"), "retry"
            return "off", t("desktop.bitnet.state.not_installed"), "install"
        if info.restart_needed and self._bitnet_saved:
            return "wait", t("desktop.bitnet.restartToConnect"), "restart"
        return info.tone, t(f"desktop.bitnet.state.{info.state if info.enabled else 'off'}"), None

    def _update_bitnet_status_text(self) -> None:
        if self._t is None:
            return
        tone, text, action = self._bitnet_view()
        installing = self._bitnet is not None and self._bitnet.installing
        if installing:
            self.bitnet_spinner.start()
        else:
            self.bitnet_spinner.stop()
            self.bitnet_glyph.setPixmap(tone_pixmap(tone))
        self.bitnet_status.setText(text)
        self.bitnet_action_kind = "install" if action == "retry" else action
        labels = {"install": "desktop.bitnet.install", "retry": "desktop.bitnet.retry", "restart": "desktop.bitnet.restart"}
        self.bitnet_action.setVisible(action is not None)
        self.bitnet_action.setEnabled(action is not None)
        if action is not None:
            self.bitnet_action.setText(self._t(labels[action]))

    def retranslate(self, t: Translator) -> None:
        self._t = t
        self.control_label.setText(t("desktop.settings.hub.control"))
        self.start_button.setText(t("desktop.settings.hub.start"))
        self.restart_button.set_texts(t("desktop.settings.hub.restart"), t("desktop.settings.confirm"))
        self.stop_button.set_texts(t("desktop.settings.hub.stop"), t("desktop.settings.confirm"))
        self.tracking_label.setText(t("desktop.settings.hub.tracking"))
        self.tracking_hint.setText(t("desktop.settings.hub.trackingHint"))
        self.bitnet_label.setText(t("desktop.settings.hub.bitnet"))
        self.bitnet_hint.setText(t("desktop.settings.hub.bitnetHint"))
        self._update_bitnet_status_text()
        self.autostart_labels["hub"].setText(t("desktop.settings.hub.autostartHub"))
        self.autostart_labels["app"].setText(t("desktop.settings.hub.autostartApp"))
        self.app_hint.setText(t("desktop.settings.hub.autostartAppSource"))
        self.loading.setText(t("desktop.settings.loading"))
        self.needs_hub.setText(t("desktop.settings.needsHub"))
        _switch_texts((self.tracking_switch, self.bitnet_switch, *self.autostart_switches.values()), t)

    def sync(
        self,
        hub: str | None,
        settings: HubSettings | None,
        autostart: dict[str, bool | None] | None,
        bitnet_state: str | None = None,
        bitnet_info: BitnetInfo | None = None,
    ) -> None:
        """Enable what can run in this Hub state and show the saved choices (unknown ones stay disabled)."""
        self.start_button.setEnabled(hub == "stopped")
        self.restart_button.setEnabled(hub == "running")
        self.stop_button.setEnabled(hub == "running")
        tracking = settings.activity_ui if settings is not None else None
        editable = bool(settings and settings.editable)
        set_switch(self.tracking_switch, tracking, editable)
        bitnet = settings.bitnet if settings is not None else None
        set_switch(self.bitnet_switch, bitnet, editable)
        self._sync_bitnet(hub == "running", bitnet, bitnet_state, bitnet_info)
        for target, switch in self.autostart_switches.items():
            set_switch(switch, autostart.get(target) if autostart else None, True)
        running = hub == "running"
        # Running from source there is no installed app to open at sign-in.
        self.app_hint.setVisible(autostart is not None and autostart.get("app") is None)
        self.loading.setVisible(autostart is None or (running and settings is None))
        self.needs_hub.setVisible(hub is not None and not running)

    def _sync_bitnet(self, running: bool, saved: bool | None, state: str | None, info: BitnetInfo | None) -> None:
        """The On/Off switch shows once BitNet is installed (or the Hub is too old to say)."""
        self._bitnet_saved, self._bitnet_state = saved, state
        self._bitnet = info if running else None
        switch_visible = self._bitnet is None or self._bitnet.installed
        self.bitnet_label.setVisible(switch_visible)
        self.bitnet_switch.setVisible(switch_visible)
        self._update_bitnet_status_text()


class ChildrenPage(Page):
    """One On/Off row per child MCP, which opens its access switches; rows are rebuilt only when the set of children changes."""

    def __init__(self, *, on_toggle: Callable[[str, bool], None], on_access: Callable[[str, str, str, bool], None]) -> None:
        super().__init__()
        self.on_toggle, self.on_access = on_toggle, on_access
        self.t: Translator | None = None
        self.rows = QVBoxLayout()
        self.rows.setSpacing(theme.SPACE_XS)
        self.content.addLayout(self.rows)
        self.note = label(role="caption", wrap=True)
        self.content.addWidget(self.note)
        self.switches: dict[str, tuple[SwitchButton, QLabel]] = {}
        self.panels: dict[str, tuple[QToolButton, AccessPanel]] = {}
        self.settings: HubSettings | None = None
        self.running = True

    def retranslate(self, t: Translator) -> None:
        self.t = t
        self._apply_texts()

    def sync(self, settings: HubSettings | None, running: bool = True) -> None:
        self.settings, self.running = settings, running
        ids = tuple(switch.server_id for switch in settings.servers) if settings else ()
        if ids != tuple(self.switches):
            self._rebuild(ids)
        for switch in settings.servers if settings else ():
            toggle, reason = self.switches[switch.server_id]
            set_switch(toggle, switch.enabled, settings.editable)
            reason.setVisible(switch.reason is not None)
        self._apply_texts()

    def _rebuild(self, ids: tuple[str, ...]) -> None:
        while self.rows.count():
            widget = self.rows.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.switches, self.panels = {}, {}
        for server_id in ids:
            row = Page()
            line = QHBoxLayout()
            line.setSpacing(theme.SPACE_XS)
            opener = icon_button(FluentIcon.CHEVRON_RIGHT_MED, lambda chosen=server_id: self.toggle_panel(chosen))
            toggle = SwitchButton(self)
            toggle.setCursor(Qt.CursorShape.PointingHandCursor)
            toggle.checkedChanged.connect(lambda value, chosen=server_id: self.on_toggle(chosen, value))
            line.addWidget(opener)
            line.addWidget(label(server_id, role="caption"))
            line.addStretch(1)
            line.addWidget(toggle)
            row.content.addLayout(line)
            reason = label(role="caption", wrap=True)
            row.content.addWidget(reason)
            panel = AccessPanel(server_id, partial(self.on_access, server_id))
            panel.hide()
            row.content.addWidget(panel)
            self.panels[server_id] = (opener, panel)
            self.rows.addWidget(row)
            self.switches[server_id] = (toggle, reason)

    def toggle_panel(self, server_id: str) -> None:
        """Open or close what the child may do."""
        panel = self.panels[server_id][1]
        panel.setVisible(panel.isHidden())
        self._apply_texts()

    def _apply_panels(self) -> None:
        for switch in self.settings.servers if self.settings else ():
            opener, panel = self.panels[switch.server_id]
            panel.sync(switch.access, self.settings.editable, self.t)
            opener.setIcon(FluentIcon.CHEVRON_RIGHT_MED if panel.isHidden() else FluentIcon.CHEVRON_DOWN_MED)
            text = self.t("desktop.settings.access.show" if panel.isHidden() else "desktop.settings.access.hide",
                          server=switch.server_id)
            opener.setToolTip(text)
            opener.setAccessibleName(text)

    def _apply_texts(self) -> None:
        if self.t is None:
            return
        self._apply_panels()
        for toggle, reason in self.switches.values():
            toggle.setOnText(self.t("desktop.settings.on"))
            toggle.setOffText(self.t("desktop.settings.off"))
            reason.setText(self.t("desktop.settings.mcps.credentials"))
        if not self.running:
            note = "desktop.settings.needsHub"
        elif self.settings is None:
            note = "desktop.settings.loading"
        elif not self.settings.servers:
            note = "desktop.settings.mcps.empty"
        else:
            note = None if self.settings.editable else "desktop.settings.mcps.readOnly"
        self.note.setText(self.t(note) if note else "")
        self.note.setVisible(note is not None)
