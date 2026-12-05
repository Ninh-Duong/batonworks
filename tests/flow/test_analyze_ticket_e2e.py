"""AC-1 end to end: one request, the shown workflow, Ticket and Source with no approval, a cited report in the user's
standard, and the question "what next" (spec 011 T075). The hub, its policy, the in-process sessions, the skill files and
the engine are real; the children and the models are fakes."""
from __future__ import annotations

import asyncio
import json
import re
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp.types import CallToolResult, TextContent, Tool

from batonworks.agents.roster import load_roster
from batonworks.app.hub_session import HubSessions
from batonworks.core.audit import AuditLog
from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.core.projects import ProjectConfig
from batonworks.core.settings import Settings
from batonworks.flow.engine import FlowEngine
from batonworks.flow.flow_tools import FlowTools
from batonworks.flow.pipelines import load_pipelines
from batonworks.flow.store import JobStore
from batonworks.flow.team import Team
from batonworks.hub.server import HubRuntime, create_mcp_server
from batonworks.core.config import PIPELINES_ROOT
from batonworks.llm.providers import ModelToolCall, ModelTurn
from tests.helpers.runs import Clock, FakeProtector

STANDARD = ("language: en\n\n## Summary\n\n## Ticket requirements\n\n## What the code does today\n\n"
            "## Gaps, risks and hypotheses\n\n## Other evidence\n\n## Questions and next steps\n")
WAIT = 15
SOURCE_ID = re.compile(r"\b(?:ticket|source)-[0-9a-f]{8}\b")


class FakeChild:
    def __init__(self, text: str) -> None:
        self.text, self.calls = text, []

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        self.calls.append((name, arguments))
        return CallToolResult(content=[TextContent(type="text", text=self.text)])


class FakeModel:
    """A model that answers by a function of the conversation so far."""

    def __init__(self, respond: Callable[[list[dict[str, Any]]], ModelTurn]) -> None:
        self.respond, self.requests = respond, []

    async def complete(self, messages, tools, *, max_output_tokens: int = 0) -> ModelTurn:
        self.requests.append(messages)
        return self.respond(messages)


def reader(tool: str, arguments: dict[str, Any], summary: str) -> FakeModel:
    """Calls its tool once, then summarizes with the evidence ID it was given."""
    def respond(messages: list[dict[str, Any]]) -> ModelTurn:
        tool_results = [m for m in messages if m["role"] == "tool"]
        if not tool_results:
            return ModelTurn("", (ModelToolCall("c1", tool, arguments),))
        return ModelTurn(summary)
    return FakeModel(respond)


def planner(answer: dict[str, Any]) -> FakeModel:
    return FakeModel(lambda messages: ModelTurn(json.dumps(answer)))


def analyst() -> FakeModel:
    """Writes the standard's sections out of order, cites the known evidence, and adds one uncited claim."""
    def respond(messages: list[dict[str, Any]]) -> ModelTurn:
        payload = json.loads(messages[1]["content"])
        ticket = next(i for i in payload["known_source_ids"] if i.startswith("ticket-"))
        source = next(i for i in payload["known_source_ids"] if i.startswith("source-"))
        return ModelTurn(
            "## What the code does today\n"
            f"- The retry loop is in core.py [{source}]\n\n"
            "## Summary\n"
            f"The ticket asks for a retry cap [{ticket}].\n\n"
            "## Ticket requirements\n"
            f"- Cap retries at 3 [{ticket}]\n\n"
            "## Gaps, risks and hypotheses\n"
            "- The cap may break the batch job\n")
    return FakeModel(respond)


