from __future__ import annotations

import unittest

from batonworks.agents.roster import READERS
from batonworks.core.config import HUB_ROOT


def _prompt(agent: str) -> str:
    """The skill file of an agent."""
    return (HUB_ROOT / "skills" / f"{agent}.md").read_text(encoding="utf-8")


class AgentPromptsTest(unittest.TestCase):
    def test_ticket_prompt_reads_the_cache_before_syncing(self) -> None:
        prompt = _prompt("ticket")
        self.assertLess(prompt.index("jira__read_ticket"), prompt.index("jira__sync_ticket"))
        self.assertIn("only when the ticket is not cached", prompt)
        self.assertIn("`force=true` only when the user explicitly asked", prompt)
        self.assertNotIn("sync it to the documented encrypted local cache and read it", prompt)

    def test_runtime_prompt_reads_ai_context_before_remote_queries(self) -> None:
        prompt = _prompt("runtime")
        self.assertLess(prompt.index("logs__list_ai_context_snapshots"), prompt.index("Query OpenObserve"))

    def test_every_reader_prompt_forbids_repeats_and_warm_up_health_checks(self) -> None:
        for agent in READERS:
            with self.subTest(agent=agent):
                prompt = _prompt(agent)
                self.assertIn("Never repeat an identical", prompt)
                self.assertIn("only after a real call failed", prompt)


if __name__ == "__main__":
    unittest.main()
