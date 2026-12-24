"""The server instructions are built with the instruction budget (FR-020): at most 4096 characters, starting with the
summary, listing the tools per child, and without live connection counts."""
from __future__ import annotations

from tests.helpers.fakes import plain_tool as _tool
import tempfile
import unittest
from pathlib import Path


from tests.helpers.bcp import connect
from batonworks.core.audit import AuditLog
from batonworks.core.config import HUB_ROOT, HubConfig, ServerConfig, ToolRoute
from batonworks.hub.instructions import INSTRUCTIONS_SUMMARY, NO_FLOW_SUMMARY
from batonworks.hub.server import HubRuntime, server_instructions
from batonworks.core.settings import Settings




class InstructionsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.audit = AuditLog(self.root / "audit.jsonl")
        self.addCleanup(self.audit.close)

    def runtime(self, tool_count: int = 2, long_names: bool = False) -> HubRuntime:
        """One child with `tool_count` tools; `long_names` gives them names as long as a real child's."""
        child = ServerConfig("child", "python", (), self.root, {}, (), timeout_seconds=60.0)
        names = [f"read_something_{i:02d}" if long_names else f"tool{i}" for i in range(tool_count)]
        routes = tuple(ToolRoute("feature", "child", name, f"child__{name}") for name in names)
        runtime = HubRuntime(HubConfig(self.root / "hub.json", {"child": child}, routes), self.audit, Settings())
        connect(runtime, "child", object(), {name: _tool(name) for name in names})
        return runtime

    def test_instructions_start_with_the_summary_and_list_the_tools(self) -> None:
        text = server_instructions(self.runtime(), with_jobs=False, with_flow=True)
        self.assertTrue(text.startswith(INSTRUCTIONS_SUMMARY))
        self.assertIn("- child: child__tool0, child__tool1", text)

    def test_instructions_have_no_live_connection_counts(self) -> None:
        runtime = self.runtime()
        before = server_instructions(runtime, with_jobs=True)
        runtime.clients["child"] = object()
        after = server_instructions(runtime, with_jobs=True)
        self.assertEqual(before, after)
        self.assertNotIn("connected children", after)
        self.assertNotIn("Detected siblings", after)

    def test_instructions_stay_within_the_budget_with_many_tools(self) -> None:
        text = server_instructions(self.runtime(tool_count=400), with_jobs=True, with_flow=True)
        self.assertLessEqual(len(text), 4096)
        self.assertTrue(text.startswith(INSTRUCTIONS_SUMMARY))

    def test_the_routing_table_and_the_first_common_rule_survive_the_cut_with_a_real_tool_list(self) -> None:
        text = server_instructions(self.runtime(tool_count=50, long_names=True), with_jobs=True, with_flow=True)
        rules = (HUB_ROOT / "docs" / "client-rules.md").read_text(encoding="utf-8")
        start = rules.index("## Where a request goes")
        table = [line for line in rules[start:rules.index("## Common rules")].splitlines() if line.startswith("|")]
        self.assertEqual(len(table), 11)  # the header, the rule line and nine intents
        for line in table:
            self.assertIn(line, text)
        self.assertIn("COMMON-R01", text)
        self.assertIn("flow__start", text[:512])  # Codex reads only the first 512 characters

    def test_without_a_ready_flow_the_summary_offers_none(self) -> None:
        text = server_instructions(self.runtime(), with_jobs=False)
        self.assertTrue(text.startswith(NO_FLOW_SUMMARY))
        self.assertNotIn("flow__start", NO_FLOW_SUMMARY)
        self.assertIn("No flow is configured", text[:512])  # Codex reads only the first 512 characters
        self.assertNotIn("hub__submit_issue starts", text)

    def test_a_cut_rules_section_names_client_rules_not_the_tool_list(self) -> None:
        text = server_instructions(self.runtime(), with_jobs=True)
        self.assertRegex(text, r"\+\d+ more lines in docs/client-rules\.md$")
        self.assertNotIn("see tools/list", text)


if __name__ == "__main__":
    unittest.main()