class AnalyzeTicketEndToEnd(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "kb" / "standards").mkdir(parents=True)
        (root / "kb" / "standards" / "ticket-analysis.md").write_text(STANDARD, encoding="utf-8")
        self.log = root / "audit.jsonl"
        self.audit = AuditLog(self.log)
        self.addCleanup(self.audit.close)
        servers = {sid: ServerConfig(sid, "python", (), root, {}, ()) for sid in ("jira-child", "source-child")}
        routes = (ToolRoute("jira", "jira-child", "read_ticket", "jira__read_ticket"),
                  ToolRoute("source", "source-child", "search", "source__search"))
        self.projects = {"orders": ProjectConfig("orders", ("dev",), "dev")}
        self.runtime = HubRuntime(HubConfig(root / "hub.json", servers, routes), self.audit, Settings(), projects=self.projects,
                                  kb_root=root / "kb")
        self.jira, self.source = FakeChild("AB-123: cap retries at 3 (acceptance: at most 3)"), FakeChild("core.py:10 retry loop")
        read_only = {"readOnlyHint": True}
        self.runtime.child_connected("jira-child", self.jira, {"read_ticket": Tool(name="read_ticket", input_schema={"type": "object"}, annotations=read_only)})
        self.runtime.child_connected("source-child", self.source, {"search": Tool(name="search", input_schema={"type": "object"}, annotations=read_only)})
        self.store = JobStore(root / "jobs.sqlite3", protector=FakeProtector(), clock=Clock())
        self.addCleanup(self.store.close)
        self.models = {
            "planner": planner({"pipeline": "analyze-ticket", "project": "orders", "env": None, "inputs": {"issue_key": "AB-123"},
                                "optional_agents": [], "questions": [], "explanation": ""}),
            "ticket": reader("jira__read_ticket", {"issue_key": "AB-123"}, "AB-123 asks for a retry cap of 3."),
            "source": reader("source__search", {"query": "retry"}, "The retry loop is in core.py."),
            "analyst": analyst(),
        }
        sessions = HubSessions(self.runtime)
        team = Team(load_roster(), self.models, sessions.open, self.projects)
        self.engine = FlowEngine(self.store, load_pipelines(PIPELINES_ROOT), team.agents(), team.plan, projects=self.projects, audit=self.audit)
        self.addAsyncCleanup(self.engine.close)
        self.tools = FlowTools(self.engine, self.store)
        sessions.attach(create_mcp_server(self.runtime, [self.tools]))

    async def call(self, name: str, **arguments: Any) -> dict[str, Any]:
        result = await self.tools.call_tool(name, arguments)
        self.assertFalse(result.is_error, result.content)
        return json.loads(result.content[0].text)

    def events(self, name: str) -> list[dict[str, Any]]:
        self.audit.close()
        lines = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]
        return [line for line in lines if line["event"] == name]

    async def run_request(self) -> tuple[str, dict[str, Any]]:
        started = await self.call("flow__start", request="read ticket AB-123 and analyze it for me")
        await asyncio.wait_for(self.engine.wait(started["run_id"]), WAIT)
        return started["run_id"], started

    async def test_the_workflow_is_shown_and_the_run_asks_for_no_approval(self) -> None:
        run_id, started = await self.run_request()
        self.assertEqual((started["state"], started["workflow"]["pipeline"], started["workflow"]["inputs"]), ("running", "analyze-ticket", {"issue_key": "AB-123"}))
        self.assertEqual(self.store.list_pending_gates(), [])
        status = await self.call("flow__status", run_id=run_id)
        self.assertEqual((status["state"], status["failed"], status["partial"]), ("awaiting_choice", False, False))
        self.assertNotIn("gate", status)
        self.assertEqual(status["step_states"], {"plan": "ok", "ticket": "ok", "source": "ok", "analyze": "ok"})

    async def test_ticket_and_source_read_through_the_hub_and_each_only_its_own_tools(self) -> None:
        await self.run_request()
        self.assertEqual(self.jira.calls, [("read_ticket", {"issue_key": "AB-123"})])
        self.assertEqual(self.source.calls, [("search", {"query": "retry"})])
        for agent in ("ticket", "source"):
            asked = [m["content"] for m in self.models[agent].requests[0] if m["role"] == "user"][0]
            self.assertIn("Jira issue: AB-123", asked)
            self.assertNotIn("retry loop is in core.py", asked)  # no other reader's output
        names = lambda model: sorted(re.findall(r"\b(?:kb|jira|source)__\w+", json.dumps(model.requests)))  # noqa: E731
        self.assertNotIn("source__search", names(self.models["ticket"]))

    async def test_the_report_follows_the_standard_in_order_and_cites_the_evidence(self) -> None:
        run_id, _ = await self.run_request()
        report = (await self.call("flow__detail", run_id=run_id, part="report"))["content"]
        headings = [line[3:] for line in report.splitlines() if line.startswith("## ")]
        self.assertEqual(headings, ["Summary", "Ticket requirements", "What the code does today", "Gaps, risks and hypotheses",
                                    "Other evidence", "Questions and next steps"])
        evidence = {item["source_id"] for item in (await self.call("flow__detail", run_id=run_id, part="evidence"))["items"]}
        self.assertEqual(len(evidence), 2)
        cited = set(SOURCE_ID.findall(report))
        self.assertEqual(cited, evidence)
        self.assertIn("- **Hypothesis:** The cap may break the batch job", report)  # the uncited claim is labeled
        self.assertIn("## Other evidence\n\nNo finding.", report)
        self.assertNotIn("built-in", report)  # the kb standard was found

    async def test_the_run_ends_with_the_four_choices_and_stop_closes_it(self) -> None:
        run_id, _ = await self.run_request()
        status = await self.call("flow__status", run_id=run_id)
        self.assertEqual([c["id"] for c in status["question"]["choices"]], ["implement", "investigate-more", "write-tests", "stop"])
        self.assertEqual((await self.call("flow__answer", run_id=run_id, choice="stop"))["state"], "done")

    async def test_every_agent_call_is_audited_with_the_run_and_the_agent_and_none_asked_for_a_confirmation(self) -> None:
        run_id, _ = await self.run_request()
        opened = {(e["run_id"], e["agent"]) for e in self.events("internal.session.opened")}
        self.assertEqual(opened, {(run_id, name) for name in ("planner", "ticket", "source", "analyst")})
        calls = [e for e in self.events("tool.call.succeeded") if e.get("tool") in ("read_ticket", "search")]
        self.assertEqual(sorted((e["agent"], e["tool"]) for e in calls), [("source", "search"), ("ticket", "read_ticket")])
        self.assertTrue(all(e["run_id"] == run_id for e in calls))
        self.assertEqual(self.events("tool.call.denied"), [])
        self.assertEqual([e["to_state"] for e in self.events("flow.run.state")], ["planning", "running", "awaiting_choice"])

    async def test_a_missing_standard_gives_the_built_in_format_and_says_so(self) -> None:
        (self.runtime.kb.root / "standards" / "ticket-analysis.md").unlink()
        run_id, _ = await self.run_request()
        report = (await self.call("flow__detail", run_id=run_id, part="report"))["content"]
        self.assertIn("built-in default", report)
        self.assertIn("## Gaps, risks and hypotheses", report)  # the built-in default has the same sections


if __name__ == "__main__":
    unittest.main()
