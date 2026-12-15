"""normalize_result: every child result as a `batonworks.result/v1` envelope (spec 016, P5, T051)."""
from __future__ import annotations

import unittest

from mcp.types import CallToolResult, TextContent

from batonworks.core.child_protocol import envelope_summary, normalize_result


def text_result(text: str, *, error: bool = False, structured=None) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)] if text else [], is_error=error,
                          structured_content=structured)


NATIVE = {"schema": "batonworks.result/v1", "status": "partial", "data": {"rows": [1, 2]},
          "evidence": [{"id": "E1", "type": "row", "ref": "db:orders#1"}],
          "page": {"returned": 2, "total": 9, "next_cursor": "c2", "ref": "r-1"}}


class NormalizeResultTest(unittest.TestCase):
    def test_a_native_envelope_is_kept_and_its_evidence_ids_carry_the_server(self) -> None:
        envelope = normalize_result(text_result("2 rows", structured=NATIVE), "sql-child")
        self.assertEqual((envelope["status"], envelope["page"], envelope["data"]), ("partial", NATIVE["page"], {"rows": [1, 2]}))
        self.assertEqual(envelope["evidence"][0]["id"], "sql-child:E1")
        self.assertEqual(NATIVE["evidence"][0]["id"], "E1")  # the child's result is not changed

    def test_a_plain_text_result_is_wrapped_as_ok_and_an_empty_one_as_empty(self) -> None:
        self.assertEqual(normalize_result(text_result("item 1"), "c"), {"schema": "batonworks.result/v1", "status": "ok"})
        self.assertEqual(normalize_result(text_result(""), "c")["status"], "empty")

    def test_an_error_result_gives_status_error_with_a_kind(self) -> None:
        cases = {"Error: access denied for this project": "no_access", "Ticket AB-1 is not synced yet": "cache_missing",
                 "the setting is not configured": "not_configured", "request timed out": "timeout", "boom": "upstream"}
        for text, kind in cases.items():
            with self.subTest(text=text):
                envelope = normalize_result(text_result(text, error=True), "c")
                self.assertEqual((envelope["status"], envelope["error"]["kind"]), ("error", kind))
                self.assertLessEqual(len(envelope["error"]["message"]), 500)

    def test_a_truncation_note_gives_a_page_with_an_unknown_total(self) -> None:
        envelope = normalize_result(text_result("a\nb\n[truncated: 40 more lines]"), "c")
        self.assertEqual((envelope["status"], envelope["page"]), ("partial", {"returned": 3, "total": None}))

    def test_an_invalid_native_envelope_is_wrapped_like_a_plain_result(self) -> None:
        bad = {"schema": "batonworks.result/v1", "status": "maybe"}
        self.assertEqual(normalize_result(text_result("x", structured=bad), "c"), {"schema": "batonworks.result/v1", "status": "ok"})

    def test_the_summary_keeps_status_page_error_kind_and_evidence_ids_never_data(self) -> None:
        summary = envelope_summary(normalize_result(text_result("2 rows", structured=NATIVE), "sql-child"))
        self.assertEqual(summary, {"status": "partial", "evidence": ["sql-child:E1"], "page": NATIVE["page"]})
        failed = envelope_summary(normalize_result(text_result("access denied", error=True), "c"))
        self.assertEqual(failed, {"status": "error", "error_kind": "no_access"})


if __name__ == "__main__":
    unittest.main()
