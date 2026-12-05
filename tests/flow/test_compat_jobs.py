"""AC-7: `hub__submit_issue` and its companions run the `investigate` pipeline (spec 011 T078, FR-044).

The hub, its policy, the in-process sessions, the skill files, the shipped pipeline, the engine and the job tools are real;
the children and the models are fakes. This replaces the tests of the old job runner: the same behaviors a client sees
(states, summary, evidence references, windows, queue, cancel, secrets) against the new path.
"""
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

from batonworks.app.flow_wiring import build_flow, write_executor
from batonworks.core.audit import AuditLog
from batonworks.core.config import KB_ROOT, HubConfig, ServerConfig, ToolRoute
from batonworks.core.projects import LogTarget, ProjectConfig, SqlTarget
from batonworks.core.settings import JobSettings, Settings
from batonworks.flow.compat_jobs import JOB_TOOLS, CompatJobs
from batonworks.flow.store import JobStore
from batonworks.hub.server import HubRuntime, create_mcp_server
from batonworks.llm.config import AGENT_NAMES, AgentConfig
from batonworks.llm.providers import ModelToolCall, ModelTurn
from tests.helpers.legacy_jobs import insert_legacy_job
from tests.helpers.runs import Clock, FakeProtector

WAIT = 15
SOURCE_ID = re.compile(r"\b(?:runtime|source|ticket)-[0-9a-f]{8}\b")
SECRET = "sk-test-123456789012345678901234"
CONFIGURED_KEY = "configured-agent-key-0001"
SEARCH = ("logs__search_openobserve_logs", {"organization": "org1", "stream": "orders-dev", "query": "error"})


class FakeChild:
    def __init__(self, text: str) -> None:
        self.text, self.calls = text, []

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        self.calls.append((name, arguments))
        return CallToolResult(content=[TextContent(type="text", text=self.text)])


class FakeModel:
    def __init__(self, respond: Callable[[list[dict[str, Any]]], Any]) -> None:
        self.respond, self.requests = respond, []

    async def complete(self, messages, tools, *, max_output_tokens: int = 0) -> ModelTurn:
        self.requests.append([dict(message) for message in messages])
        answer = self.respond(messages)
        return await answer if asyncio.iscoroutine(answer) else answer


def reader(first: tuple[str, dict[str, Any]], summary: str, wait: asyncio.Event | None = None) -> FakeModel:
    async def respond(messages: list[dict[str, Any]]) -> ModelTurn:
        if wait is not None:
            await wait.wait()
        if not [m for m in messages if m["role"] == "tool"]:
            return ModelTurn("", (ModelToolCall("c1", first[0], first[1]),))
        return ModelTurn(summary)
    return FakeModel(respond)


def analyst() -> FakeModel:
    def respond(messages: list[dict[str, Any]]) -> ModelTurn:
        known = json.loads(messages[1]["content"])["known_source_ids"]
        cited = " ".join(f"[{source}]" for source in known)
        return ModelTurn(f"## Likely cause\n- The retry is capped too low {cited}\n\n## Summary\nOrders fail after the retry cap {cited}.\n")
    return FakeModel(respond)


def planner(inputs: dict[str, str] | None = None, optional: tuple[str, ...] = ()) -> FakeModel:
    answer = {"pipeline": "investigate", "project": "orders", "env": None, "inputs": inputs or {},
              "optional_agents": [{"agent": agent, "reason": "the request names it"} for agent in optional], "questions": [], "explanation": ""}
    return FakeModel(lambda messages: ModelTurn(json.dumps(answer)))


