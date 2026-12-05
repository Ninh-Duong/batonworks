"""Approval gates of a pipeline run, as the status app reads them: what waits, the pages of the plan or the diff,
and the rule for a decision. Qt-free.

The Hub's admin API holds the truth. This module checks the shape of its answers and keeps one rule: a decision
carries the digest of the text the user actually read, and an approval needs the whole text read.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote

GATES = ("plan", "diff")
ACTIONS = ("approve", "reject")
PAGE_LIMIT = 4000
RUNS_PATH = "/dashboard/api/runs?state=awaiting_gate"
# Sent with every decision, so the Hub knows it came from this app and not from the CLI.
CHANNEL_HEADERS = {"X-Batonworks-Channel": "status-app"}
GATE_NAME_KEYS = {"plan": "desktop.gates.name.plan", "diff": "desktop.gates.name.diff"}
# What a decision does, in plain words, asked before it is sent. Rejecting writes nothing at either gate.
CONSEQUENCE_KEYS = {
    ("plan", "approve"): "desktop.gates.consequence.approvePlan",
    ("diff", "approve"): "desktop.gates.consequence.approveDiff",
    ("plan", "reject"): "desktop.gates.consequence.reject",
    ("diff", "reject"): "desktop.gates.consequence.reject",
}
_MAX_SENTENCE = 300
_MAX_ERROR_BYTES = 4096


class GateError(ValueError):
    """The Hub refused a gate request: `message` is its plain sentence, or empty when it gave none."""

    def __init__(self, message: str = "") -> None:
        super().__init__(message or "The Hub refused the gate request")
        self.message = message


@dataclass(frozen=True)
class GateRun:
    run_id: str
    pipeline: str
    gate: str
    digest: str
    summary: str


@dataclass(frozen=True)
class GatePage:
    gate: str
    digest: str
    state: str
    subject: str
    # Where the next page starts; None on the last page.
    next_offset: int | None


def _text(value: object, limit: int) -> str:
    """One line of printable text cut to `limit`; anything that is not a string is empty. The Hub's words are data."""
    if not isinstance(value, str):
        return ""
    printable = "".join(char for char in value if char.isprintable() or char.isspace())
    return " ".join(printable.split())[:limit]


def runs_from(value: dict[str, Any]) -> tuple[GateRun, ...]:
    """The runs that wait; an entry without a run ID or with an unknown gate is skipped."""
    runs = value.get("runs")
    if not isinstance(runs, list):
        raise ValueError("The Hub returned unexpected runs")
    found = []
    for item in runs:
        if not isinstance(item, dict) or item.get("gate") not in GATES:
            continue
        run_id = item.get("run_id")
        if isinstance(run_id, str) and run_id:
            found.append(GateRun(run_id, _text(item.get("pipeline"), 64), item["gate"],
                                 _text(item.get("digest"), 128), _text(item.get("summary"), 200)))
    return tuple(found)


def page_from(value: dict[str, Any]) -> GatePage:
    digest, subject, offset = value.get("digest"), value.get("subject"), value.get("next_offset")
    if value.get("gate") not in GATES or not isinstance(digest, str) or not digest or not isinstance(subject, str):
        raise ValueError("The Hub returned an unexpected gate page")
    if offset is not None and (not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
        raise ValueError("The Hub returned an unexpected gate page")
    return GatePage(value["gate"], digest, _text(value.get("state"), 64), subject, offset)


def check_page(page: GatePage, gate: str, offset: int) -> None:
    """The page belongs to the gate asked for and moves forward, so paging always ends."""
    if page.gate != gate or (page.next_offset is not None and page.next_offset <= offset):
        raise ValueError("The Hub returned an unexpected gate page")


def state_from(value: dict[str, Any]) -> str:
    state = _text(value.get("state"), 64)
    if not state:
        raise ValueError("The Hub returned an unexpected decision answer")
    return state


def gate_path(run_id: str, gate: str) -> str:
    if gate not in GATES or not run_id:
        raise ValueError(f"Unknown gate: {gate}")
    return f"/dashboard/api/runs/{quote(run_id, safe='')}/gates/{gate}"


def page_path(run_id: str, gate: str, offset: int) -> str:
    if offset < 0:
        raise ValueError("A page starts at zero or later")
    return f"{gate_path(run_id, gate)}?offset={offset}&limit={PAGE_LIMIT}"


def decision_body(action: str, digest: str) -> dict[str, str]:
    if action not in ACTIONS or not digest:
        raise ValueError("A decision needs an action and the digest of the text that was read")
    return {"action": action, "digest": digest}


def error_sentence(error: HTTPError) -> str:
    """The plain sentence of the Hub's `{"error": ...}` answer, or "" when the body has none."""
    if error.fp is None:
        return ""
    try:
        value = json.loads(error.read(_MAX_ERROR_BYTES).decode("utf-8"))
    except (OSError, ValueError):
        return ""
    return _text(value.get("error"), _MAX_SENTENCE) if isinstance(value, dict) else ""


class GateReview:
    """What the user has read of one gate: the pages so far, and whether a decision may be sent."""

    def __init__(self, run: GateRun) -> None:
        self.run = run
        self._texts: list[str] = []
        self._digest = ""
        self._next: int | None = 0

    @property
    def next_offset(self) -> int | None:
        """Where the next page starts; None once the last page is read."""
        return self._next

    @property
    def pages(self) -> int:
        return len(self._texts)

    @property
    def text(self) -> str:
        return "".join(self._texts)

    @property
    def complete(self) -> bool:
        return bool(self._texts) and self._next is None

    def add(self, page: GatePage) -> bool:
        """Take the page just read. False when its digest differs from the pages before it: the text changed
        under the reader, so the review starts over and the caller reads from the first page again."""
        if self._texts and page.digest != self._digest:
            self.restart()
            return False
        self._digest = page.digest
        self._texts.append(page.subject)
        self._next = page.next_offset
        return True

    def restart(self) -> None:
        self._texts, self._digest, self._next = [], "", 0

    def can_decide(self, action: str) -> bool:
        """Rejecting needs one page read; approving needs all of them."""
        return self.complete if action == "approve" else bool(self._texts)

    def decision(self, action: str) -> dict[str, str]:
        """The request body for `action`, with the digest of the pages read; refused until the rule allows it."""
        if action not in ACTIONS or not self.can_decide(action):
            raise ValueError("Read the whole text before approving")
        return decision_body(action, self._digest)
