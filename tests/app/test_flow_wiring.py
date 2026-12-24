"""The flow part of the running service is built from the roster, the pipelines and the agent configuration (spec 011 T072)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from batonworks.agents.roster import RosterError
from batonworks.app import flow_wiring
from batonworks.app.flow_wiring import build_flow
from batonworks.core.projects import ProjectConfig
from batonworks.core.settings import FlowSettings, JobSettings, Settings
from batonworks.flow.pipelines import PipelineError
from batonworks.flow.store import JobStore
from batonworks.llm import providers
from batonworks.llm.config import AGENT_NAMES, AgentConfig
from tests.helpers.runs import Clock, FakeProtector

PROJECTS = {"orders": ProjectConfig("orders", ("dev",), "dev")}


def configured(name: str) -> AgentConfig:
    return AgentConfig(name, "openai", "model", "test-key")


class FlowWiringTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = JobStore(Path(folder.name) / "jobs.sqlite3", protector=FakeProtector(), clock=Clock())
        self.addCleanup(self.store.close)
        self.runtime = MagicMock()
        self.made: list[str] = []

    def factory(self, config: AgentConfig):
        self.made.append(config.name)
        return MagicMock(name=f"provider-{config.name}")

    def build(self, names: tuple[str, ...] = ("planner", "ticket", "source", "analyst")):
        agents = {name: configured(name) for name in names}
        return build_flow(self.runtime, self.store, agents, PROJECTS, Settings(), provider_factory=self.factory)

    def test_the_wiring_has_an_engine_the_flow_tools_and_the_sessions(self) -> None:
        wiring = self.build()
        self.assertEqual(sorted(tool.name for tool in wiring.tools.tool_definitions()),
                         ["flow__answer", "flow__cancel", "flow__detail", "flow__start", "flow__status"])
        self.assertIn("analyze-ticket", wiring.engine.pipelines)
        self.assertEqual(wiring.engine.max_active, Settings().jobs.max_active)
        self.assertIs(wiring.engine.projects, PROJECTS)

    def start_description(self, *names: str) -> str | None:
        return next((t.description for t in self.build(names).tools.tool_definitions() if t.name == "flow__start"), None)

    def test_flow_start_is_offered_only_with_a_pipeline_that_can_run(self) -> None:
        for names in ((), ("pr", "code-reviewer", "analyst"), ("planner", "pr")):  # nothing, no planner, no whole pipeline
            with self.subTest(names=names):
                self.assertIsNone(self.start_description(*names))
        kept = {t.name for t in self.build(()).tools.tool_definitions()}
        self.assertEqual(kept, {"flow__status", "flow__detail", "flow__answer", "flow__cancel"})  # an earlier run stays readable

    def test_flow_start_names_the_ready_pipelines_and_the_missing_agents(self) -> None:
        text = self.start_description("planner", "ticket", "source", "analyst")
        self.assertIn("Ready pipelines: analyze-ticket.", text)
        self.assertIn("review-pr (no model for code-reviewer, pr)", text)
        self.assertIn("Ready pipelines: review-pr.", self.start_description("planner", "pr", "code-reviewer", "analyst"))

    def test_a_final_choice_is_offered_only_when_its_pipeline_can_run(self) -> None:
        engine = self.build().engine  # ticket-to-pr lacks the test agent and the Writer; investigate lacks runtime
        self.assertEqual([c for c in ("implement", "write-tests", "investigate-more", "stop") if engine._can_choose(c)], ["stop"])
        engine = self.build(("planner", "ticket", "source", "analyst", "test", "runtime")).engine
        self.assertEqual([c for c in ("implement", "write-tests", "investigate-more", "stop") if engine._can_choose(c)],
                         ["write-tests", "investigate-more", "stop"])

    def test_only_the_configured_agents_get_a_provider_and_so_only_they_are_available(self) -> None:
        wiring = self.build(("planner", "ticket", "analyst"))
        self.assertEqual(sorted(self.made), ["analyst", "planner", "ticket"])
        self.assertEqual(sorted(wiring.engine.agents), ["analyst", "ticket"])  # the planner is the engine's planner function

    def test_the_writer_never_gets_a_provider(self) -> None:
        build_flow(self.runtime, self.store, {"writer": AgentConfig("writer", None, None, runner="codex")}, PROJECTS, Settings(),
                   provider_factory=self.factory)
        self.assertEqual(self.made, [])

    def test_a_provider_that_cannot_be_made_leaves_that_agent_out_and_the_others_in(self) -> None:
        def factory(config: AgentConfig):
            if config.name == "source":
                raise ValueError("package missing")
            return MagicMock()

        agents = {name: configured(name) for name in ("ticket", "source", "analyst")}
        wiring = build_flow(self.runtime, self.store, agents, PROJECTS, Settings(), provider_factory=factory)
        self.assertEqual(sorted(wiring.engine.agents), ["analyst", "ticket"])

    def test_a_broken_roster_or_pipeline_leaves_the_flow_out_and_the_gateway_running(self) -> None:
        for problem in (RosterError("skills/pr.md is missing"), PipelineError("pipelines/x.json: bad")):
            with self.subTest(problem=type(problem).__name__):
                target = "load_roster" if isinstance(problem, RosterError) else "load_pipelines"
                with patch.object(flow_wiring, target, side_effect=problem), self.assertLogs(flow_wiring._LOG, "WARNING") as logged:
                    self.assertIsNone(self.build())
                self.assertIn("flow tools are off", logged.output[0])

    def test_the_default_provider_factory_and_the_engine_read_the_jobs_settings(self) -> None:
        settings = Settings(jobs=JobSettings(prompt_cache=False, provider_timeout_seconds=7.5, coordinator_seconds=33.0))
        captured = {}

        def spy(agents, factory):
            captured["factory"] = factory
            return {}

        with patch.object(flow_wiring, "create_team_providers", spy), patch.object(providers.importlib.util, "find_spec", return_value=object()):
            wiring = build_flow(self.runtime, self.store, {}, PROJECTS, settings)
            made = captured["factory"](AgentConfig("analyst", "anthropic", "model", "test-key"))
        self.assertIs(made.prompt_cache, False)
        self.assertEqual(made.timeout_seconds, 7.5)
        self.assertEqual(wiring.engine.closing_seconds, 33.0)

    def test_the_gate_controller_waits_as_long_as_the_settings_say_and_decides_through_the_engine(self) -> None:
        settings = Settings(flow=FlowSettings(gate_wait_minutes=12.0))
        wiring = build_flow(self.runtime, self.store, {}, PROJECTS, settings, provider_factory=self.factory)
        self.assertEqual(wiring.gates.wait, timedelta(minutes=12))
        self.assertIs(wiring.gates.engine, wiring.engine)

    def test_the_writer_is_an_agent_of_the_engine_only_with_a_runner_whose_cli_is_installed(self) -> None:
        from batonworks.flow import team as team_module

        agents = {"writer": AgentConfig("writer", None, None, runner="claude-code")}
        for reason, expected in ((None, ["writer"]), ("not installed", [])):
            with self.subTest(reason=reason), patch.object(team_module, "availability", return_value=reason):
                wiring = build_flow(self.runtime, self.store, agents, PROJECTS, Settings(), provider_factory=self.factory)
                self.assertEqual(sorted(wiring.engine.agents), expected)
        self.assertEqual(self.made, [])  # the writer never gets a model provider

    def test_the_planner_follow_up_is_wired_into_the_engine(self) -> None:
        self.assertIsNotNone(self.build().engine.follow_up)

    def test_the_agents_keys_are_registered_as_secrets_and_the_redactor_is_the_audit_logs(self) -> None:
        audit = SimpleNamespace(secrets=[], redact_content=lambda text, limit: text[:limit])
        audit.add_secrets = lambda values: audit.secrets.extend(values)
        runtime = SimpleNamespace(audit=audit)
        agents = {"planner": configured("planner"), "ticket": AgentConfig("ticket", None, None)}
        build_flow(runtime, self.store, agents, PROJECTS, Settings(), provider_factory=self.factory)
        self.assertEqual(audit.secrets, ["test-key"])

    def test_the_roster_names_all_ten_agents(self) -> None:
        self.assertEqual(len(AGENT_NAMES), 10)


if __name__ == "__main__":
    unittest.main()
