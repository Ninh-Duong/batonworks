"""Guidance reaches the client in parts: each section once, when a stage first needs it (spec 022)."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from mcp.types import CallToolResult, TextContent

from batonworks.core.rule_files import child_contract
from batonworks.hub.planning.briefing import needed
from batonworks.hub.planning.policy import PlanBook
from tests.helpers.workflow import call, runtime_fixture

JIRA, LOGS = "mcp-jira-sync", "mcp-server-logs"


class BriefingTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runtime, self.client = runtime_fixture(Path(self.temp.name))
        self.client.result = CallToolResult(content=[TextContent(type="text", text='{"ticket": "facts"}')])

    async def jira_plan(self, **extra):
        result = await call(self.runtime, "hub__plan", {"task": "Bug EX-1", "playbook": "jira-ticket-bug", "project": "orders",
                                                         "env": "dev", "issue_key": "EX-1", **extra})
        self.assertFalse(result.is_error, result.content)
        text = result.content[0].text
        return re.search(r'hub_plan_id="([^"]+)"', text)[1], text

    async def operation(self, pid, action="status", **values):
        result = await call(self.runtime, "hub__workflow", {"hub_plan_id": pid, "action": action, **values})
        self.assertFalse(result.is_error, result.content)
        json.loads(result.content[0].text)  # the state stays a JSON document of its own
        return "\n".join(block.text for block in result.content[1:])

    async def read_ticket(self, pid):
        self.assertFalse((await call(self.runtime, "jira__read_ticket", {"hub_plan_id": pid, "issue_key": "EX-1"})).is_error)

    async def test_the_plan_carries_only_what_the_first_stage_needs(self):
        _, text = await self.jira_plan()
        self.assertEqual(text.count("# Playbook jira-ticket-bug"), 1)
        self.assertEqual(text.count("# Playbook standard"), 1)
        self.assertIn(child_contract(JIRA), text)
        self.assertNotIn(child_contract(LOGS), text)
        self.assertNotIn("# Included: ", text)
        self.assertNotIn("```workflow", text)
        self.assertIn("Log searches: pass an explicit limit, at most 50.", text)

    async def test_a_new_stage_brings_its_playbook_and_contract_once(self):
        pid, _ = await self.jira_plan()
        self.assertEqual(await self.operation(pid), "")
        await self.read_ticket(pid)
        sent = await self.operation(pid, "report", decision="has_rcid")
        included = self.runtime.plans.get(pid).workflow.stage.split(".")[0]
        self.assertEqual(sent.count(f"# Included: {included}"), 1)
        self.assertEqual(sent.count(child_contract(LOGS)), 1)
        self.assertNotIn(child_contract(JIRA), sent)
        self.assertEqual(await self.operation(pid), "")

    async def test_ready_brings_the_report_standard_once(self):
        pid, _ = await self.jira_plan()
        plan = self.runtime.plans.get(pid)
        plan.playbook = replace(plan.playbook, report="REPORT STANDARD TEXT")
        await self.read_ticket(pid)
        plan.workflow.stage = "ready"
        self.assertIn("REPORT STANDARD TEXT", await self.operation(pid))
        self.assertEqual(await self.operation(pid, "finish", outcome="supported"), "")

    async def test_a_continuation_repeats_nothing(self):
        pid, _ = await self.jira_plan()
        await self.read_ticket(pid)
        next_pid, text = await self.jira_plan(writes=["jira__sync_ticket"], continue_from=pid)
        self.assertNotIn("# Playbook jira-ticket-bug", text)
        self.assertNotIn(child_contract(JIRA), text)
        self.assertIn("\nWorkflow: ", text)
        self.assertEqual(await self.operation(next_pid), "")

    async def test_a_restart_keeps_what_was_sent(self):
        pid, _ = await self.jira_plan()
        path = Path(self.temp.name) / "plans.json"
        path.write_text(json.dumps({"version": 1, "plans": self.runtime.plans.snapshot_entries()}), encoding="utf-8")
        book = PlanBook(4, persist_path=path)
        self.assertEqual(book.load(self.runtime._workflow_catalog()), 1)
        self.assertEqual(book.get(pid).briefed, {"playbook", f"server:{JIRA}"})

    async def test_without_a_workflow_everything_comes_at_once(self):
        with tempfile.TemporaryDirectory() as root:
            self.runtime, self.client = runtime_fixture(Path(root), mode="warn")
            _, text = await self.jira_plan()
        self.assertIn("# Included: ", text)
        for server_id in (JIRA, LOGS):
            self.assertEqual(text.count(child_contract(server_id)), 1)

    async def test_every_plan_answer_stays_short(self):
        # Measured sizes plus some room (spec 022, SC-001): a ceiling that breaks asks whether the new text earns its tokens.
        ceilings = {"log-errors": 12_500, "jira-ticket-bug": 12_500, "source-search": 12_500, "pr-review": 12_000,
                    "ticket-review": 19_000, "change-review": 16_000}
        self.assertEqual(set(ceilings), set(self.runtime.playbooks))
        for playbook, ceiling in ceilings.items():
            with self.subTest(playbook):
                result = await call(self.runtime, "hub__plan", {"task": "Bug EX-1", "playbook": playbook, "project": "orders", "env": "dev"})
                self.assertFalse(result.is_error, result.content)
                self.assertLess(len(result.content[0].text), ceiling)

    def test_the_shipped_playbooks_name_their_report_standard(self):
        named = {name for name, playbook in self.runtime.playbooks.items() if playbook.report}
        self.assertEqual(named, {"log-errors", "jira-ticket-bug", "pr-review", "ticket-review"})

    def test_an_included_playbook_without_stages_comes_with_the_first_stage(self):
        workflow = SimpleNamespace(stage="read", node=lambda: {"tools": ["a__read"]}, definition=SimpleNamespace(nodes={"read": {}}))
        plan = SimpleNamespace(playbook=SimpleNamespace(included={"prose": "text"}, report=""), workflow=workflow)
        self.assertEqual(needed(plan, {"a__read": "child-a"}), ["playbook", "included:prose", "server:child-a"])


if __name__ == "__main__":
    unittest.main()
