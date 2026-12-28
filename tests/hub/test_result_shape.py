from __future__ import annotations

import unittest
from typing import Any

from mcp.types import CallToolResult, EmbeddedResource, ImageContent, TextContent, TextResourceContents

from batonworks.hub.results.shape import (
    is_condensable, parse_page_args, redact_tool_result, with_condensed_meta, without_bare_envelope,
)

_SCHEMA: dict[str, Any] = {"type": "object", "properties": {"n": {"type": "integer"}}}


def _text_result(text: str = "hello", **extra: Any) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], **extra)


class IsCondensableTest(unittest.TestCase):
    def test_plain_text_result_without_schema_is_condensable(self) -> None:
        self.assertTrue(is_condensable(None, _text_result()))

    def test_tool_with_output_schema_is_not_condensable(self) -> None:
        self.assertFalse(is_condensable(_SCHEMA, _text_result()))

    def test_result_with_structured_content_is_not_condensable(self) -> None:
        result = _text_result(structured_content={"n": 1})
        self.assertFalse(is_condensable(None, result))

    def test_a_result_envelope_does_not_stop_condensing(self) -> None:
        result = _text_result(structured_content={"schema": "batonworks.result/v1", "status": "ok"})
        self.assertTrue(is_condensable(None, result), "condensing changes only the text blocks")

    def test_result_with_non_text_block_is_not_condensable(self) -> None:
        result = CallToolResult(
            content=[
                TextContent(type="text", text="chart"),
                ImageContent(type="image", data="AAAA", mimeType="image/png"),
            ],
        )
        self.assertFalse(is_condensable(None, result))

    def test_error_result_is_not_condensable(self) -> None:
        self.assertFalse(is_condensable(None, _text_result(is_error=True)))


class WithoutBareEnvelopeTest(unittest.TestCase):
    BARE = {"schema": "batonworks.result/v1", "status": "ok"}

    def test_an_envelope_without_data_gives_way_to_the_text(self) -> None:
        shaped = without_bare_envelope(None, _text_result("45 columns", structured_content=self.BARE))
        self.assertIsNone(shaped.structured_content, "Claude Code shows the model only structuredContent when present")
        self.assertEqual(shaped.content[0].text, "45 columns")

    def test_every_other_result_is_unchanged(self) -> None:
        cases = {
            "data": (None, _text_result(structured_content={**self.BARE, "data": {"rows": []}})),
            "own shape": (None, _text_result(structured_content={"n": 1})),
            "output schema": (_SCHEMA, _text_result(structured_content=self.BARE)),
            "no text": (None, _text_result(" ", structured_content=self.BARE)),
            "plain": (None, _text_result()),
        }
        for label, (schema, result) in cases.items():
            with self.subTest(label):
                self.assertIs(without_bare_envelope(schema, result), result)


class WithCondensedMetaTest(unittest.TestCase):
    def test_content_is_identical_after_marking(self) -> None:
        original = _text_result("line one")
        marked = with_condensed_meta(original, "r-abc", 2, 9)
        self.assertEqual(marked.content, original.content)

    def test_existing_meta_keys_survive(self) -> None:
        original = _text_result(meta={"progressToken": "p-1"})
        marked = with_condensed_meta(original, "r-abc", 2, 9)
        self.assertEqual(marked.meta["progressToken"], "p-1")
        self.assertEqual(
            marked.meta["batonworks/condensed"],
            {"result_id": "r-abc", "kept": 2, "total": 9},
        )

    def test_input_result_is_not_mutated(self) -> None:
        original = _text_result(meta={"progressToken": "p-1"})
        with_condensed_meta(original, "r-abc", 2, 9)
        self.assertEqual(original.meta, {"progressToken": "p-1"})


class ParsePageArgsTest(unittest.TestCase):
    def _parse(self, arguments: dict[str, Any]) -> tuple[int, int] | str:
        return parse_page_args(arguments, default_offset=0, default_limit=20000)

    def test_missing_keys_use_defaults(self) -> None:
        self.assertEqual(self._parse({}), (0, 20000))

    def test_integers_are_accepted(self) -> None:
        self.assertEqual(self._parse({"offset": 5, "limit": 10}), (5, 10))

    def test_digit_strings_are_accepted(self) -> None:
        self.assertEqual(self._parse({"offset": "7", "limit": "3"}), (7, 3))

    def test_list_value_is_rejected_and_named(self) -> None:
        error = self._parse({"limit": [1]})
        self.assertIsInstance(error, str)
        self.assertIn("limit", error)

    def test_dict_value_is_rejected_and_named(self) -> None:
        error = self._parse({"offset": {"n": 1}})
        self.assertIsInstance(error, str)
        self.assertIn("offset", error)

    def test_letters_are_rejected(self) -> None:
        error = self._parse({"offset": "abc"})
        self.assertIsInstance(error, str)
        self.assertIn("offset", error)

    def test_non_ascii_digits_are_rejected(self) -> None:
        self.assertIsInstance(self._parse({"limit": "²"}), str)

    def test_negative_offset_is_rejected(self) -> None:
        error = self._parse({"offset": -1})
        self.assertIsInstance(error, str)
        self.assertIn("offset", error)

    def test_zero_limit_is_rejected(self) -> None:
        error = self._parse({"limit": 0})
        self.assertIsInstance(error, str)
        self.assertIn("limit", error)

    def test_booleans_are_rejected(self) -> None:
        self.assertIn("offset", self._parse({"offset": True}))
        self.assertIn("limit", self._parse({"limit": True}))


def _mask(text: str) -> str:
    return text.replace("hunter2", "[REDACTED]")


class RedactToolResultTest(unittest.TestCase):
    """B6: structured content and embedded resource text are redacted like text blocks."""

    def test_text_blocks_are_redacted(self) -> None:
        out = redact_tool_result(_text_result("pw hunter2"), _mask)
        self.assertEqual(out.content[0].text, "pw [REDACTED]")

    def test_structured_content_strings_are_redacted_at_any_depth(self) -> None:
        result = _text_result("ok", structured_content={"a": "hunter2", "b": [{"c": "x hunter2"}, 3], "n": 1})
        out = redact_tool_result(result, _mask)
        self.assertEqual(out.structured_content, {"a": "[REDACTED]", "b": [{"c": "x [REDACTED]"}, 3], "n": 1})
        self.assertEqual(result.structured_content["a"], "hunter2")

    def test_embedded_resource_text_is_redacted(self) -> None:
        resource = EmbeddedResource(
            type="resource", resource=TextResourceContents(uri="file:///a.txt", text="token hunter2"),
        )
        out = redact_tool_result(CallToolResult(content=[resource]), _mask)
        self.assertEqual(out.content[0].resource.text, "token [REDACTED]")

    def test_a_clean_result_is_returned_unchanged(self) -> None:
        result = _text_result("fine", structured_content={"a": "fine"})
        self.assertIs(redact_tool_result(result, _mask), result)


if __name__ == "__main__":
    unittest.main()