class JobCase(unittest.IsolatedAsyncioTestCase):
    projects = {
        "orders": ProjectConfig("orders", ("dev", "prod"), "dev", {"dev": LogTarget("org1", "orders-dev"), "prod": LogTarget("org1", "orders-prod")},
                                {"dev": SqlTarget("orders", ("orders",))}),
        "billing": ProjectConfig("billing", ("dev", "prod"), None, {"prod": LogTarget("org1", "billing-prod")}),
    }
    agent_names = ("planner", "runtime", "source", "ticket", "analyst")

    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.log = root / "audit.jsonl"
        self.audit = AuditLog(self.log)
        self.addCleanup(self.audit.close)
        servers = {sid: ServerConfig(sid, "python", (), root, {}, ()) for sid in ("logs-child", "source-child", "jira-child")}
        routes = (ToolRoute("logs", "logs-child", "search_openobserve_logs", "logs__search_openobserve_logs"),
                  ToolRoute("source", "source-child", "search", "source__search"),
                  ToolRoute("jira", "jira-child", "read_ticket", "jira__read_ticket"))
        self.settings = Settings(jobs=self.jobs_settings())
        self.runtime = HubRuntime(HubConfig(root / "hub.json", servers, routes), self.audit, self.settings, projects=self.projects, kb_root=KB_ROOT)
        self.logs, self.source, self.jira = FakeChild("500 on /orders at 10:01"), FakeChild("core.py:10 retry loop"), FakeChild("EX-9: cap retries")
        read_only = {"readOnlyHint": True}
        schema = {"type": "object"}
        self.runtime.child_connected("logs-child", self.logs, {"search_openobserve_logs": Tool(name="search_openobserve_logs", input_schema=schema, annotations=read_only)})
        self.runtime.child_connected("source-child", self.source, {"search": Tool(name="search", input_schema=schema, annotations=read_only)})
        self.runtime.child_connected("jira-child", self.jira, {"read_ticket": Tool(name="read_ticket", input_schema=schema, annotations=read_only)})
        self.store = JobStore(root / "jobs.sqlite3", protector=FakeProtector(), clock=Clock())
        self.addCleanup(self.store.close)
        self.release = asyncio.Event()
        self.release.set()
        self.models: dict[str, FakeModel] = {
            "planner": planner(), "runtime": reader(SEARCH, "The logs show 500s on /orders.", self.release),
            "source": reader(("source__search", {"query": "retry"}), "The retry is in core.py."),
            "ticket": reader(("jira__read_ticket", {"issue_key": "EX-9"}), "EX-9 caps the retries."), "analyst": analyst(),
        }

    def jobs_settings(self) -> JobSettings:
        return JobSettings()

    def build(self, *, configured: tuple[str, ...] | None = None) -> CompatJobs:
        names = self.agent_names if configured is None else configured
        configs = {name: AgentConfig(name, "openai", "test-model", CONFIGURED_KEY if name == "runtime" else f"{name}-key") if name in names
                   else AgentConfig(name, None, None) for name in AGENT_NAMES}
        flow = build_flow(self.runtime, self.store, configs, self.projects, self.settings, provider_factory=lambda config: self.models[config.name])
        self.flow = flow
        self.jobs = CompatJobs(engine=flow.engine, store=self.store, execute_write=write_executor(self.runtime), projects=self.projects, agents=configs, limits=self.settings.jobs)
        self.addAsyncCleanup(self.jobs.close)
        self.addAsyncCleanup(flow.engine.close)
        flow.sessions.attach(create_mcp_server(self.runtime, [self.jobs, flow.tools]))
        return self.jobs

    async def call(self, name: str, **arguments: Any) -> dict[str, Any]:
        result = await self.jobs.call_tool(name, arguments)
        self.assertFalse(result.is_error, result.content)
        return json.loads(result.content[0].text)

    async def refused(self, name: str, **arguments: Any) -> str:
        result = await self.jobs.call_tool(name, arguments)
        self.assertTrue(result.is_error)
        return result.content[0].text

    async def finish(self, job_id: str) -> dict[str, Any]:
        await asyncio.wait_for(self.flow.engine.wait(job_id), WAIT)
        return await self.call("hub__get_job", job_id=job_id)

    def user_text(self, agent: str) -> str:
        return next(m["content"] for m in self.models[agent].requests[0] if m["role"] == "user")


