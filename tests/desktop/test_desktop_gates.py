"""The "Waiting for you" card and the gate review dialog: offline, with a fake Hub API, on Qt's offscreen platform.

The Qt-free rules (paging, the digest rule, request building, error text) are tested without Qt.
"""
from __future__ import annotations

import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

from batonworks.desktop import gates, hub_api, i18n, status, theme
from batonworks.desktop.gates import GateError, GatePage, GateReview, GateRun
from tests.helpers.desktop import TOKEN, DesktopFakeResponse, write
from tests.helpers.window import QT_MISSING, WindowFakeStore, app, qt_app, running

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton

    from batonworks.desktop import gate_dialog, gates_controller
except ImportError:  # Qt's system libraries are missing; the Qt tests skip with the helper's reason
    pass

DESKTOP = Path(__file__).resolve().parents[2] / "src" / "batonworks" / "desktop"

PLAN = GateRun("run-1", "ticket-to-pr", "plan", "list-digest", "Add a retry to the sync job")
DIFF = GateRun("run-2", "ticket-to-pr", "diff", "list-digest", "")


def setUpModule() -> None:
    qt_app()


def page(text: str, digest: str = "d1", next_offset: int | None = None, gate: str = "plan") -> GatePage:
    return GatePage(gate, digest, "awaiting_gate", text, next_offset)


