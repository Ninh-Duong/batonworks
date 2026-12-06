"""The private agent configuration for the ten agents (spec 011 T054, contracts/files.md)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from batonworks.llm.config import (
    AGENT_NAMES, DEFAULT_OPENCODE_BASE_URL, PROVIDERS, RETIRED_NAMES, AgentConfigError, load_agent_configs,
    read_agent_report,
)

READER_NAMES = tuple(name for name in AGENT_NAMES if name != "writer")


def entry(provider: str = "openai", model: str = "example-model", api_key: str = "test-only-key-value", **extra: str) -> dict:
    return {"provider": provider, "model": model, "api_key": api_key, **extra}


class AgentConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "agents.json"

    def write(self, agents: dict) -> None:
        self.path.write_text(json.dumps({"version": 1, "agents": agents}), encoding="utf-8")

    def load(self) -> dict:
        return load_agent_configs(path=self.path, private_root=self.root)

    def test_the_ten_agents_are_the_ten_names_of_the_spec(self) -> None:
        self.assertEqual(AGENT_NAMES, ("planner", "ticket", "source", "data", "runtime", "pr", "analyst", "test", "writer",
                                       "code-reviewer"))

    def test_without_a_file_every_agent_is_unconfigured(self) -> None:
        configs = self.load()
        self.assertTrue(set(AGENT_NAMES) <= set(configs))
        self.assertFalse(any(item.configured for item in configs.values()))

    def test_loads_each_supported_provider_without_repr_leaking_key(self) -> None:
        providers = ("openai", "gemini", "anthropic")
        self.write({name: entry(providers[index % 3]) for index, name in enumerate(READER_NAMES)})
        configs = self.load()
        self.assertEqual({configs[name].provider for name in READER_NAMES}, set(providers))
        self.assertTrue(all(configs[name].configured for name in READER_NAMES))
        self.assertNotIn("test-only-key-value", repr(configs["analyst"]))
        self.assertFalse(configs["writer"].configured)

    def test_an_empty_key_model_or_placeholder_leaves_only_that_agent_unconfigured(self) -> None:
        self.write({
            "planner": entry(api_key=""), "ticket": entry(model=""), "source": entry(api_key="<SET_BY_USER>"),
            "data": entry(),
        })
        configs = self.load()
        self.assertEqual([name for name in ("planner", "ticket", "source", "data") if configs[name].configured], ["data"])

    def test_the_old_role_names_are_ignored_with_a_warning_that_names_the_new_agent(self) -> None:
        self.write({"coordinator": entry(model="old-analyst"), "logs": entry(model="old-runtime"), "sql": entry(model="old-data"),
                    "jira": entry(model="old-ticket"), "source": entry(model="same")})
        with self.assertLogs("batonworks.llm.config", "WARNING") as logs:
            configs = self.load()
        for old, new in RETIRED_NAMES.items():
            self.assertFalse(configs[new].configured, new)  # the old entry is not read as the new agent
            self.assertNotIn(old, configs)
        self.assertEqual(configs["source"].model, "same")
        self.assertEqual(sorted(record.getMessage() for record in logs.records), sorted(
            f"agents.json entry '{old}' is no longer read; rename it to '{new}'" for old, new in RETIRED_NAMES.items()))
        self.assertEqual(RETIRED_NAMES, {"coordinator": "analyst", "logs": "runtime", "sql": "data", "jira": "ticket"})

    def test_the_report_lists_the_ignored_old_names(self) -> None:
        self.write({"coordinator": entry(), "planner": entry()})
        report = read_agent_report(path=self.path, private_root=self.root)
        self.assertEqual(report.ignored_names, ("coordinator",))
        self.assertIsNone(report.conflict)

    def test_an_old_name_next_to_its_new_name_keeps_the_new_entry(self) -> None:
        self.write({"coordinator": entry(model="stale"), "analyst": entry(model="current")})
        with self.assertLogs("batonworks.llm.config", "WARNING"):
            configs = self.load()
        self.assertEqual(configs["analyst"].model, "current")

    def test_the_writer_takes_a_runner_and_a_model_only(self) -> None:
        self.write({"writer": {"runner": "claude-code", "model": "writer-model"}})
        writer = self.load()["writer"]
        self.assertEqual((writer.runner, writer.model, writer.configured), ("claude-code", "writer-model", True))
        self.write({"writer": {"runner": "codex", "model": ""}})
        self.assertTrue(self.load()["writer"].configured)  # the CLI picks its own model
        self.write({"writer": {"runner": "<SET_BY_USER>", "model": "<SET_BY_USER>"}})
        self.assertFalse(self.load()["writer"].configured)
        for bad in ({"runner": "vim"}, {"runner": "codex", "provider": "openai"}, {"runner": "codex", "api_key": "k"}):
            with self.subTest(bad=bad):
                self.write({"writer": bad})
                with self.assertRaises(AgentConfigError):
                    self.load()

    def test_only_the_writer_takes_a_runner(self) -> None:
        self.write({"planner": {**entry(), "runner": "codex"}})
        with self.assertRaisesRegex(AgentConfigError, "runner"):
            self.load()

    def test_the_writer_and_the_code_reviewer_may_not_share_a_model(self) -> None:
        self.write({"writer": {"runner": "codex", "model": "same-model"}, "code-reviewer": entry(model="same-model")})
        with self.assertRaises(AgentConfigError) as raised:
            self.load()
        message = str(raised.exception)
        self.assertIn("agents.writer.model", message)
        self.assertIn("agents.code-reviewer.model", message)
        self.assertNotIn("same-model", message)  # names the settings, never the values
        self.assertEqual(read_agent_report(path=self.path, private_root=self.root).conflict, message)

    def test_different_or_unset_models_are_no_conflict(self) -> None:
        self.write({"writer": {"runner": "codex", "model": "a"}, "code-reviewer": entry(model="b")})
        self.assertEqual(len(self.load()), len(AGENT_NAMES))
        self.write({"writer": {"runner": "codex", "model": ""}, "code-reviewer": entry(model="")})
        self.assertIsNone(read_agent_report(path=self.path, private_root=self.root).conflict)

    def test_rejects_unknown_role_provider_and_path_outside_private_root(self) -> None:
        self.write({"surprise": {}})
        with self.assertRaises(AgentConfigError):
            self.load()
        self.write({"analyst": {"provider": "other", "model": "model", "api_key": "key"}})
        with self.assertRaises(AgentConfigError):
            self.load()
        with self.assertRaises(AgentConfigError):
            load_agent_configs(path=self.root.parent / "outside.json", private_root=self.root)

    def test_opencode_provider_defaults_and_validates_base_url(self) -> None:
        self.write({"analyst": entry("opencode"), "runtime": entry("opencode", base_url="http://localhost:8080/v1/")})
        configs = self.load()
        self.assertEqual(configs["analyst"].base_url, DEFAULT_OPENCODE_BASE_URL)
        self.assertEqual(configs["runtime"].base_url, "http://localhost:8080/v1")
        for bad in (entry("openai", base_url="https://example.com/v1"), entry("opencode", base_url="http://example.com/v1"),
                    entry("opencode", base_url="https://user:pass@example.com/v1")):
            self.write({"analyst": bad})
            with self.assertRaises(AgentConfigError):
                self.load()

    def test_the_template_lists_the_ten_agents_and_loads_unconfigured(self) -> None:
        from batonworks.core.config import HUB_ROOT

        template = HUB_ROOT / "config" / "agents.example.json"
        raw = json.loads(template.read_text(encoding="utf-8"))
        self.assertEqual(tuple(raw["agents"]), AGENT_NAMES)
        for name in READER_NAMES:
            self.assertEqual(set(raw["agents"][name]), {"provider", "model", "api_key", "base_url"}, name)
        self.assertEqual(set(raw["agents"]["writer"]), {"runner", "model"})
        self.assertTrue(all(name in raw["_comment"] for name in PROVIDERS))
        self.assertIn("claude-code", raw["_comment"])
        self.path.write_text(template.read_text(encoding="utf-8"), encoding="utf-8")
        self.assertFalse(any(item.configured for item in self.load().values()))


if __name__ == "__main__":
    unittest.main()
