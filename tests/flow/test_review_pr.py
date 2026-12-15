"""`review-pr` end to end: the PR (and Ticket) readers, then the Code reviewer on the diff evidence, then the Analyst; the
report cites files and lines; nothing is written anywhere but the local cache, and nothing is posted (spec 011 T081, FR-045).
The hub, its policy, the in-process sessions, the skill files, the shipped pipeline and the engine are real; the children and
the models are fakes."""
from __future__ import annotations

import asyncio
import json
import re
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp.types import Tool

from batonworks.agents.roster import load_roster
from batonworks.app.hub_session import HubSessions
from batonworks.core.audit import AuditLog
from batonworks.core.config import CONTRACTS_ROOT, KB_ROOT, PIPELINES_ROOT, HubConfig, ServerConfig, ToolRoute
from batonworks.core.projects import ProjectConfig
from batonworks.core.settings import Settings
from batonworks.flow.engine import FlowEngine
from batonworks.flow.flow_tools import FlowTools
from batonworks.flow.pipelines import load_pipelines
from batonworks.flow.store import JobStore
from batonworks.flow.team import Team
from batonworks.hub.server import HubRuntime, create_mcp_server
from batonworks.llm.providers import ModelToolCall, ModelTurn
from tests.helpers.runs import Clock, FakeProtector
from tests.helpers.children import RecordingChild

PR_URL = "https://bitbucket.org/acme/orders/pull-requests/42"
DIFF = "--- a/src/orders.py\n+++ b/src/orders.py\n@@ -10,6 +10,9 @@\n+refund = amount  # not capped at the paid amount"
WAIT = 15
SOURCE_ID = re.compile(r"\b(?:pr|ticket)-[0-9a-f]{8}\b")


class FakeModel:
    def __init__(self, name: str, order: list[str], respond: Callable[[list[dict[str, Any]]], ModelTurn]) -> None:
        self.name, self.order, self.respond, self.requests = name, order, respond, []

    async def complete(self, messages, tools, *, max_output_tokens: int = 0) -> ModelTurn:
        if self.name not in self.order:
            self.order.append(self.name)
        self.requests.append({"messages": messages, "tools": [tool.name for tool in tools]})
        return self.respond(messages)


def tool(name: str, *, read_only: bool) -> Tool:
    return Tool(name=name, input_schema={"type": "object"}, annotations={"readOnlyHint": read_only})


def calls_then_answers(first: tuple[str, dict[str, Any]], summary: str) -> Callable[[list[dict[str, Any]]], ModelTurn]:
    def respond(messages: list[dict[str, Any]]) -> ModelTurn:
        if not [m for m in messages if m["role"] == "tool"]:
            return ModelTurn("", (ModelToolCall("c1", first[0], first[1]),))
        return ModelTurn(summary)
    return respond


def planner_answer(*optional: str) -> dict[str, Any]:
    return {"pipeline": "review-pr", "project": "orders", "env": None, "inputs": {"pr_url": PR_URL, **({"issue_key": "AB-123"} if optional else {})},
            "optional_agents": [{"agent": agent, "reason": "the pull request names AB-123"} for agent in optional],
            "questions": [], "explanation": ""}


def reviewer(messages: list[dict[str, Any]]) -> ModelTurn:
    """Cites the first diff page it was given, and also writes two findings that cite nothing."""
    known = json.loads(messages[1]["content"])["known_source_ids"]
    return ModelTurn(json.dumps({"summary": "The refund is not capped.", "findings": [
        {"severity": "blocking", "file": "src/orders.py", "line": 12, "source_id": known[0], "text": "The refund is not capped at the paid amount."},
        {"severity": "advice", "file": "src/orders.py", "text": "Add a test."},
        {"severity": "advice", "file": "src/ghost.py", "line": 3, "source_id": known[0], "text": "A file that is not in the diff."},
    ]}))


def analyst(messages: list[dict[str, Any]]) -> ModelTurn:
    """Writes the findings of the code reviewer into the report, as the pipeline hands them over."""
    payload = json.loads(messages[1]["content"])
    review = next(item for item in payload["findings"] if item["agent"] == "code-reviewer")
    return ModelTurn(f"## Findings\n{review['summary']}\n\n## Summary\nThe pull request changes the refund handling.\n")


