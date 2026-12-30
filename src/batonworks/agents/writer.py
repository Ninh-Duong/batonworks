"""The Writer's request: the text a coding CLI receives for one round (spec 011 FR-012, FR-013, R4).

It starts with the Writer's skill file (`skills/writer.md`), then holds the approved plan (the Analyst's report, as the user
approved it), the locked test files and, from round 2, the Code reviewer's blocking findings and the tail of the failing checks. It has no parameter for the Test agent's inputs (the criteria
and the signatures), so they cannot reach the Writer through here. Long parts are cut to the limits below and the text says so,
which keeps a request under about 60 000 characters.
"""
from __future__ import annotations

from collections.abc import Sequence

PLAN_CHARS = 20_000
REVIEW_CHARS = 8_000
CHECK_FAILURE_CHARS = 8_000
LOCKED_NOTICE = (
    "These test files are locked. Do not change them in any way: no edit, rename, move or delete. They are the specification, "
    "and your task is to make them pass. A change to one fails the round and is reverted."
)


def build_writer_request(
    instructions: str, plan: str, locked_tests: Sequence[str], *, round_number: int = 1, review: Sequence[str] = (),
    check_failures: str = "",
) -> str:
    """The request for round `round_number`. `instructions` is the Writer's skill text, `review` are the blocking
    findings, `check_failures` the test or lint output."""
    paths = "\n".join(f"- {path}" for path in locked_tests) or "- (none)"
    parts = [instructions.strip(), f"## Locked test files\n{LOCKED_NOTICE}\n{paths}", f"## Approved plan\n{_head(plan, PLAN_CHARS, 'The plan was')}"]
    findings = "\n".join(f"- {item.strip()}" for item in review if item.strip())
    if round_number > 1:
        parts.append(f"## Round {round_number}\nThe previous change was rejected. Fix what is listed below and keep the parts of "
                     "the change that are not criticised.")
    if findings:
        parts.append("## Blocking findings of the Code reviewer\n" + _head(findings, REVIEW_CHARS, "The findings were"))
    if check_failures.strip():
        parts.append("## Failing test or lint output\n" + _tail(check_failures, CHECK_FAILURE_CHARS, "The output was"))
    return "\n\n".join(parts) + "\n"


def _head(text: str, limit: int, subject: str) -> str:
    """`text` as it is, or its first `limit` characters with a note."""
    text = text.strip()
    if len(text) <= limit:
        return text
    return f"{text[:limit].rstrip()}\n[{subject} cut: the first {limit} of {len(text)} characters are shown.]"


def _tail(text: str, limit: int, subject: str) -> str:
    """`text` as it is, or its last `limit` characters with a note: the end of a test run holds the failures."""
    text = text.strip()
    if len(text) <= limit:
        return text
    return f"[{subject} cut: the last {limit} of {len(text)} characters are shown.]\n{text[-limit:].lstrip()}"
