"""In-memory cache for original, un-condensed tool results.

Kept in memory only (LRU + TTL). Never written to disk.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Sequence
from typing import Any


CHILD_PAGE_PREFIX = "f"


class FullResultStore:
    """Originals of condensed results, in memory only (LRU + TTL). Never written to disk."""

    def __init__(
        self,
        max_entries: int,
        ttl_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        max_bytes: int | None = None,
    ) -> None:
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self.clock = clock
        self.max_bytes = max_bytes
        self._entries: OrderedDict[str, tuple[float, str, int]] = OrderedDict()
        self._total_bytes = 0
        # A lookup runs on a worker thread while the event loop may `put`: the lock covers the entry table only,
        # never a search, so the loop never waits on a slow filter.
        self._lock = threading.Lock()

    def put(self, text: str, prefix: str = "r") -> str | None:
        """Store an original result and return its ID, evicting expired and LRU items.

        With max_bytes set, the oldest entries go first until the stored UTF-8 bytes fit.
        Returns None, and changes nothing, when the entry alone is larger than max_bytes or no entry fits.
        """
        size = len(text.encode("utf-8"))
        if self.max_entries < 1 or (self.max_bytes is not None and size > self.max_bytes):
            return None
        with self._lock:
            now = self.clock()
            self._evict_expired(now)
            while len(self._entries) >= self.max_entries:
                self._drop_oldest()
            while self.max_bytes is not None and self._entries and self._total_bytes + size > self.max_bytes:
                self._drop_oldest()
            result_id = f"{prefix}-{secrets.token_hex(6)}"
            self._entries[result_id] = (now + self.ttl_seconds, text, size)
            self._total_bytes += size
            return result_id

    def put_child_page(self, server_id: str, ref: str, cursor: str) -> str | None:
        """Remember where a child's next page is (`baton_fetch` with `ref` and `cursor`); its ID starts with `f-`."""
        return self.put(json.dumps({"server": server_id, "ref": ref, "cursor": cursor}), prefix=CHILD_PAGE_PREFIX)

    def child_page(self, result_id: str) -> dict[str, str] | None:
        """The child page an `f-` ID names, or None when it is unknown or expired."""
        text = self._get(result_id) if result_id.startswith(f"{CHILD_PAGE_PREFIX}-") else None
        return json.loads(text) if text is not None else None

    def page(self, result_id: str, offset: int = 0, limit: int = 20000) -> dict[str, Any] | None:
        """Return a page of text for the given result_id, or None if unknown/expired."""
        text = self._get(result_id)
        if text is None:
            return None
        return _slice_page(result_id, text, offset, limit)

    def search(
        self,
        result_id: str,
        *,
        contains: str | None = None,
        regex: str | None = None,
        fields: Sequence[str] | None = None,
        offset: int = 0,
        limit: int = 20000,
        regex_line_chars: int | None = None,
    ) -> dict[str, Any] | None:
        """Filter a stored result by substring/regex or JSON field projection, then page.

        A regex runs on at most `regex_line_chars` characters of one line or row (None: no cap); the answer says
        how many were cut. A pattern with nested quantifiers raises ValueError before any match runs.
        """
        match = _Matcher(contains.casefold() if contains else None, _compile_regex(regex), regex_line_chars)
        text = self._get(result_id)
        if text is None:
            return None
        field_tuple = tuple(item for item in (fields or ()) if isinstance(item, str) and item)
        filtered = _filter_json_records(text, match, field_tuple)
        if filtered is None:
            filtered = _filter_plain_text(text, match)
        return _slice_page(result_id, filtered, offset, limit)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._total_bytes = 0

    def _get(self, result_id: str) -> str | None:
        with self._lock:
            now = self.clock()
            entry = self._entries.get(result_id)
            if entry is None:
                return None
            expires_at, text, _ = entry
            if expires_at <= now:
                self._remove(result_id)
                return None
            self._entries.move_to_end(result_id)
            return text

    def _evict_expired(self, now: float) -> None:
        expired = [rid for rid, entry in self._entries.items() if entry[0] <= now]
        for rid in expired:
            self._remove(rid)

    def _drop_oldest(self) -> None:
        self._remove(next(iter(self._entries)))

    def _remove(self, result_id: str) -> None:
        _, _, size = self._entries.pop(result_id)
        self._total_bytes -= size