class ToolsTest(JobCase):
    async def test_the_hub_exposes_the_job_tools_with_bounded_schemas(self) -> None:
        jobs = self.build()
        tools = {tool.name: tool for tool in jobs.tool_definitions()}
        self.assertEqual(list(tools), [name for name, *_ in JOB_TOOLS])
        self.assertEqual(sorted(tools), ["hub__cancel_job", "hub__get_job", "hub__get_job_detail", "hub__list_projects", "hub__provide_job_input", "hub__submit_issue"])
        for tool in tools.values():
            self.assertFalse(tool.input_schema["additionalProperties"], tool.name)
        self.assertEqual(tools["hub__submit_issue"].input_schema["required"], ["project", "question"])
        self.assertIn(f"At most {JobSettings().max_active} investigations run at once", tools["hub__submit_issue"].description)
        self.assertEqual({name: tool.annotations.read_only_hint for name, tool in tools.items()},
                         {"hub__list_projects": True, "hub__submit_issue": False, "hub__get_job": True, "hub__get_job_detail": True,
                          "hub__provide_job_input": False, "hub__cancel_job": False})

    async def test_project_discovery_returns_aliases_and_environments_not_roots(self) -> None:
        self.build()
        listed = await self.call("hub__list_projects")
        self.assertEqual([entry["alias"] for entry in listed], ["billing", "orders"])
        orders = listed[1]
        self.assertEqual((orders["default_env"], orders["allowed_envs"]), ("dev", ["dev", "prod"]))
        self.assertEqual(orders["sql"], {"dev": {"default_database": "orders", "databases": ["orders"]}})
        self.assertNotIn("root", json.dumps(listed).lower())

    async def test_an_unknown_tool_and_an_unknown_job_are_errors(self) -> None:
        self.build()
        self.assertEqual(await self.refused("hub__nope"), "Unknown Hub job tool")
        self.assertTrue(await self.refused("hub__get_job", job_id="run_missing"))
        self.assertIn("Project alias is not registered", await self.refused("hub__submit_issue", project="nope", question="why?"))


