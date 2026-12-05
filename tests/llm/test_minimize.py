"""What reaches a model provider: a tool result is cut before it is redacted, and sensitive data never gets through
(moved from the specialist tests of the old job runner)."""
from __future__ import annotations

import json
import unittest

from batonworks.hub.results.shape import SUMMARY_REDACTION_MARGIN
from batonworks.llm.loop import minimize_model_content

LIMIT = 500


class MinimizeTest(unittest.TestCase):
    def test_the_redactor_never_sees_more_than_the_limit_plus_its_margin(self) -> None:
        seen: list[int] = []

        def redactor(text: str) -> str:
            seen.append(len(text))
            return text

        out = minimize_model_content("line of log text " * 100_000, limit=LIMIT, redactor=redactor)
        self.assertEqual(len(out), LIMIT)
        self.assertLessEqual(max(seen), LIMIT + SUMMARY_REDACTION_MARGIN)

    def test_a_secret_cut_by_the_limit_is_still_redacted(self) -> None:
        secret = "sk-" + "a" * 40
        text = "x " * ((LIMIT - 10) // 2) + secret + " tail" * 2000
        self.assertNotIn("sk-aaaa", minimize_model_content(text, limit=LIMIT))

    def test_sensitive_fields_and_emails_are_removed_from_a_large_json_result(self) -> None:
        rows = [{"id": i, "password": "p4ss", "note": f"mail user{i}@corp.test now"} for i in range(5000)]
        out = minimize_model_content(json.dumps({"rows": rows}), limit=2000)
        self.assertNotIn("p4ss", out)
        self.assertNotIn("@corp.test", out)
        self.assertIn("[REDACTED_EMAIL]", out)

    def test_small_text_is_unchanged_apart_from_redaction(self) -> None:
        self.assertEqual(minimize_model_content("plain text", limit=LIMIT), "plain text")


if __name__ == "__main__":
    unittest.main()
