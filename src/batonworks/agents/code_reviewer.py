"""The Code reviewer agent: reads a diff with a fresh context and reports findings that cite it (spec 011, research R4).

It has no tools and writes nothing: one model answer, a JSON object of findings. The model is a reviewer, not an
authority, so every finding is checked here. A finding that names no file the diff mentions, no line or hunk, or no
evidence ID of a page the reviewer was given is dropped before it reaches anyone, and so is reported as a limitation, with
the count of diff pages that did not fit the input budget.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..core.settings import JobSettings
from ..llm.loop import json_object, minimize_model_content
from ..llm.providers import ModelProvider
from .roster import AgentSpec

SEVERITIES = ("blocking", "advice")
NO_DIFF = "No diff was read, so there is nothing to review."
FRAME_CHARS = 2000  # what the plan, the test results and the page keys may take besides the diff pages


class ReviewInvalid(Exception):
    """The model's answer is not the JSON object the reviewer must give."""


@dataclass(frozen=True)
class ReviewInput:
    """What the reviewer sees. `diff` items are `{source_id, tool, text}`; the plan and test results are for Phase E."""
    diff: list[dict[str, str]]
    plan: str | None = None
    test_results: str | None = None


@dataclass(frozen=True)
class Finding:
    severity: str
    file: str
    line: int | None
    hunk: str | None
    text: str
    source_id: str

    @property
    def where(self) -> str:
        return f"{self.file}:{self.line}" if self.line else f"{self.file} {self.hunk}"


@dataclass(frozen=True)
class Review:
    findings: tuple[Finding, ...]
    summary: str
    dropped: int  # findings that cited nothing the reviewer was given
    unread: int = 0  # diff pages that did not fit the input budget (left out, or cut)

    @property
    def limitation(self) -> str | None:
        notes = [f"{self.dropped} finding(s) cited no file, line or evidence of the run and were dropped." if self.dropped else "",
                 f"{self.unread} diff page(s) did not fit the review's input budget and were not read in full." if self.unread else ""]
        return " ".join(note for note in notes if note) or None

    def text(self) -> str:
        """The review as the Analyst reads it: the summary, then one line for each finding with its evidence ID."""
        lines = [self.summary] if self.summary else []
        lines += [f"- **{f.severity}** `{f.where}`: {f.text} [{f.source_id}]" for f in self.findings]
        return "\n".join(lines)


async def run_code_reviewer(
    spec: AgentSpec, provider: ModelProvider, review: ReviewInput, *,
    output_tokens: int = JobSettings().coordinator_output_tokens, input_chars: int = JobSettings().coordinator_input_chars,
    redactor: Callable[[str], str] | None = None,
) -> Review:
    """Review the diff, or say there is none. A bad answer raises ReviewInvalid; the engine retries the agent once."""
    if not review.diff:
        return Review((), NO_DIFF, 0)
    sent, unread = _fit(review.diff, input_chars - FRAME_CHARS - len(review.plan or "") - len(review.test_results or ""))
    # The page ids come first: should a redaction ever lengthen the text, the cut falls on the last pages, not on the ids.
    payload = {"known_source_ids": [item["source_id"] for item in sent], "plan": review.plan, "test_results": review.test_results, "diff": sent}
    messages = [{"role": "system", "content": spec.prompt},
                {"role": "user", "content": minimize_model_content(json.dumps(payload, ensure_ascii=False), limit=input_chars, redactor=redactor)}]
    turn = await provider.complete(messages, [], max_output_tokens=output_tokens)  # no tools: a tool call gives no text, so it is invalid
    answer = json_object(turn.text)
    if answer is None or not isinstance(answer.get("findings"), list):
        raise ReviewInvalid("the answer is not a JSON object with a findings list")
    known = {item["source_id"]: item["text"] for item in sent}
    findings = [found for found in (_finding(item, known) for item in answer["findings"]) if found is not None]
    return Review(tuple(findings), str(answer.get("summary") or "").strip(), len(answer["findings"]) - len(findings), unread)


def _fit(diff: list[dict[str, str]], budget: int) -> tuple[list[dict[str, str]], int]:
    """The pages that fit `budget` characters of JSON, in order, and how many were left out or cut (the first is cut, not dropped)."""
    sent: list[dict[str, str]] = []
    unread = 0
    for item in diff:
        size = len(json.dumps(item, ensure_ascii=False))
        if size <= budget:
            sent.append(item)
            budget -= size
        elif not sent and budget > 0:
            sent.append({**item, "text": item["text"][:max(0, budget - (size - len(item["text"])))]})
            unread, budget = unread + 1, 0
        else:
            unread += 1
    return sent, unread


def _names(page: str, file: str) -> bool:
    """True when `page` names `file` as a whole path or file name (not a piece of another name, and not punctuation)."""
    return any(char.isalnum() for char in file) and re.search(rf"(?<![\w.-]){re.escape(file)}(?![\w-]|\.\w)", page) is not None


def _finding(item: Any, known: dict[str, str]) -> Finding | None:
    """The finding when it cites a file the diff names, a line or hunk, and a page of the diff; None otherwise."""
    if not isinstance(item, dict):
        return None
    file, text, source_id = item.get("file"), item.get("text"), item.get("source_id")
    line, hunk = item.get("line"), item.get("hunk")
    has_line = isinstance(line, int) and not isinstance(line, bool) and line > 0
    has_hunk = isinstance(hunk, str) and bool(hunk.strip())
    if not (isinstance(file, str) and isinstance(text, str) and text.strip() and isinstance(source_id, str) and source_id in known
            and (has_line or has_hunk) and any(_names(page, file.strip()) for page in known.values())):
        return None
    severity = item.get("severity") if item.get("severity") in SEVERITIES else "advice"
    return Finding(severity, file.strip(), line if has_line else None, hunk.strip() if has_hunk else None, text.strip(), source_id)