class InvestigationTest(JobCase):
    async def test_a_submitted_issue_runs_the_investigate_pipeline_and_ends_with_a_cited_summary(self) -> None:
        self.build()
        submitted = await self.call("hub__submit_issue", project="orders", question="Why do orders fail with 500?")
        job_id = submitted["job_id"]
        self.assertRegex(job_id, r"^run_")
        self.assertIn(submitted["status"], ("running", "queued"))
        job = await self.finish(job_id)
        self.assertEqual(job["state"], "completed")
        run = self.store.get_run(job_id)
        self.assertEqual((run["pipeline"], run["workflow"]["pipeline"], run["env"]), ("investigate", "investigate", "dev"))
        self.assertEqual(self.logs.calls, [("search_openobserve_logs", SEARCH[1])])
        self.assertEqual(self.source.calls, [("search", {"query": "retry"})])
        self.assertEqual(self.jira.calls, [])  # nobody named a ticket
        refs = job["evidence_refs"]
        self.assertEqual(sorted((ref["agent"], ref["tool"]) for ref in refs), [("runtime", "logs__search_openobserve_logs"), ("source", "source__search")])
        self.assertEqual(set(SOURCE_ID.findall(job["summary"])), {ref["source_id"] for ref in refs})
        self.assertIn("## Likely cause", job["summary"])
        self.assertEqual(set(job["agents"]), set(AGENT_NAMES))
        self.assertTrue(job["agents"]["runtime"]["configured"])

    async def test_the_timeline_names_who_did_what_without_content(self) -> None:
        self.build()
        job = await self.finish((await self.call("hub__submit_issue", project="orders", question="Why?"))["job_id"])
        names = [event["event"] for event in job["events"]]
        self.assertEqual(names[0], "job.created")
        self.assertEqual(names[-1], "job.completed")
        self.assertEqual(names.count("agent.completed"), 3)  # runtime, source, analyst
        self.assertEqual(names.count("tool.call.succeeded"), 2)
        self.assertIn("job.planned", names)
        self.assertNotIn("500 on /orders", json.dumps(job["events"]))

    async def test_the_detail_pages_the_stored_evidence_by_source_id(self) -> None:
        self.build()
        job = await self.finish((await self.call("hub__submit_issue", project="orders", question="Why?"))["job_id"])
        logs_ref = next(ref for ref in job["evidence_refs"] if ref["agent"] == "runtime")
        first = await self.call("hub__get_job_detail", job_id=job["job_id"], source_id=logs_ref["source_id"], offset=0, limit=8)
        self.assertEqual((first["content"], first["next_offset"]), ("500 on /", 8))
        rest = await self.call("hub__get_job_detail", job_id=job["job_id"], source_id=logs_ref["source_id"], offset=8, limit=100)
        self.assertEqual((first["content"] + rest["content"], rest["next_offset"]), ("500 on /orders at 10:01", None))
        self.assertTrue(await self.refused("hub__get_job_detail", job_id=job["job_id"], source_id="runtime-00000000"))

    async def test_a_ticket_and_a_request_id_reach_the_readers_and_the_planner_chooses_the_optional_reader(self) -> None:
        self.models["planner"] = planner({"issue_key": "EX-9"}, optional=("ticket",))
        self.build()
        job = await self.finish((await self.call("hub__submit_issue", project="orders", question="Why?", issue_key="EX-9", rcid="r-1"))["job_id"])
        self.assertEqual(job["state"], "completed")
        self.assertEqual(self.jira.calls, [("read_ticket", {"issue_key": "EX-9"})])
        inputs = self.store.get_run(job["job_id"])["workflow"]["inputs"]
        self.assertEqual((inputs["issue_key"], inputs["rcid"]), ("EX-9", "r-1"))
        for agent in ("runtime", "source", "ticket"):
            text = self.user_text(agent)
            self.assertIn("Jira issue: EX-9", text)
            self.assertIn("Request ID: r-1", text)
        self.assertEqual({ref["agent"] for ref in job["evidence_refs"]}, {"runtime", "source", "ticket"})

    async def test_the_project_and_environment_of_the_submit_stand_whatever_the_planner_answers(self) -> None:
        wrong = {"pipeline": "investigate", "project": "billing", "env": "prod", "inputs": {}, "optional_agents": [], "questions": [], "explanation": ""}
        self.models["planner"] = FakeModel(lambda messages: ModelTurn(json.dumps(wrong)))
        self.build()
        job = await self.finish((await self.call("hub__submit_issue", project="orders", env="dev", question="prod errors in billing"))["job_id"])
        run = self.store.get_run(job["job_id"])
        self.assertEqual((run["project"], run["env"]), ("orders", "dev"))
        self.assertIn("Environment: dev", self.user_text("runtime"))
        self.assertIn("Log target: organization org1, stream orders-dev", self.user_text("runtime"))
        planner_input = json.loads(next(m["content"] for m in self.models["planner"].requests[0] if m["role"] == "user"))
        self.assertEqual((planner_input["hints"]["project"], planner_input["hints"]["env"]), ("orders", "dev"))

    async def test_a_long_question_still_reaches_every_reader(self) -> None:
        self.build()
        question = "Why do orders fail? " + "details " * 500  # 4 000 characters: more than a hub plan task may hold
        job = await self.finish((await self.call("hub__submit_issue", project="orders", question=question))["job_id"])
        self.assertEqual(job["state"], "completed")
        self.assertEqual(len(self.logs.calls) + len(self.source.calls), 2)

    async def test_the_readers_get_the_log_target_of_the_project_and_the_environment(self) -> None:
        self.build()
        await self.finish((await self.call("hub__submit_issue", project="orders", question="Why?", env="prod"))["job_id"])
        self.assertIn("Log target: organization org1, stream orders-prod, request-ID field rcid.", self.user_text("runtime"))
        self.assertIn("Environment: prod", self.user_text("runtime"))


