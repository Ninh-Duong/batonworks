"""A reader agent is told the common rules, then its child's rules and skills, then its own role (spec 015)."""
from __future__ import annotations

import unittest

from batonworks.agents.roster import CHILD_FAMILIES, READERS, load_roster
from batonworks.agents.rules import RUN_NOTE, reader_rules
from batonworks.core.config import CONTRACTS_ROOT, HUB_ROOT
from batonworks.core.rule_files import child_contract, common_rules, family_servers

FIRST_RULE = {"logs": "LOGS-R01", "jira": "JIRA-R01", "pr": "PR-R01", "source": "SRC-R01", "sql": "SQL-R01"}


class ReaderRulesTest(unittest.TestCase):
    def test_every_tool_family_has_a_child_with_rules_and_skills(self) -> None:
        self.assertEqual(set(family_servers()), set(CHILD_FAMILIES))
        for server_id in family_servers().values():
            self.assertTrue((CONTRACTS_ROOT / server_id / "rules.md").is_file())

    def test_a_reader_prompt_is_the_common_rules_then_its_childs_rules_and_skills_then_its_role(self) -> None:
        roster = load_roster()
        for name in READERS:
            with self.subTest(agent=name):
                spec = roster[name]
                prompt = spec.prompt
                order = [prompt.index("COMMON-R01"), prompt.index(RUN_NOTE), prompt.index(FIRST_RULE[spec.family]), prompt.index("## Tools")]
                self.assertEqual(order, sorted(order))
                self.assertTrue(prompt.endswith((HUB_ROOT / "skills" / f"{name}.md").read_text(encoding="utf-8").split("---\n", 2)[2].strip("\n")))

    def test_a_reader_prompt_never_holds_another_childs_rules_or_a_setup_page(self) -> None:
        for name in READERS:
            with self.subTest(agent=name):
                spec = load_roster()[name]
                others = [rule for family, rule in FIRST_RULE.items() if family != spec.family]
                self.assertTrue(all(rule not in spec.prompt for rule in others))

    def test_an_agent_that_uses_no_childs_tools_keeps_its_own_prompt(self) -> None:
        for name in ("planner", "analyst", "test", "writer", "code-reviewer"):
            with self.subTest(agent=name):
                self.assertNotIn("COMMON-R01", load_roster()[name].prompt)
        self.assertEqual((reader_rules(()), reader_rules(("kb",))), ("", ""))  # `kb` is the knowledge base, not a child

    def test_the_loaders_return_the_rule_files_whole(self) -> None:
        self.assertIn("COMMON-R17", common_rules())
        self.assertNotIn("README.md", common_rules())
        self.assertEqual(child_contract("no-such-child"), "")
        self.assertTrue(child_contract("mcp-jira-sync").startswith("# Jira Ticket Sync MCP rules"))


if __name__ == "__main__":
    unittest.main()
