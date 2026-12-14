"""tool_meta: the read-only check for tools, as objects and as dicts (moved from server.py)."""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from batonworks.core.tool_meta import (
    CACHE_SYNC_TOOLS, CONTINUE_REFRESH_TOOLS, forces_a_sync, is_read_only_tool, may_read_in_a_run,
)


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


class CacheSyncToolsTest(unittest.TestCase):
    def test_a_read_run_may_use_read_only_tools_and_cache_sync_tools_only(self) -> None:
        read_only = SimpleNamespace(name="jira__read_ticket", annotations=SimpleNamespace(read_only_hint=True))
        sync = SimpleNamespace(name="pr__get_pr_file_changes", annotations=SimpleNamespace(read_only_hint=False))
        export = SimpleNamespace(name="logs__export_openobserve_logs", annotations=SimpleNamespace(read_only_hint=False))
        bulk = {"name": "pr__sync_my_open_prs", "annotations": {"readOnlyHint": False}}
        self.assertEqual([may_read_in_a_run(tool) for tool in (read_only, sync, export, bulk)], [True, True, False, False])

    def test_a_forced_sync_is_any_value_but_false_of_force_or_refresh(self) -> None:
        for arguments in (None, {}, {"issue_key": "EX-1"}, {"force": False}, {"refresh": False}):
            with self.subTest(arguments=arguments):
                self.assertFalse(forces_a_sync(arguments))
        for arguments in ({"force": True}, {"force": "true"}, {"force": 1}, {"refresh": True}):
            with self.subTest(arguments=arguments):
                self.assertTrue(forces_a_sync(arguments))

    def test_cache_sync_names_match_exposed_tool_names(self) -> None:
        hub = json.loads((Path(__file__).resolve().parents[2] / "config" / "hub.example.json").read_text(encoding="utf-8"))
        exposed = {tool["exposeAs"] for feature in hub["features"].values() for tool in feature["tools"]}
        self.assertLessEqual(CACHE_SYNC_TOOLS, exposed)

    def test_a_continuation_may_add_the_cache_syncs_and_the_freshness_probe_an_agent_never_gets(self) -> None:
        self.assertEqual(CONTINUE_REFRESH_TOOLS, CACHE_SYNC_TOOLS | {"pr__get_pr_sync_status"})
        self.assertNotIn("pr__get_pr_sync_status", CACHE_SYNC_TOOLS)


if __name__ == "__main__":
    unittest.main()
