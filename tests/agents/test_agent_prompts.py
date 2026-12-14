from __future__ import annotations

import json
import unittest

from batonworks.agents.roster import CHILD_FAMILIES, READERS, load_roster
from batonworks.core.config import HUB_ROOT

NEVER_OFFERED_TO_A_READER = ("pr__get_pr_sync_status", "pr__sync_my_open_prs", "logs__export_openobserve_logs")


def _prompt(agent: str) -> str:
    """The skill file of an agent."""
    return (HUB_ROOT / "skills" / f"{agent}.md").read_text(encoding="utf-8")


class AgentPromptsTest(unittest.TestCase):
    """What a reader is told is the rules in front of its role (`agents/rules.py`); its skill file keeps the role only."""

    def test_the_ticket_prompt_reads_the_cache_before_syncing(self) -> None:
        prompt = load_roster()["ticket"].prompt
        self.assertIn("only when the read says the ticket is not cached", prompt)  # JIRA-R01
        self.assertLess(prompt.index("`jira__read_ticket` first"), prompt.index("call `jira__sync_ticket` only"))

    def test_no_reader_skill_offers_a_forced_download_and_the_rules_forbid_it(self) -> None:
        # agents/readers.py refuses `force=true` and `refresh=true` inside a run: the role text must not offer them
        for agent in READERS:
            with self.subTest(agent=agent):
                self.assertNotRegex(_prompt(agent), r"(?:force|refresh)=true")
                self.assertIn("NEVER force a full re-download", load_roster()[agent].prompt)  # COMMON-R07

    def test_a_reader_prompt_names_no_tool_the_reader_is_never_offered(self) -> None:
        for agent in READERS:
            with self.subTest(agent=agent):
                for name in NEVER_OFFERED_TO_A_READER:
                    self.assertNotIn(name, _prompt(agent))

    def test_the_runtime_prompt_reads_ai_context_before_remote_queries(self) -> None:
        prompt = load_roster()["runtime"].prompt
        self.assertLess(prompt.index("`logs__list_ai_context_snapshots`"), prompt.index("query OpenObserve or Seq only when"))  # LOGS-R02

    def test_the_runtime_prompt_points_to_no_file_it_cannot_read(self) -> None:
        # the Runtime agent has `logs__*` and `kb__*` only: `playbooks/` is for AI clients, and the window is never widened
        prompt = _prompt("runtime")
        self.assertNotIn("playbooks/", prompt)
        self.assertNotIn("widen the window one step", prompt)

    def test_every_reader_prompt_forbids_repeats_and_warm_up_health_checks(self) -> None:
        for agent in READERS:
            with self.subTest(agent=agent):
                prompt = load_roster()[agent].prompt
                self.assertIn("NEVER repeat an identical call", prompt)  # COMMON-R04
                self.assertIn("only after a real call failed", prompt)  # COMMON-R05


class PlannerRoutingTest(unittest.TestCase):
    def test_the_planner_sends_an_anchored_request_to_its_playbook(self) -> None:
        # one owner for each intent: the table in docs/client-rules.md
        prompt = load_roster()["planner"].prompt
        for playbook in ("rcid-bug", "service-errors", "jira-ticket-bug", "ticket-review", "source-search", "change-review"):
            self.assertIn(f"`{playbook}`", prompt)
        self.assertNotIn("pr-review", prompt)  # a pull request is a flow (review-pr)


class WriterInputsTest(unittest.TestCase):
    def test_the_writer_gets_the_plan_and_the_locked_tests_and_no_knowledge_base_wherever_it_is_described(self) -> None:
        writer = load_roster()["writer"]  # the request is built by agents/writer.py from the plan and the test paths (flow/team.py)
        self.assertEqual((writer.inputs, writer.tool_families), (("plan", "tests"), ()))
        self.assertNotIn("analysis report", writer.prompt)
        coding = (HUB_ROOT / "kb" / "standards" / "coding.md").read_text(encoding="utf-8")
        self.assertNotIn("and the Writer read", coding)
        self.assertIn("The Writer has no knowledge base tools", coding)

    def test_every_pipeline_step_takes_only_inputs_that_its_agents_skill_declares(self) -> None:
        roster = load_roster()
        for path in sorted((HUB_ROOT / "pipelines").glob("*.json")):
            for step in json.loads(path.read_text(encoding="utf-8"))["steps"]:
                if "agent" in step:
                    extra = set(step.get("input", ())) - set(roster[step["agent"]].inputs)
                    self.assertEqual(extra, set(), f"{path.name}: step {step['id']} takes inputs the skill of {step['agent']} does not declare")


class ChildFamiliesTest(unittest.TestCase):
    def test_the_child_families_are_the_one_family_of_each_reader(self) -> None:
        roster = load_roster()
        self.assertEqual(set(CHILD_FAMILIES), {roster[name].family for name in READERS})
        self.assertEqual(len(CHILD_FAMILIES), len(READERS))


if __name__ == "__main__":
    unittest.main()
