"""scripts/check_rules.py keeps the rule files in one shape: unique IDs, valid references, no copies, no child-owned numbers."""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

HUB_ROOT = Path(__file__).resolve().parents[2]
COMMON = (
    "# Common rules\n\n"
    "- **COMMON-R01** MUST call the planning tool before any child tool and pass the plan identifier with every call.\n"
    "- **COMMON-R02** NEVER repeat an identical call within one task because the result is already known.\n"
)
LOGS = "# Logs rules\n\n- **LOGS-R01** MUST read exports only through the snapshot tools and NEVER open the files by hand.\n"
BLOCK = "<!-- common:start -->\n{}<!-- common:end -->\n"


def load_check_rules():
    spec = importlib.util.spec_from_file_location("check_rules", HUB_ROOT / "scripts" / "check_rules.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class CheckRulesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = load_check_rules()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.write("rules/common.md", COMMON)
        self.write("contracts/mcp-server-logs/rules.md", LOGS)
        self.write("docs/client-rules.md", "# Client\n\n" + BLOCK.format(COMMON.split("\n", 2)[2]))
        self.write("playbooks/rcid-bug.md", "---\nid: rcid-bug\n---\n# Goal\n\nRules: COMMON-R01, LOGS-R01\n")

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def problems(self) -> list[str]:
        return self.rules.all_problems(self.root)

    def assertProblem(self, text: str) -> None:
        found = self.problems()
        self.assertTrue(any(text in line for line in found), found)

    def test_the_repository_passes(self) -> None:
        self.assertEqual(self.rules.all_problems(HUB_ROOT), [])

    def test_a_good_tree_passes(self) -> None:
        self.assertEqual(self.problems(), [])

    def test_a_duplicate_id_fails(self) -> None:
        self.write("contracts/mcp-server-logs/rules.md", LOGS + "- **LOGS-R01** NEVER do the other thing in some other way at all.\n")
        self.assertProblem("duplicate rule ID LOGS-R01")

    def test_a_malformed_id_or_a_rule_without_must_or_never_fails(self) -> None:
        self.write("contracts/mcp-server-logs/rules.md", LOGS + "- **LOGS-R1** MUST be two digits.\n- **LOGS-R02** Is a wish, not a rule.\n")
        self.assertProblem("LOGS-R1")
        self.assertProblem("LOGS-R02")

    def test_an_id_with_the_wrong_prefix_fails(self) -> None:
        self.write("contracts/mcp-server-logs/rules.md", "- **JIRA-R01** MUST be in the Jira folder only.\n")
        self.assertProblem("JIRA-R01")

    def test_an_unknown_reference_fails(self) -> None:
        self.write("playbooks/rcid-bug.md", "# Goal\n\nRules: COMMON-R01, LOGS-R09\n")
        self.assertProblem("unknown rule LOGS-R09")

    def test_a_copied_rule_sentence_fails_and_names_both_files(self) -> None:
        self.write("playbooks/rcid-bug.md", "# Goal\n\nNever repeat an identical call within one task\nbecause the result is already known.\n")
        self.assertProblem("playbooks/rcid-bug.md copies COMMON-R02")

    def test_a_short_sentence_may_repeat(self) -> None:
        self.write("playbooks/rcid-bug.md", "# Goal\n\nMust call the planning tool.\n")
        self.assertEqual(self.problems(), [])

    def test_a_child_owned_number_in_prose_fails_but_not_in_frontmatter_or_the_workflow(self) -> None:
        self.write("playbooks/rcid-bug.md", "---\nmax_limit: 200\n---\n# Goal\n\n```workflow\n{\"limit\": 50}\n```\n")
        self.assertEqual(self.problems(), [])
        self.write("playbooks/rcid-bug.md", "# Goal\n\nSearch at most 200 lines of source.\n")
        self.assertProblem("playbooks/rcid-bug.md:3")
        self.write("playbooks/rcid-bug.md", "# Goal\n\nStart with `limit` 50 rows.\n")
        self.assertProblem("playbooks/rcid-bug.md:3")

    def test_a_differing_common_block_fails_and_write_repairs_it(self) -> None:
        self.write("docs/client-rules.md", "# Client\n\n" + BLOCK.format("- stale\n"))
        self.assertProblem("common block")
        self.rules.write_common_block(self.root)
        self.assertEqual(self.problems(), [])

    def test_a_child_folder_without_its_four_files_or_its_prefix_fails(self) -> None:
        self.write("config/hub.example.json", '{"servers": {"mcp-server-logs": {}, "mcp-new": {}}}')
        self.assertProblem("contracts/mcp-server-logs/skills.md is missing")
        self.assertProblem("contracts/mcp-server-logs/manifest.json is missing")
        self.assertProblem("mcp-new has no ID prefix")
        self.assertProblem("contracts/mcp-new/rules.md is missing")
        self.write("config/hub.example.json", '{"servers": {"mcp-server-logs": {}}, "features": {"logs": {"tools": '
                                              '[{"server": "mcp-server-logs", "name": "query_logs"}]}}}')
        self.write("contracts/mcp-server-logs/skills.md", "# Skills\n")
        self.write("contracts/mcp-server-logs/setup.md", "# Setup\n")
        self.write("contracts/mcp-server-logs/manifest.json", '{"schema": "batonworks.describe/v1", "protocol": "1.0", '
                                                              '"domain": "logs", "tools": {"query_logs": {"kind": "search"}}}')
        self.assertEqual(self.problems(), [])


if __name__ == "__main__":
    unittest.main()