def _slice_page(result_id: str, text: str, offset: int, limit: int) -> dict[str, Any]:
    total_chars = len(text)
    offset = max(0, offset)
    limit = max(1, limit)
    chunk = text[offset:offset + limit] if offset < total_chars else ""
    next_offset = offset + len(chunk) if offset + len(chunk) < total_chars else None
    return {
        "result_id": result_id,
        "offset": offset,
        "limit": limit,
        "total_chars": total_chars,
        "text": chunk,
        "next_offset": next_offset,
    }


def _compile_regex(regex: str | None) -> re.Pattern[str] | None:
    if not regex:
        return None
    try:
        compiled = re.compile(regex, re.IGNORECASE)
    except re.error as exc:
        raise ValueError(f"Invalid regex: {exc}") from exc
    if has_nested_quantifier(regex):
        raise ValueError(
            "Refused: the regex has a quantified group that contains a quantifier (nested quantifiers such as "
            "(a+)+ or (.*)*), which can backtrack without end. Rewrite it without nesting, or use 'contains'."
        )
    return compiled


_GROUP_QUANTIFIER = re.compile(r"[*+]|\{\d*,\d*\}")


def _quantifier_at(pattern: str, index: int) -> int:
    """Length of an unbounded or ranged quantifier (`*`, `+`, `{n,}`, `{n,m}`) at `index`; 0 when there is none."""
    found = _GROUP_QUANTIFIER.match(pattern, index)
    return found.end() - index if found else 0


def _class_end(pattern: str, index: int) -> int:
    """Index just past the character class that starts at `index` (`[`)."""
    index += 1
    if pattern[index:index + 1] == "^":
        index += 1
    if pattern[index:index + 1] == "]":
        index += 1
    while index < len(pattern) and pattern[index] != "]":
        index += 2 if pattern[index] == "\\" else 1
    return index + 1


def has_nested_quantifier(pattern: str) -> bool:
    """True when a group that holds a quantifier is itself quantified, like (a+)+, (a*)*, (.*)+ or a word group repeated with +.

    A conservative scan, not a proof: it ignores alternation overlap such as (a|a)+ and cannot see every
    ambiguous pattern, so a pattern it accepts can still backtrack badly. It may also refuse a harmless one.
    """
    holds: list[bool] = []  # per open group: does its body contain a quantifier?
    index = 0
    while index < len(pattern):
        char = pattern[index]
        step = _quantifier_at(pattern, index)
        if char == "\\":
            index += 2
        elif char == "[":
            index = _class_end(pattern, index)
        elif char == "(":
            holds.append(False)
            index += 1
        elif char == ")" and holds:
            body_has = holds.pop()
            outer = _quantifier_at(pattern, index + 1)
            if body_has and outer:
                return True
            if holds and (body_has or outer):
                holds[-1] = True
            index += 1 + outer
        else:
            if step and holds:
                holds[-1] = True
            index += max(step, 1)
    return False


class _Matcher:
    """The substring and regex filters of one search, and how many lines or rows the regex saw only in part."""

    def __init__(self, needle: str | None, pattern: re.Pattern[str] | None, line_chars: int | None) -> None:
        self.needle = needle
        self.pattern = pattern
        self.line_chars = line_chars
        self.cut = 0

    def active(self) -> bool:
        return bool(self.needle or self.pattern)

    def matches(self, blob: str) -> bool:
        if self.needle and self.needle not in blob.casefold():
            return False
        if self.pattern is None:
            return True
        if self.line_chars is not None and len(blob) > self.line_chars:
            blob = blob[:self.line_chars]
            self.cut += 1
        return self.pattern.search(blob) is not None

    def cut_note(self) -> str:
        what = "line" if self.cut == 1 else "lines or rows"
        return f"[the regex saw only the first {self.line_chars} characters of {self.cut} {what}; use 'contains' for the rest]"


