"""tool_meta: the read-only check for tools, as objects and as dicts (moved from server.py)."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from batonworks.core.tool_meta import (
    TOOL_META_KEY, entity_arguments, forces_a_sync, is_cache_refresh, is_freshness, is_probe, is_read_only_tool, may_read_in_a_run,
    tool_meaning,
)


def described(read_only: bool, **meaning):
    return SimpleNamespace(annotations=SimpleNamespace(read_only_hint=read_only), meta={TOOL_META_KEY: meaning})


class IsReadOnlyToolTest(unittest.TestCase):
    def test_a_read_only_hint_on_an_object_is_read_only(self) -> None:
        self.assertTrue(is_read_only_tool(SimpleNamespace(annotations=SimpleNamespace(read_only_hint=True))))

    def test_the_hint_must_be_exactly_true(self) -> None:
        self.assertFalse(is_read_only_tool(SimpleNamespace(annotations=SimpleNamespace(read_only_hint="true"))))

    def test_without_annotations_a_tool_is_not_read_only(self) -> None:
        self.assertFalse(is_read_only_tool(SimpleNamespace(annotations=None)))
        self.assertFalse(is_read_only_tool(SimpleNamespace()))

    def test_dict_form_accepts_both_key_spellings(self) -> None:
        self.assertTrue(is_read_only_tool({"annotations": {"readOnlyHint": True}}))
        self.assertTrue(is_read_only_tool({"annotations": {"read_only_hint": True}}))
        self.assertFalse(is_read_only_tool({"annotations": {"readOnlyHint": False}}))
        self.assertFalse(is_read_only_tool({}))


class ToolMeaningTest(unittest.TestCase):
    def test_a_read_run_may_use_read_only_tools_and_cache_refreshes_only(self) -> None:
        read_only = described(True, kind="read")
        refresh = described(False, kind="read", writes="local_cache")
        export = described(False, kind="write", writes="local_files")
        bulk = {"annotations": {"readOnlyHint": False}, "_meta": {TOOL_META_KEY: {"kind": "cache_sync", "writes": "local_files"}}}
        plain = SimpleNamespace(annotations=SimpleNamespace(read_only_hint=False))
        self.assertEqual([may_read_in_a_run(tool) for tool in (read_only, refresh, export, bulk, plain)], [True, True, False, False, False])

    def test_the_meaning_is_read_from_object_or_dict_meta_and_is_empty_otherwise(self) -> None:
        self.assertEqual(tool_meaning(described(True, kind="list")), {"kind": "list"})
        self.assertEqual(tool_meaning({"_meta": {TOOL_META_KEY: {"kind": "read"}}}), {"kind": "read"})
        for tool in (SimpleNamespace(), {}, {"_meta": {TOOL_META_KEY: "bad"}}, SimpleNamespace(meta=None)):
            self.assertEqual(tool_meaning(tool), {})

    def test_freshness_probe_and_entities_come_from_the_meaning(self) -> None:
        self.assertTrue(is_freshness({"freshness": True}))
        self.assertFalse(is_freshness({"writes": "local_cache"}))
        self.assertFalse(is_cache_refresh({"freshness": True}))
        self.assertTrue(is_probe({"kind": "check"}))
        self.assertTrue(is_probe({"kind": "list", "probe": True}))
        self.assertFalse(is_probe({"kind": "list"}))
        self.assertEqual(entity_arguments({"entities": {"path": "file_path", "project": "project"}}),
                         {"file_path": "path", "project": "project"})
        self.assertEqual(entity_arguments({}), {})

    def test_a_forced_sync_is_any_value_but_false_of_force_or_refresh(self) -> None:
        for arguments in (None, {}, {"issue_key": "EX-1"}, {"force": False}, {"refresh": False}):
            with self.subTest(arguments=arguments):
                self.assertFalse(forces_a_sync(arguments))
        for arguments in ({"force": True}, {"force": "true"}, {"force": 1}, {"refresh": True}):
            with self.subTest(arguments=arguments):
                self.assertTrue(forces_a_sync(arguments))


if __name__ == "__main__":
    unittest.main()
