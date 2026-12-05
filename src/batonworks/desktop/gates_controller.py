"""The "Waiting for you" card of the status window: the pipeline runs that wait at an approval gate, the review
dialog each one opens, and the worker calls behind both.

Nothing here decides for the user: a decision is sent only from the dialog's confirmation click.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from . import gates, theme
from .gate_dialog import GateDialog, plain
from .widgets import Card, button, label


class GatesMixin:
    """Approval gates of StatusWindow: read on the status poll, reviewed in a dialog."""

    def _build_gates_card(self, outer: QVBoxLayout) -> tuple[Card, QLabel, QVBoxLayout]:
        count, rows = self._list_card(outer, "desktop.section.gates")
        card = self.cards[-1]
        card.hide()  # shown only while a run waits
        return card, count, rows

    # Reading the list

    def refresh_gates(self, *, force: bool = False) -> None:
        """Read the runs that wait, off the Qt thread. A store without gate support (an older Hub client) shows none."""
        read = getattr(self.hub_store, "read_gate_runs", None)
        if read is None or (self._gates_polling and not force):
            return
        self._gates_polling = True

        def job() -> None:
            try:
                runs = read()
            except (OSError, ValueError):  # an old Hub has no such route; an unreachable one shows nothing to decide
                runs = ()
            self.results.put(("gate_runs", runs))

        self.run_worker(job)

    def _render_gates(self, hub: str | None) -> None:
        self.clear_rows(self.gates_list)
        waiting = self.gate_runs if hub == "running" else ()
        self.gates_card.setVisible(bool(waiting) and not self.compact)
        self.gates_count.setText(str(len(waiting)) if waiting else "")
        for run in waiting:
            self.gates_list.addWidget(self._gate_row(run))

    def _gate_row(self, run: gates.GateRun) -> QWidget:
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        head = QHBoxLayout()
        head.setSpacing(theme.SPACE_XS)
        gate = self.t(gates.GATE_NAME_KEYS[run.gate])
        head.addWidget(plain(label(self.t("desktop.gates.line", pipeline=run.pipeline, gate=gate), wrap=True)), 1)
        review = button(lambda chosen=run: self.open_gate(chosen))
        review.setText(self.t("desktop.gates.review"))
        head.addWidget(review)
        column.addLayout(head)
        if run.summary:
            column.addWidget(plain(label(run.summary, role="caption", wrap=True)))
        return box

    # Reviewing one run

    def open_gate(self, run: gates.GateRun) -> None:
        """Open the review of one run; only one review is open at a time."""
        if self._gate_dialog is not None:
            self._gate_dialog.raise_()
            return
        key = (run.run_id, run.gate)
        dialog = GateDialog(
            run, self.t, theme.PALETTES[self.theme_name],
            load_page=lambda offset: self._gate_call("gate_page", key, "page", self.hub_store.read_gate_page,
                                                     run.run_id, run.gate, offset),
            decide=lambda action, digest: self._gate_call("gate_decided", key, "decision", self.hub_store.decide_gate,
                                                          run.run_id, run.gate, action, digest),
            parent=self,
        )
        dialog.finished.connect(lambda _code: self._gate_closed(dialog))
        self._gate_dialog = dialog
        dialog.open()

    def _gate_closed(self, dialog: GateDialog) -> None:
        if self._gate_dialog is dialog:
            self._gate_dialog = None
        dialog.deleteLater()
        self.refresh_gates(force=True)

    def _gate_call(self, kind: str, key: tuple[str, str], what: str, action: Callable[..., Any], *args: Any) -> None:
        """Run one gate request off the Qt thread; the answer, or the Hub's plain sentence, comes back through the queue."""
        def job() -> None:
            try:
                self.results.put((kind, (key, action(*args))))
            except gates.GateError as exc:
                self.results.put(("gate_failed", (key, what, exc.message)))
            except (OSError, ValueError):
                self.results.put(("gate_failed", (key, what, "")))

        self.run_worker(job)

    def _gate_result(self, kind: str, value: Any) -> None:
        """Take a worker's answer on the Qt thread; one for a dialog that has closed is dropped."""
        if kind == "gate_runs":
            self._gates_polling = False
            self.gate_runs = value
            self.render()
            return
        dialog = self._gate_dialog
        if dialog is None or dialog.key != value[0]:
            return
        if kind == "gate_page":
            dialog.page_loaded(value[1])
            return
        if kind == "gate_decided":
            dialog.decided(value[1])
        else:
            dialog.failed(value[1], value[2])
        self.refresh_gates(force=True)  # an answer that ends the review (or refuses it) changes who waits
