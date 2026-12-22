"""AI agent accounts in the status window: the Accounts card, a switch, the remembered targets, and the mini bar button.

The store (accounts.AccountStore) touches only the user's machine, never the Hub, so all of this works while the Hub
is stopped. Reads and switches run on a worker and come back through the results queue.
"""
from __future__ import annotations

from collections.abc import Collection
from typing import Any

from . import accounts
from .accounts_page import active_profile

_TONE_ERROR = "error"


class AccountsMixin:
    """Accounts tab and mini bar account button of StatusWindow."""

    def _init_accounts(self, store: Any, targets: Collection[str]) -> None:
        # None: no store (tests, or a run that must not read the machine); the tab then says no profile was found.
        self.accounts_store = store
        self.account_states: tuple[accounts.AgentState, ...] | None = None
        self.account_targets = frozenset(targets)
        self.account_busy = False
        self.account_feedback: tuple | None = None

    def toggle_accounts(self) -> None:
        self.show_accounts(self.accounts_card.isHidden())

    def show_accounts(self, visible: bool) -> None:
        """Open or close the Accounts card; opening it finds the profiles again."""
        self.accounts_card.setVisible(visible)
        self.accounts_button.setChecked(visible)
        if visible:
            self.load_accounts()

    def load_accounts(self) -> None:
        """Find the profiles again and read which one each target uses."""
        if self.accounts_store is None:
            self.account_states = ()
            self.render()
            return
        self._run("accounts", self.accounts_store.read_states, error_key="desktop.accounts.error.read")

    def switch_account(self, agent_id: str, name: str) -> None:
        if self.accounts_store is None or self.account_busy or not name:
            return
        self.account_busy, self.account_feedback = True, None
        store, targets = self.accounts_store, self.account_targets
        self.render()

        def job() -> None:
            try:
                self.results.put(("account_switched", store.switch(agent_id, name, targets)))
            except (OSError, ValueError):
                self.results.put(("account_failed", None))

        self.run_worker(job)

    def set_account_target(self, target: str, enabled: bool) -> None:
        targets = (self.account_targets | {target}) if enabled else (self.account_targets - {target})
        if targets == self.account_targets:
            return
        self.account_targets = frozenset(targets)
        self.render()
        self.save_timer.start()

    def _accounts_result(self, kind: str, value: Any) -> None:
        if kind == "accounts":
            self.account_states = value
        elif kind == "account_switched":
            self.account_busy, self.account_states = False, value.states
            self.account_feedback = self._switch_feedback(value)
        else:
            self.account_busy = False
            self.account_feedback = (_TONE_ERROR, "desktop.accounts.error.switch", ())
        self.render()

    def _switch_feedback(self, result: accounts.SwitchResult) -> tuple:
        if result.failed:
            names = ", ".join(self.t(f"desktop.accounts.target.{target}") for target in result.failed)
            return _TONE_ERROR, "desktop.accounts.failed", (("profile", result.profile), ("targets", names))
        return "ok", f"desktop.accounts.switched.{result.agent_id}", (("profile", result.profile),)

    def _render_accounts(self, _hub: str | None) -> None:
        self.accounts_page.sync(self.account_states, self.account_targets, self.account_busy, self.account_feedback)
        claude = next((state for state in self.account_states or () if state.agent.id == accounts.CLAUDE.id), None)
        current = active_profile(claude) if claude is not None else None
        if claude is None:
            self.mini.show_account(None, (), None, "")
        else:
            shown = current or self.t("desktop.accounts.other")
            self.mini.show_account(self.t("desktop.mini.account", name=shown),
                                   tuple(profile.name for profile in claude.profiles), current,
                                   self.t("desktop.mini.accountTip", name=shown))