class WindowTest(JobCase):
    async def test_a_valid_window_is_stored_and_reaches_the_runtime_reader(self) -> None:
        self.build()
        job = await self.finish((await self.call("hub__submit_issue", project="orders", question="Why?",
                                                 since="2026-11-08T00:00:00Z", until="2026-11-08T12:00:00Z"))["job_id"])
        inputs = self.store.get_run(job["job_id"])["workflow"]["inputs"]
        self.assertEqual((inputs["window_start"], inputs["window_end"]), ("2026-11-08T00:00:00+00:00", "2026-11-08T12:00:00+00:00"))
        self.assertIn("Time window (UTC): 2026-11-08T00:00:00+00:00 to 2026-11-08T12:00:00+00:00", self.user_text("runtime"))

    async def test_without_a_window_the_reader_is_told_not_to_guess_one(self) -> None:
        self.build()
        job = await self.finish((await self.call("hub__submit_issue", project="orders", question="Why?"))["job_id"])
        inputs = self.store.get_run(job["job_id"])["workflow"]["inputs"]
        self.assertNotIn("window_start", inputs)
        self.assertNotIn("Time window", self.user_text("runtime"))
        self.assertIn("No time window was given: do not guess one", self.user_text("runtime"))

    async def test_an_invalid_window_is_refused_before_anything_runs(self) -> None:
        self.build()
        self.assertIn("Both 'since' and 'until' are required",
                      await self.refused("hub__submit_issue", project="orders", question="Why?", since="2026-11-08T00:00:00Z"))
        self.assertIn("strictly before", await self.refused("hub__submit_issue", project="orders", question="Why?",
                                                          since="2026-11-08T12:00:00Z", until="2026-11-08T00:00:00Z"))
        self.assertEqual(self.store.list_runs(), [])


class InputTest(JobCase):
    async def test_a_missing_environment_waits_for_input_and_no_reader_runs(self) -> None:
        self.build()
        submitted = await self.call("hub__submit_issue", project="billing", question="Why do invoices fail?")
        self.assertEqual(submitted["status"], "awaiting_input")
        job = await self.call("hub__get_job", job_id=submitted["job_id"])
        self.assertEqual((job["state"], job["input_needed"]), ("awaiting_input", ["env"]))
        self.assertEqual([self.logs.calls, self.source.calls], [[], []])
        self.assertEqual(len(self.models["runtime"].requests), 0)

    async def test_the_environment_is_validated_and_then_the_job_runs(self) -> None:
        self.build()
        job_id = (await self.call("hub__submit_issue", project="billing", question="Why do invoices fail?"))["job_id"]
        self.assertIn("Environment must be one of", await self.refused("hub__provide_job_input", job_id=job_id, env="production"))
        self.assertEqual((await self.call("hub__get_job", job_id=job_id))["state"], "awaiting_input")  # still waiting
        provided = await self.call("hub__provide_job_input", job_id=job_id, env="prod")
        self.assertEqual(provided["job_id"], job_id)
        self.assertIn(provided["status"], ("running", "queued"))
        job = await self.finish(job_id)
        self.assertEqual((job["state"], self.store.get_run(job_id)["env"]), ("completed", "prod"))
        self.assertNotIn("input_needed", job)

    async def test_a_job_that_waits_for_something_else_than_the_environment_is_not_answered_with_one(self) -> None:
        self.build()
        run_id = self.store.create_run("investigate", "why?", project="orders", env="dev")
        self.store.set_run_state(run_id, "awaiting_input", question={"text": "Which Jira issue key should I read?", "fields": ["issue_key"]})
        message = await self.refused("hub__provide_job_input", job_id=run_id, env="prod")
        self.assertIn("waits for issue_key", message)
        self.assertEqual(self.store.get_run(run_id)["env"], "dev")  # an env answer did not change the run
        self.assertEqual((await self.call("hub__get_job", job_id=run_id))["input_needed"], ["issue_key"])

    async def test_only_the_run_cap_is_called_a_full_queue(self) -> None:
        self.build()

        async def broken(*args, **kwargs):
            raise ValueError("something else is wrong")

        self.flow.engine.start = broken
        message = await self.refused("hub__submit_issue", project="orders", question="Why?")
        self.assertEqual(message, "something else is wrong")

    async def test_input_for_a_job_that_does_not_wait_is_refused(self) -> None:
        self.build()
        job_id = (await self.call("hub__submit_issue", project="orders", question="Why?"))["job_id"]
        await self.finish(job_id)
        self.assertEqual(await self.refused("hub__provide_job_input", job_id=job_id, env="dev"), "Job is not waiting for input")