class GateRulesTest(unittest.TestCase):
    def test_runs_keep_only_well_formed_entries_and_bound_the_text(self) -> None:
        value = {"runs": [
            {"run_id": "a", "pipeline": "ticket-to-pr", "gate": "plan", "digest": "x", "summary": "line\none\x1b[0m " + "z" * 500},
            {"run_id": "b", "gate": "deploy"}, {"gate": "plan"}, "junk", {"run_id": "", "gate": "diff"},
            {"run_id": "c", "gate": "diff", "summary": 3},
        ]}
        runs = gates.runs_from(value)
        self.assertEqual([(run.run_id, run.gate) for run in runs], [("a", "plan"), ("c", "diff")])
        self.assertTrue(runs[0].summary.startswith("line one[0m "))
        self.assertLessEqual(len(runs[0].summary), 200)
        self.assertEqual(runs[1].summary, "")
        with self.assertRaises(ValueError):
            gates.runs_from({"runs": "none"})

    def test_a_page_must_have_a_gate_a_digest_text_and_a_forward_offset(self) -> None:
        good = {"gate": "diff", "digest": "d", "state": "awaiting_gate", "subject": "+a\n", "next_offset": 4000}
        self.assertEqual(gates.page_from(good), GatePage("diff", "d", "awaiting_gate", "+a\n", 4000))
        self.assertIsNone(gates.page_from({**good, "next_offset": None}).next_offset)
        for bad in ({"gate": "x"}, {"digest": ""}, {"subject": None}, {"next_offset": -1}, {"next_offset": True},
                    {"next_offset": "9"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                gates.page_from({**good, **bad})
        gates.check_page(page("t", next_offset=5), "plan", 0)
        for odd, gate, offset in ((page("t", next_offset=5), "diff", 0), (page("t", next_offset=5), "plan", 5)):
            with self.assertRaises(ValueError):
                gates.check_page(odd, gate, offset)

    def test_paths_and_the_decision_body_are_built_from_checked_parts(self) -> None:
        self.assertEqual(gates.gate_path("run 1/x", "plan"), "/dashboard/api/runs/run%201%2Fx/gates/plan")
        self.assertEqual(gates.page_path("r", "diff", 8000), "/dashboard/api/runs/r/gates/diff?offset=8000&limit=4000")
        self.assertEqual(gates.decision_body("reject", "dg"), {"action": "reject", "digest": "dg"})
        for call in (lambda: gates.gate_path("r", "deploy"), lambda: gates.gate_path("", "plan"),
                     lambda: gates.page_path("r", "plan", -1), lambda: gates.decision_body("merge", "dg"),
                     lambda: gates.decision_body("approve", "")):
            with self.assertRaises(ValueError):
                call()

    def test_the_plain_sentence_comes_from_the_error_body(self) -> None:
        def error(body: bytes | None) -> HTTPError:
            return HTTPError("http://127.0.0.1:8765/x", 409, "Conflict", None, io.BytesIO(body) if body is not None else None)

        self.assertEqual(gates.error_sentence(error(b'{"error": "This gate was\\nalready decided."}')),
                         "This gate was already decided.")
        for body in (b"not json", b'{"error": 5}', b'{"other": "x"}', b"[]", b"\xff\xfe", b"", None):
            with self.subTest(body=body):
                self.assertEqual(gates.error_sentence(error(body)), "")

    def test_every_decision_has_a_plain_consequence_and_every_gate_a_name(self) -> None:
        self.assertEqual(set(gates.CONSEQUENCE_KEYS), {(gate, action) for gate in gates.GATES for action in gates.ACTIONS})
        self.assertEqual(set(gates.GATE_NAME_KEYS), set(gates.GATES))


class GateReviewTest(unittest.TestCase):
    def test_paging_collects_the_text_until_the_last_page(self) -> None:
        review = GateReview(PLAN)
        self.assertEqual((review.next_offset, review.pages, review.complete), (0, 0, False))
        self.assertTrue(review.add(page("one ", next_offset=4)))
        self.assertEqual((review.next_offset, review.complete), (4, False))
        self.assertTrue(review.add(page("two", next_offset=None)))
        self.assertEqual((review.text, review.pages, review.next_offset, review.complete), ("one two", 2, None, True))

    def test_approving_needs_the_whole_text_and_rejecting_needs_one_page(self) -> None:
        review = GateReview(PLAN)
        self.assertFalse(review.can_decide("reject"))
        with self.assertRaises(ValueError):
            review.decision("reject")
        review.add(page("one", digest="dg", next_offset=4))
        self.assertTrue(review.can_decide("reject"))
        self.assertFalse(review.can_decide("approve"))
        with self.assertRaises(ValueError):
            review.decision("approve")
        review.add(page("two", digest="dg"))
        self.assertEqual(review.decision("approve"), {"action": "approve", "digest": "dg"})
        with self.assertRaises(ValueError):
            review.decision("merge")

    def test_a_digest_that_changes_between_pages_starts_the_review_over(self) -> None:
        review = GateReview(PLAN)
        review.add(page("one", digest="old", next_offset=4))
        self.assertFalse(review.add(page("two", digest="new")))
        self.assertEqual((review.text, review.pages, review.next_offset, review.complete), ("", 0, 0, False))
        self.assertFalse(review.can_decide("reject"))
        self.assertTrue(review.add(page("fresh", digest="new")))
        self.assertEqual(review.decision("approve")["digest"], "new")


class ClientOpener:
    """Records each request (path, method, headers, body) and answers by path; an exception value is raised."""

    def __init__(self, answers: dict[str, object]) -> None:
        self.answers, self.requests = answers, []

    def __call__(self, request, timeout: float):
        path = request.full_url.split("8765", 1)[1]
        body = json.loads(request.data) if request.data else None
        self.requests.append((request.get_method(), path, dict(request.header_items()), body))
        answer = self.answers[path]
        if isinstance(answer, Exception):
            raise answer
        return DesktopFakeResponse(answer)


class GateClientTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = write(Path(self.tmp.name) / "connection.json",
                          {"version": 1, "url": "http://127.0.0.1:8765", "token": TOKEN})

    def client(self, answers: dict[str, object]) -> tuple[hub_api.HubClient, ClientOpener]:
        opener = ClientOpener(answers)
        return hub_api.HubClient(opener=opener, connection_file=self.path), opener

    def test_the_list_and_the_pages_are_read_with_the_token_only(self) -> None:
        client, opener = self.client({
            "/dashboard/api/runs?state=awaiting_gate": {"runs": [{"run_id": "run-1", "pipeline": "p", "gate": "plan",
                                                       "digest": "d", "summary": "s"}]},
            "/dashboard/api/runs/run-1/gates/plan?offset=4000&limit=4000": {
                "gate": "plan", "digest": "d", "state": "awaiting_gate", "subject": "text", "next_offset": None},
        })
        self.assertEqual(client.read_gate_runs(), (GateRun("run-1", "p", "plan", "d", "s"),))
        self.assertEqual(client.read_gate_page("run-1", "plan", 4000).subject, "text")
        for method, _path, headers, body in opener.requests:
            self.assertEqual((method, body), ("GET", None))
            self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")
            self.assertNotIn("X-batonworks-channel", headers)

    def test_a_decision_carries_the_digest_and_the_status_app_channel(self) -> None:
        client, opener = self.client({"/dashboard/api/runs/run-1/gates/diff": {"state": "approved"}})
        self.assertEqual(client.decide_gate("run-1", "diff", "approve", "dg"), "approved")
        method, path, headers, body = opener.requests[0]
        self.assertEqual((method, path, body), ("POST", "/dashboard/api/runs/run-1/gates/diff", {"action": "approve", "digest": "dg"}))
        self.assertEqual(headers["X-batonworks-channel"], "status-app")
        self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")
        with self.assertRaises(ValueError):
            client.decide_gate("run-1", "diff", "merge", "dg")
        self.assertEqual(len(opener.requests), 1)

    def test_the_hubs_refusal_arrives_as_its_plain_sentence(self) -> None:
        url = "http://127.0.0.1:8765/dashboard/api/runs/run-1/gates/plan"
        refusal = HTTPError(url, 409, "Conflict", None, io.BytesIO(b'{"error": "This gate was already decided."}'))
        bare = HTTPError(url, 404, "Not Found", None, io.BytesIO(b"<html>"))
        client, _ = self.client({"/dashboard/api/runs/run-1/gates/plan": refusal, "/dashboard/api/runs?state=awaiting_gate": bare})
        with self.assertRaises(GateError) as caught:
            client.decide_gate("run-1", "plan", "approve", "dg")
        self.assertEqual(caught.exception.message, "This gate was already decided.")
        with self.assertRaises(GateError) as caught:
            client.read_gate_runs()
        self.assertEqual(caught.exception.message, "")

    def test_an_answer_of_the_wrong_shape_is_refused(self) -> None:
        client, _ = self.client({
            "/dashboard/api/runs/r/gates/plan?offset=0&limit=4000": {"gate": "diff", "digest": "d", "subject": "x"},
            "/dashboard/api/runs/r/gates/diff": {"state": 3},
        })
        with self.assertRaises(ValueError):
            client.read_gate_page("r", "plan", 0)
        with self.assertRaises(ValueError):
            client.decide_gate("r", "diff", "reject", "d")

    def test_the_extra_header_does_not_change_other_requests(self) -> None:
        opener = ClientOpener({"/health": {"ok": True}})
        status.request_json(opener, "http://127.0.0.1:8765/health", "tok")
        self.assertEqual(set(opener.requests[0][2]), {"Authorization"})


class FakeGateStore(WindowFakeStore):
    """A Hub API stand-in: the waiting runs, the pages of each gate by offset, and every decision it received."""

    def __init__(self) -> None:
        super().__init__()
        self.runs: list[GateRun] = []
        self.pages: dict[tuple[str, str], dict[int, object]] = {}
        self.page_reads: list[tuple[str, str, int]] = []
        self.decisions: list[tuple[str, str, str, str]] = []
        self.decision_result: object = "approved"
        self.list_reads = 0
        self.list_error: Exception | None = None

    def read_gate_runs(self) -> tuple[GateRun, ...]:
        self.list_reads += 1
        if self.list_error is not None:
            raise self.list_error
        return tuple(self.runs)

    def read_gate_page(self, run_id: str, gate: str, offset: int) -> GatePage:
        self.page_reads.append((run_id, gate, offset))
        answer = self.pages[(run_id, gate)][offset]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def decide_gate(self, run_id: str, gate: str, action: str, digest: str) -> str:
        self.decisions.append((run_id, gate, action, digest))
        if isinstance(self.decision_result, Exception):
            raise self.decision_result
        return self.decision_result


@unittest.skipIf(QT_MISSING, QT_MISSING or "")
class GateCardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = FakeGateStore()
        self.store.runs = [PLAN, DIFF]
        self.store.pages = {
            ("run-1", "plan"): {0: page("Step 1\n", "dg", 7), 7: page("Step 2\n", "dg")},
            ("run-2", "diff"): {0: page("+added\n-removed\n", "dd", gate="diff")},
        }
        self.window = app.StatusWindow(
            i18n.Translator("en"), fetch=lambda: status.HubSnapshot(hub="stopped"), launch=lambda _arguments: None,
            style=lambda *_args, **_kwargs: False, prefs_path=Path(self.tmp.name) / "desktop.json",
            hub_store=self.store, read_autostart=lambda: {"hub": True, "app": True},
            write_autostart=lambda _target, _enabled: {"hub": True, "app": True},
            run_worker=lambda job: job(), stream=lambda _put, _stop: None, processing_stream=lambda _put, _stop: None,
        )
        self.addCleanup(self.window.close)
        self.en = i18n.Translator("en")
        self.assertIsInstance(self.window, gates_controller.GatesMixin)

    def show_runs(self) -> None:
        self.window.apply(running())
        self.window.process_results()

    def close_review(self) -> None:
        if self.window._gate_dialog is not None:
            self.window._gate_dialog.close()

    def open_review(self, run: GateRun) -> gate_dialog.GateDialog:
        self.show_runs()
        self.window.open_gate(run)
        self.addCleanup(self.close_review)
        self.window.process_results()
        return self.window._gate_dialog

    def row_texts(self) -> list[str]:
        found = []
        for index in range(self.window.gates_list.count()):
            found.append([label.text() for label in self.window.gates_list.itemAt(index).widget().findChildren(QLabel)])
        return found

    def test_the_card_lists_the_waiting_runs_on_the_status_poll_and_hides_when_none(self) -> None:
        self.assertTrue(self.window.gates_card.isHidden())
        self.show_runs()
        self.assertFalse(self.window.gates_card.isHidden())
        self.assertEqual(self.window.gates_count.text(), "2")
        self.assertEqual(self.row_texts(), [["ticket-to-pr · Plan", "Add a retry to the sync job"], ["ticket-to-pr · Diff"]])
        self.store.runs = []
        self.window.apply(running())
        self.window.process_results()
        self.assertTrue(self.window.gates_card.isHidden())
        self.assertEqual(self.window.gates_count.text(), "")

    def test_the_card_shows_only_while_the_hub_runs(self) -> None:
        self.show_runs()
        self.window.apply(status.HubSnapshot(hub="stopped"))
        self.assertTrue(self.window.gates_card.isHidden())
        self.assertEqual(self.store.list_reads, 1)  # a stopped Hub is not asked
        self.window.apply(running())
        self.window.process_results()
        self.assertFalse(self.window.gates_card.isHidden())
        self.assertFalse(hasattr(self.window, "approvals_card"))  # the old write-approvals card is gone

    def test_an_unreachable_or_old_hub_shows_nothing_and_a_store_without_gates_is_not_asked(self) -> None:
        self.store.list_error = GateError("")
        self.show_runs()
        self.assertTrue(self.window.gates_card.isHidden())
        self.store.list_error = OSError("refused")
        self.window.apply(running())
        self.window.process_results()
        self.assertEqual((self.window.gate_runs, self.window.message_key), ((), None))
        plain_store = WindowFakeStore()
        self.window.hub_store = plain_store
        self.window.apply(running())
        self.window.process_results()
        self.assertEqual(self.window.gate_runs, ())

    def test_compact_mode_hides_the_card_and_the_full_window_brings_it_back(self) -> None:
        self.show_runs()
        self.window.set_compact(True)
        self.window.render()
        self.assertFalse(self.window.gates_card.isVisible())
        self.window.set_compact(False)
        self.window.render()
        self.assertTrue(self.window.gates_card.isVisible())

    def test_the_overview_entry_counts_the_waiting_runs_in_both_layouts(self) -> None:
        self.show_runs()
        self.assertEqual(self.window.nav.pages["overview"].text(), "Overview (2)")
        self.assertTrue(self.window.waiting_badge.isHidden())
        self.window._arrange(theme.WIDE_WIDTH - 1)
        self.assertEqual((self.window.waiting_badge.isHidden(), self.window.waiting_badge.text()), (False, "2"))
        self.assertEqual(self.window.page_buttons["overview"].accessibleName(), "Overview (2)")
        self.store.runs = []
        self.window.apply(running())
        self.window.process_results()
        self.assertTrue(self.window.waiting_badge.isHidden())
        self.assertEqual(self.window.nav.pages["overview"].text(), "Overview")

    def test_a_plan_is_read_page_by_page_and_approved_only_after_the_end_and_a_confirmation(self) -> None:
        dialog = self.open_review(PLAN)
        self.assertEqual(dialog.view.toPlainText(), "Step 1\n")
        self.assertTrue(dialog.reject_button.isEnabled())
        self.assertFalse(dialog.approve_button.isEnabled())
        self.assertIn("More follows", dialog.progress.text())
        dialog.next_button.click()
        self.window.process_results()
        self.assertEqual(dialog.view.toPlainText(), "Step 1\nStep 2\n")
        self.assertEqual(self.store.page_reads, [("run-1", "plan", 0), ("run-1", "plan", 7)])
        self.assertFalse(dialog.next_button.isVisibleTo(dialog))
        self.assertTrue(dialog.approve_button.isEnabled())
        dialog.approve_button.click()
        self.assertEqual(self.store.decisions, [])  # nothing is sent before the confirmation click
        self.assertEqual(dialog.confirm_text.text(), self.en("desktop.gates.consequence.approvePlan"))
        self.assertIn("isolated copy", dialog.confirm_text.text())
        self.assertFalse(dialog.approve_button.isEnabled())
        dialog.back_button.click()
        self.assertEqual(self.store.decisions, [])
        self.assertTrue(dialog.approve_button.isEnabled())
        dialog.approve_button.click()
        dialog.confirm_button.click()
        self.assertEqual(self.store.decisions, [("run-1", "plan", "approve", "dg")])
        reads = self.store.list_reads
        self.window.process_results()
        self.assertIn("approved", dialog.message.text())
        self.assertTrue(dialog.close_button.isVisibleTo(dialog))
        self.assertFalse(dialog.approve_button.isVisibleTo(dialog))
        self.assertGreater(self.store.list_reads, reads)  # the list is read again
        dialog.close_button.click()
        self.assertIsNone(self.window._gate_dialog)

    def test_a_diff_is_shown_in_a_fixed_width_font_without_wrapping_and_its_consequence_names_the_pull_request(self) -> None:
        diff = self.open_review(DIFF)
        self.assertTrue(diff.view.font().fixedPitch())
        self.assertEqual(diff.view.lineWrapMode(), QPlainTextEdit.LineWrapMode.NoWrap)
        self.assertTrue(diff.approve_button.isEnabled())  # one page is the whole diff
        diff.approve_button.click()
        self.assertIn("pull request link", diff.confirm_text.text())
        diff.close()
        plan = self.open_review(PLAN)
        self.assertEqual(plan.view.lineWrapMode(), QPlainTextEdit.LineWrapMode.WidgetWidth)

    def test_rejecting_is_allowed_after_one_page_and_says_nothing_more_is_written(self) -> None:
        dialog = self.open_review(PLAN)
        dialog.reject_button.click()
        self.assertEqual(dialog.confirm_text.text(), self.en("desktop.gates.consequence.reject"))
        self.assertEqual(dialog.confirm_button.text(), self.en("desktop.gates.confirm.reject"))
        dialog.confirm_button.click()
        self.assertEqual(self.store.decisions, [("run-1", "plan", "reject", "dg")])

    def test_a_digest_that_changes_between_pages_reloads_instead_of_deciding(self) -> None:
        self.store.pages[("run-1", "plan")] = {0: page("Old 1\n", "old", 7), 7: page("New 2\n", "new")}
        dialog = self.open_review(PLAN)
        dialog.next_button.click()  # the second page is read now and arrives with another digest
        self.store.pages[("run-1", "plan")] = {0: page("New 1\n", "new", 7), 7: page("New 2\n", "new")}
        self.window.process_results()
        self.assertEqual(dialog.message.text(), self.en("desktop.gates.changed"))
        self.assertEqual(dialog.view.toPlainText(), "New 1\n")  # nothing of the old text stays; page one is read again
        self.assertEqual(self.store.page_reads, [("run-1", "plan", 0), ("run-1", "plan", 7), ("run-1", "plan", 0)])
        self.assertFalse(dialog.approve_button.isEnabled())
        dialog.next_button.click()
        self.window.process_results()
        dialog.approve_button.click()
        dialog.confirm_button.click()
        self.assertEqual(self.store.decisions, [("run-1", "plan", "approve", "new")])

    def test_the_hubs_sentence_is_shown_plainly_closes_the_review_and_refreshes_the_list(self) -> None:
        self.store.decision_result = GateError("This gate was already decided.")
        dialog = self.open_review(DIFF)
        dialog.approve_button.click()
        dialog.confirm_button.click()
        reads = self.store.list_reads
        self.window.process_results()
        self.assertEqual(dialog.message.text(), "This gate was already decided.")
        self.assertEqual(dialog.message.property("role"), "error")
        self.assertFalse(dialog.approve_button.isVisibleTo(dialog))
        self.assertFalse(dialog.confirm_panel.isVisibleTo(dialog))
        self.assertGreater(self.store.list_reads, reads)
        self.assertEqual(len(self.store.decisions), 1)

    def test_a_failure_without_a_sentence_uses_the_apps_own_words_and_a_page_can_be_retried(self) -> None:
        self.store.pages[("run-1", "plan")][0] = OSError("reset")
        dialog = self.open_review(PLAN)
        self.assertEqual(dialog.message.text(), self.en("desktop.gates.error.page"))
        self.assertTrue(dialog.next_button.isEnabled())
        self.store.pages[("run-1", "plan")][0] = page("Step 1\n", "dg", 7)
        dialog.next_button.click()
        self.window.process_results()
        self.assertEqual(dialog.view.toPlainText(), "Step 1\n")
        self.assertEqual(dialog.message.text(), "")
        self.store.decision_result = OSError("reset")
        dialog.reject_button.click()
        dialog.confirm_button.click()
        self.window.process_results()
        self.assertEqual(dialog.message.text(), self.en("desktop.gates.error.decision"))

    def test_an_answer_for_a_closed_review_is_dropped_and_markup_is_never_interpreted(self) -> None:
        dialog = self.open_review(PLAN)
        self.window.results.put(("gate_page", (("other-run", "plan"), page("ignored", "x"))))
        self.window.process_results()
        self.assertEqual(dialog.view.toPlainText(), "Step 1\n")
        dialog.close()
        self.assertIsNone(self.window._gate_dialog)
        self.window.results.put(("gate_page", (("run-1", "plan"), page("late", "dg"))))
        self.window.process_results()
        shown = GateRun("run-3", "<b>bold</b>", "plan", "d", "<i>x</i>")
        self.store.runs = [shown]
        self.store.pages[("run-3", "plan")] = {0: page("<b>text</b>", "d")}
        self.show_runs()
        self.assertEqual(self.row_texts(), [["<b>bold</b> · Plan", "<i>x</i>"]])
        label = self.window.gates_list.itemAt(0).widget().findChildren(QLabel)[0]
        self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)

    def test_enter_never_presses_a_dialog_button(self) -> None:
        dialog = self.open_review(PLAN)
        buttons = dialog.findChildren(QPushButton)
        self.assertTrue(buttons)
        self.assertFalse([button for button in buttons if button.autoDefault() or button.isDefault()])


class GateLocalesTest(unittest.TestCase):
    def test_every_gate_key_exists_in_both_languages_with_the_same_placeholders(self) -> None:
        source = "\n".join((DESKTOP / f"{name}.py").read_text(encoding="utf-8")
                           for name in ("gates", "gate_dialog", "gates_controller", "app"))
        literal = set(re.findall(r"""["'](desktop\.(?:section\.gates|gates\.[\w.]+))["']""", source))
        dynamic = {f"desktop.gates.error.{what}" for what in ("page", "decision")}
        dynamic |= {f"desktop.gates.confirm.{action}" for action in gates.ACTIONS}
        keys = literal | dynamic
        english, vietnamese = i18n.load_strings("en"), i18n.load_strings("vi")
        self.assertIn("desktop.gates.consequence.approvePlan", keys)
        self.assertEqual(keys - set(english), set())
        self.assertEqual(keys - set(vietnamese), set())
        listed = {key for key in english if key.startswith("desktop.gates.")} | {"desktop.section.gates"}
        self.assertEqual(listed - keys, set())  # no key is left unused
        for key in keys:
            with self.subTest(key=key):
                self.assertEqual(set(re.findall(r"\{(\w+)\}", english[key])), set(re.findall(r"\{(\w+)\}", vietnamese[key])))
        self.assertNotEqual(english["desktop.gates.review"], vietnamese["desktop.gates.review"])


if __name__ == "__main__":
    unittest.main()