def _project_dict(row: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    if not fields:
        return row
    lower_map = {key.casefold(): key for key in row}
    projected: dict[str, Any] = {}
    for wanted in fields:
        real_key = wanted if wanted in row else lower_map.get(wanted.casefold())
        if real_key is not None:
            projected[real_key] = row[real_key]
    return projected


def _filter_list(rows: list[Any], match: _Matcher, fields: tuple[str, ...]) -> tuple[list[Any], int]:
    kept: list[Any] = []
    for row in rows:
        blob = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
        if match.matches(blob):
            kept.append(_project_dict(row, fields) if isinstance(row, dict) else row)
    return kept, len(rows)


def _filter_json_records(text: str, match: _Matcher, fields: tuple[str, ...]) -> str | None:
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None
    if isinstance(data, list):
        kept, total = _filter_list(data, match, fields)
        out: dict[str, Any] = {"matches": len(kept), "total": total, "items": kept}
        return _dump_with_cut(out, match)
    if not isinstance(data, dict):
        return None
    out = {}
    matched_any = False
    for key, value in data.items():
        if isinstance(value, list) and (not value or isinstance(value[0], dict)):
            kept, total = _filter_list(value, match, fields)
            out[key] = kept
            out[f"{key}_matched"] = f"{len(kept)}/{total}"
            matched_any = True
        elif isinstance(value, dict) and key == "related":
            rel, rel_counts = _filter_related(value, match, fields)
            out[key] = rel
            out["related_matched"] = rel_counts
            matched_any = True
        else:
            out[key] = value
    return _dump_with_cut(out, match) if matched_any else None


def _dump_with_cut(out: dict[str, Any], match: _Matcher) -> str:
    if match.cut:
        out["regex_cut"] = match.cut
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def _filter_related(
    related: dict[str, Any], match: _Matcher, fields: tuple[str, ...],
) -> tuple[dict[str, Any], dict[str, str]]:
    out: dict[str, Any] = {}
    counts: dict[str, str] = {}
    for table, rows in related.items():
        if isinstance(rows, list):
            kept, total = _filter_list(rows, match, fields)
            if kept or not match.active():
                out[table] = kept
            counts[table] = f"{len(kept)}/{total}"
    return out, counts


def _filter_plain_text(text: str, match: _Matcher) -> str:
    if not match.active():
        return text
    lines = text.splitlines()
    if len(lines) > 1:
        matched = [f"L{idx}: {line}" for idx, line in enumerate(lines, 1) if match.matches(line)]
        body = "\n".join(matched) if matched else "[0 matching lines]"
        return f"{body}\n{match.cut_note()}" if match.cut else body
    return _match_snippets(text, match)


def _regex_spans(pattern: re.Pattern[str], text: str, window: int | None) -> Iterator[tuple[int, int]]:
    """Spans of `pattern` in `text`; with `window`, each search sees at most `window` + overlap characters.

    A match that starts in one window and is longer than the overlap is missed: the price of a bounded search.
    """
    if window is None or len(text) <= window:
        yield from (match.span() for match in pattern.finditer(text))
        return
    for base in range(0, len(text), window):
        last = base + window >= len(text)
        for match in pattern.finditer(text[base:base + window + _WINDOW_OVERLAP]):
            if match.start() >= window and not last:
                break  # the next window finds it
            yield base + match.start(), base + match.end()


def _match_snippets(text: str, match: _Matcher) -> str:
    pat = match.pattern or re.compile(re.escape(match.needle or ""), re.IGNORECASE)
    window = match.line_chars if match.pattern is not None else None
    spans: list[tuple[int, int]] = []
    for first, last in _regex_spans(pat, text, window):
        start = max(0, first - 160)
        end = min(len(text), last + 200)
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], end))
        else:
            spans.append((start, end))
        if len(spans) >= 40:
            break
    if not spans:
        return "[0 matches]"
    return "\n---\n".join(text[s:e] for s, e in spans)


# Characters past a window that one regex search may still read, so a match that straddles two windows is found.
_WINDOW_OVERLAP = 256