class QueueAndCancelTest(JobCase):
    def jobs_settings(self) -> JobSettings:
        return JobSettings(max_active=1)

    async def test_a_second_job_is_refused_with_a_clear_error_while_one_runs(self) -> None:
        self.release.clear()
        self.build()
        first = (await self.call("hub__submit_issue", project="orders", question="first"))["job_id"]
        message = await self.refused("hub__submit_issue", project="orders", question="second")
        self.assertIn("The investigation queue is full", message)
        self.assertIn("limit is 1", message)
        self.release.set()
        self.assertEqual((await self.finish(first))["state"], "completed")
        self.assertTrue((await self.call("hub__submit_issue", project="orders", question="third"))["job_id"])  # room again

    async def test_cancel_stops_a_running_job_and_a_finished_one_cannot_be_cancelled(self) -> None:
        self.release.clear()
        self.build()
        job_id = (await self.call("hub__submit_issue", project="orders", question="Why?"))["job_id"]
        self.assertEqual(await self.call("hub__cancel_job", job_id=job_id), {"job_id": job_id, "cancelled": True, "status": "cancelled"})
        self.assertEqual((await self.call("hub__get_job", job_id=job_id))["state"], "cancelled")
        self.assertEqual(await self.call("hub__cancel_job", job_id=job_id), {"job_id": job_id, "cancelled": False, "status": "cancelled"})
        self.release.set()
        done = (await self.call("hub__submit_issue", project="orders", question="again"))["job_id"]
        await self.finish(done)
        self.assertEqual(await self.call("hub__cancel_job", job_id=done), {"job_id": done, "cancelled": False, "status": "completed"})


class EndStatesTest(JobCase):
    async def test_a_job_without_a_planner_model_fails_with_the_reason_and_runs_nothing(self) -> None:
        self.build(configured=("runtime", "source", "analyst"))
        submitted = await self.call("hub__submit_issue", project="orders", question="Why?")
        self.assertEqual(submitted["status"], "failed")
        job = await self.call("hub__get_job", job_id=submitted["job_id"])
        self.assertEqual(job["state"], "failed")
        self.assertIn("Planner is not configured", job["summary"])
        self.assertEqual([self.logs.calls, self.source.calls], [[], []])
        self.assertFalse(job["agents"]["planner"]["configured"])

    async def test_a_missing_reader_agent_fails_the_job_and_names_it(self) -> None:
        self.build(configured=("planner", "runtime", "analyst"))
        job = await self.call("hub__get_job", job_id=(await self.call("hub__submit_issue", project="orders", question="Why?"))["job_id"])
        self.assertEqual(job["state"], "failed")
        self.assertIn("source agent is not configured", job["summary"])

    async def test_a_run_that_stopped_at_its_budget_is_partial_and_still_has_a_summary(self) -> None:
        many = tuple(ModelToolCall(f"c{number}", "source__search", {"query": f"q{number}"}) for number in range(40))  # budget: 30 calls
        self.models["source"] = FakeModel(lambda messages: ModelTurn("", many))
        self.build()
        job = await self.finish((await self.call("hub__submit_issue", project="orders", question="Why?"))["job_id"])
        self.assertEqual(job["state"], "partial")
        self.assertEqual(self.store.get_run(job["job_id"])["partial"], True)
        self.assertTrue(job["summary"])  # the Analyst still wrote from what exists
        self.assertLessEqual(len(self.source.calls) + len(self.logs.calls), 30)