class ReviewPullRequestEndToEnd(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.log = root / "audit.jsonl"
        self.audit = AuditLog(self.log)
        self.addCleanup(self.audit.close)
        servers = {sid: ServerConfig(sid, "python", (), root, {}, ()) for sid in ("pr-child", "jira-child")}
        routes = (ToolRoute("pr", "pr-child", "list_synced_prs", "pr__list_synced_prs"),
                  ToolRoute("pr", "pr-child", "get_pr_file_changes", "pr__get_pr_file_changes"),
                  ToolRoute("pr", "pr-child", "get_pr_context_pack", "pr__get_pr_context_pack"),
                  ToolRoute("pr", "pr-child", "post_comment", "pr__post_comment"),
                  ToolRoute("jira", "jira-child", "read_ticket", "jira__read_ticket"))
        self.projects = {"orders": ProjectConfig("orders", ("dev",), "dev")}
        self.runtime = HubRuntime(HubConfig(root / "hub.json", servers, routes), self.audit, Settings(), projects=self.projects, kb_root=KB_ROOT)
        (root / "contracts" / "pr-child").mkdir(parents=True)  # the PR child's kept manifest says which tools refresh its cache
        (root / "contracts" / "pr-child" / "manifest.json").write_text(
            (CONTRACTS_ROOT / "mcp-pr-companion" / "manifest.json").read_text(encoding="utf-8"), encoding="utf-8")
        self.runtime.protocol_probe.contracts_root = root / "contracts"
        self.pr, self.jira = RecordingChild(DIFF), RecordingChild("AB-123: cap the refund at the paid amount")
        self.runtime.child_connected("pr-child", self.pr, {
            "list_synced_prs": tool("list_synced_prs", read_only=True), "get_pr_file_changes": tool("get_pr_file_changes", read_only=False),
            "get_pr_context_pack": tool("get_pr_context_pack", read_only=False), "post_comment": tool("post_comment", read_only=False)})
        self.runtime.child_connected("jira-child", self.jira, {"read_ticket": tool("read_ticket", read_only=True)})
        self.store = JobStore(root / "jobs.sqlite3", protector=FakeProtector(), clock=Clock())
        self.addCleanup(self.store.close)
        self.order: list[str] = []
        self.pr_action = ("pr__get_pr_file_changes", {"pr_url": PR_URL, "file_id": "f1"})
        self.optional: tuple[str, ...] = ()
        self.models: dict[str, FakeModel] = {}

    async def run_request(self) -> tuple[str, dict[str, Any]]:
        order = self.order
        self.models = {
            "planner": FakeModel("planner", order, lambda m: ModelTurn(json.dumps(planner_answer(*self.optional)))),
            "pr": FakeModel("pr", order, calls_then_answers(self.pr_action, "The diff changes the refund handling.")),
            "ticket": FakeModel("ticket", order, calls_then_answers(("jira__read_ticket", {"issue_key": "AB-123"}), "AB-123 caps the refund.")),
            "code-reviewer": FakeModel("code-reviewer", order, reviewer), "analyst": FakeModel("analyst", order, analyst),
        }
        sessions = HubSessions(self.runtime)
        team = Team(load_roster(), self.models, sessions.open, self.projects)
        self.engine = FlowEngine(self.store, load_pipelines(PIPELINES_ROOT), team.agents(), team.plan, projects=self.projects, audit=self.audit)
        self.addAsyncCleanup(self.engine.close)
        self.tools = FlowTools(self.engine, self.store)
        sessions.attach(create_mcp_server(self.runtime, [self.tools]))
        result = await self.tools.call_tool("flow__start", {"request": f"review {PR_URL} for bugs and regressions"})
        started = json.loads(result.content[0].text)
        await asyncio.wait_for(self.engine.wait(started["run_id"]), WAIT)
        return started["run_id"], started

    async def detail(self, run_id: str, part: str = "report") -> dict[str, Any]:
        return json.loads((await self.tools.call_tool("flow__detail", {"run_id": run_id, "part": part})).content[0].text)

    def events(self, name: str) -> list[dict[str, Any]]:
        self.audit.close()
        lines = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]
        return [line for line in lines if line["event"] == name]

    async def test_the_pr_reader_runs_then_the_code_reviewer_then_the_analyst_and_the_run_asks_what_next(self) -> None:
        run_id, started = await self.run_request()
        self.assertEqual((started["workflow"]["pipeline"], started["workflow"]["inputs"]), ("review-pr", {"pr_url": PR_URL}))
        self.assertEqual(self.order, ["planner", "pr", "code-reviewer", "analyst"])
        status = json.loads((await self.tools.call_tool("flow__status", {"run_id": run_id})).content[0].text)
        self.assertEqual((status["state"], status["failed"], status["partial"]), ("awaiting_choice", False, False))
        self.assertEqual(status["step_states"], {"plan": "ok", "pr": "ok", "review": "ok", "analyze": "ok"})
        self.assertEqual([c["id"] for c in status["question"]["choices"]], ["investigate-more", "stop"])
        self.assertEqual(self.store.list_pending_gates(), [])

    async def test_the_reviewer_sees_only_the_diff_evidence_and_has_no_tools_and_no_session(self) -> None:
        run_id, _ = await self.run_request()
        request = self.models["code-reviewer"].requests[0]
        self.assertEqual(request["tools"], [])
        payload = json.loads(request["messages"][1]["content"])
        evidence = (await self.detail(run_id, "evidence"))["items"]
        self.assertEqual(payload["known_source_ids"], [item["source_id"] for item in evidence])
        self.assertIn("+refund = amount", payload["diff"][0]["text"])
        self.assertNotIn("The diff changes the refund handling", request["messages"][1]["content"])  # not the reader's summary
        opened = {e["agent"] for e in self.events("internal.session.opened")}
        self.assertEqual(opened, {"planner", "pr", "analyst"})

    async def test_the_report_cites_files_and_lines_and_drops_what_the_reviewer_could_not_cite(self) -> None:
        run_id, _ = await self.run_request()
        report = (await self.detail(run_id))["content"]
        headings = [line[3:] for line in report.splitlines() if line.startswith("## ")]
        self.assertEqual(headings, ["Summary", "Findings", "Does it match the ticket", "Review coverage and limits", "Questions and next steps"])
        evidence = {item["source_id"] for item in (await self.detail(run_id, "evidence"))["items"]}
        self.assertIn("- **blocking** `src/orders.py:12`: The refund is not capped at the paid amount.", report)
        self.assertEqual(set(SOURCE_ID.findall(report)), evidence)
        self.assertNotIn("Add a test", report)
        self.assertNotIn("src/ghost.py", report)
        review = next(step for step in self.store.list_steps(run_id) if step["step_id"] == "review")
        self.assertIn("2 finding(s) cited", review["output"]["limitation"])

    async def test_nothing_is_posted_and_the_only_writes_planned_are_cache_syncs(self) -> None:
        await self.run_request()
        self.assertEqual([name for name, _ in self.pr.calls], ["get_pr_file_changes"])
        plans = self.events("hub.plan.created")
        self.assertIn(["pr__get_pr_context_pack", "pr__get_pr_file_changes"], [plan["writes"] for plan in plans])  # the PR reader's own
        for plan in plans:
            self.assertTrue(set(plan["writes"]) <= set(self.runtime.cache_refresh_tools(["pr-child", "jira-child"])), plan["writes"])
        self.assertNotIn("pr__post_comment", {tool for plan in self.events("hub.plan.created") for tool in plan["writes"]})
        self.assertEqual(self.events("tool.call.denied"), [])

    async def test_a_forced_refresh_is_refused_and_never_reaches_the_child(self) -> None:
        self.pr_action = ("pr__get_pr_context_pack", {"pr_url": PR_URL, "refresh": True})
        await self.run_request()
        self.assertEqual(self.pr.calls, [])

    async def test_the_ticket_reader_joins_when_the_planner_names_it_and_the_reviewer_still_sees_the_diff_only(self) -> None:
        self.optional = ("ticket",)
        run_id, _ = await self.run_request()
        self.assertEqual(sorted(self.order[1:3]), ["pr", "ticket"])
        self.assertEqual(self.order[3:], ["code-reviewer", "analyst"])
        self.assertEqual(self.jira.calls, [("read_ticket", {"issue_key": "AB-123"})])
        payload = json.loads(self.models["code-reviewer"].requests[0]["messages"][1]["content"])
        self.assertTrue(all(source.startswith("pr-") for source in payload["known_source_ids"]))
        self.assertNotIn("caps the refund", self.models["code-reviewer"].requests[0]["messages"][1]["content"])
        analyst_payload = json.loads(self.models["analyst"].requests[0]["messages"][1]["content"])
        self.assertEqual(sorted(item["agent"] for item in analyst_payload["findings"]), ["code-reviewer", "pr", "ticket"])
        self.assertTrue((await self.detail(run_id))["content"])


if __name__ == "__main__":
    unittest.main()