class SecretsTest(JobCase):
    async def test_prompts_to_the_models_never_carry_the_users_secret_or_a_configured_key(self) -> None:
        self.logs.text = f"500 on /orders for account {CONFIGURED_KEY}"  # a plain string: only the configured-secret masking catches it
        self.build()
        job_id = (await self.call("hub__submit_issue", project="orders", question=f"Why does token: {SECRET} fail for account {CONFIGURED_KEY}?"))["job_id"]
        await self.finish(job_id)
        sent = json.dumps([model.requests for model in self.models.values()])
        self.assertNotIn(SECRET, sent)
        self.assertNotIn(CONFIGURED_KEY, sent)
        self.assertGreater(len(self.models["runtime"].requests), 1)


class LegacyJobsTest(JobCase):
    async def test_a_job_an_earlier_version_stored_can_still_be_read_and_cancelled(self) -> None:
        self.build()
        old = insert_legacy_job(self.store, project="orders", question="old", env="dev")
        self.store.transition_job(old, "running", event="job.started")
        self.store.append_event(old, "tool.call.succeeded", agent="logs", tool="logs__query", source_id="logs-1")
        self.store.save_encrypted_result(old, "logs-1", {"rows": 1})
        self.store.save_summary(old, "the old summary")
        job = await self.call("hub__get_job", job_id=old)
        self.assertEqual((job["state"], job["summary"]), ("running", "the old summary"))
        self.assertEqual([ref["source_id"] for ref in job["evidence_refs"]], ["logs-1"])
        page = await self.call("hub__get_job_detail", job_id=old, source_id="logs-1", offset=0, limit=100)
        self.assertEqual(json.loads(page["content"]), {"rows": 1})
        self.assertEqual(await self.call("hub__cancel_job", job_id=old), {"job_id": old, "cancelled": True, "status": "cancelled"})
        self.assertEqual(await self.call("hub__cancel_job", job_id=old), {"job_id": old, "cancelled": False, "status": "cancelled"})

    async def test_input_for_an_old_job_says_to_submit_it_again(self) -> None:
        self.build()
        old = insert_legacy_job(self.store, project="orders", question="old", state="awaiting_input")
        self.assertIn("Submit the investigation again", await self.refused("hub__provide_job_input", job_id=old, env="dev"))

    async def test_old_queued_and_waiting_jobs_end_as_failed_at_start_and_running_ones_are_left_alone(self) -> None:
        jobs = self.build()
        queued = insert_legacy_job(self.store, project="orders", question="q", env="dev")
        waiting = insert_legacy_job(self.store, project="orders", question="w", state="awaiting_input")
        running = insert_legacy_job(self.store, project="orders", question="r", env="dev")
        self.store.transition_job(running, "running", event="job.started")
        self.assertEqual(jobs.settle_legacy_jobs(), 2)
        for job_id in (queued, waiting):
            job = self.store.get_job(job_id)
            self.assertEqual(job["state"], "failed")
            self.assertIn("earlier version", job["summary"])
        self.assertEqual(self.store.get_job(running)["state"], "running")
        self.assertEqual(jobs.settle_legacy_jobs(), 0)


class EvidenceListTest(JobCase):
    async def test_get_job_lists_every_evidence_reference_beyond_the_event_page(self) -> None:
        self.build()
        run_id = self.store.create_run("investigate", "q", project="orders", env="dev")
        for number in range(150):
            self.store.save_evidence(run_id, f"source-{number:08x}", agent="source", tool="source__search", summary="text")
        job = await self.call("hub__get_job", job_id=run_id)
        self.assertEqual(len(job["evidence_refs"]), 150)
        self.assertLessEqual(len(job["events"]), 100)
        self.assertEqual(job["state"], "queued")  # a run that is still planning is a queued job


if __name__ == "__main__":
    unittest.main()
