import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import private_config
from batonworks.core.config import SECRET_PLACEHOLDER


class PrivateConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.mcps = self.tmp / "mcps"
        self.mcps.mkdir()
        self.path = self.mcps / "child.json"
        self.path.write_text('{"credentials": {}}\n', encoding="utf-8")
        self.root_patch = patch.object(private_config, "PRIVATE_ROOT", self.tmp)
        self.root_patch.start()

    def tearDown(self) -> None:
        self.root_patch.stop()
        for path in self.tmp.rglob("*"):
            if path.is_file():
                path.unlink()
        for path in sorted(self.tmp.rglob("*"), reverse=True):
            if path.is_dir():
                path.rmdir()
        self.tmp.rmdir()

    def test_set_rejects_sensitive_parent_path(self) -> None:
        with self.assertRaises(SystemExit) as caught:
            private_config.main(["set", "child", "credentials.value", json.dumps("test-secret-value")])
        self.assertIn(SECRET_PLACEHOLDER, str(caught.exception))
        self.assertNotIn("test-secret-value", self.path.read_text(encoding="utf-8"))

    def test_set_rejects_api_key_leaf(self) -> None:
        with self.assertRaises(SystemExit):
            private_config.main(["set", "child", "api_key", json.dumps("test-api-key-value")])
        self.assertNotIn("test-api-key-value", self.path.read_text(encoding="utf-8"))

    def test_keys_does_not_print_nested_secret_values(self) -> None:
        self.path.write_text(json.dumps({"credentials": {"value": "test-secret-value"}}), encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            private_config.main(["keys", "child"])
        self.assertNotIn("test-secret-value", output.getvalue())
        self.assertIn("<set>", output.getvalue())

    def test_agent_status_reports_models_without_printing_api_keys(self) -> None:
        agents = self.tmp / "agents.json"
        agents.write_text(json.dumps({
            "version": 1,
            "agents": {
                "coordinator": {
                    "provider": "openai",
                    "model": "example-model",
                    "api_key": "test-only-secret-value",
                },
            },
        }), encoding="utf-8")
        from unittest.mock import patch
        output = io.StringIO()
        with patch.object(private_config, "PRIVATE_ROOT", self.tmp), contextlib.redirect_stdout(output):
            private_config.main(["agent-status"])

        self.assertIn("analyst: provider=<unset>, model=<unset>, state=not configured", output.getvalue())
        self.assertIn("old name ignored: coordinator (now analyst); rename it in agents.json", output.getvalue())
        self.assertNotIn("test-only-secret-value", output.getvalue())

    def test_agent_status_lists_the_ten_agents_and_reports_a_model_conflict_without_failing(self) -> None:
        (self.tmp / "agents.json").write_text(json.dumps({
            "version": 1,
            "agents": {
                "writer": {"runner": "codex", "model": "shared-model-name"},
                "code-reviewer": {"provider": "openai", "model": "shared-model-name", "api_key": "test-only-secret-value"},
            },
        }), encoding="utf-8")
        from unittest.mock import patch
        output = io.StringIO()
        with patch.object(private_config, "PRIVATE_ROOT", self.tmp), contextlib.redirect_stdout(output):
            private_config.main(["agent-status"])
        text = output.getvalue()
        self.assertEqual(sum(line.split(":")[0] in ("planner", "ticket", "source", "data", "runtime", "pr", "analyst", "test",
                                                     "writer", "code-reviewer") for line in text.splitlines()), 10)
        self.assertIn("writer: runner=codex, model=shared-model-name, state=configured", text)
        self.assertIn("conflict: agents.writer.model and agents.code-reviewer.model must differ", text)
        self.assertNotIn("test-only-secret-value", text)

    def test_project_status_reports_aliases_and_envs_without_local_roots(self) -> None:
        projects = self.tmp / "projects.json"
        projects.write_text(json.dumps({
            "version": 1,
            "projects": {"orders": {"default_env": "dev", "allowed_envs": ["dev", "stg"]}},
        }), encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            private_config.main(["project-status"])
        self.assertIn("orders: default_env=dev, allowed_envs=dev,stg", output.getvalue())
        self.assertNotIn(str(self.tmp), output.getvalue())

    def test_client_status_prints_profiles_and_private_source_when_overridden(self) -> None:
        default_out = io.StringIO()
        with contextlib.redirect_stdout(default_out):
            private_config.main(["client-status"])
        text = default_out.getvalue()
        for prefix in ("default:", "antigravity:", "claude-code:", "codex:"):
            self.assertIn(prefix, text)
        self.assertIn("source=default", text)

        (self.tmp / "client_profiles.json").write_text(json.dumps({
            "version": 1,
            "profiles": {
                "antigravity": {
                    "modes": ["multi_agent", "single_agent"],
                    "default_mode": "multi_agent",
                    "mechanism": "invoke_subagent",
                    "orchestrate_models": ["pro", "inherit"],
                    "default_orchestrate_model": "pro",
                    "execute_models": ["flash", "pro"],
                    "default_execute_model": "flash",
                },
            },
        }), encoding="utf-8")
        private_out = io.StringIO()
        with contextlib.redirect_stdout(private_out):
            private_config.main(["client-status"])
        lines = {line.split(":", 1)[0]: line for line in private_out.getvalue().splitlines() if ":" in line}
        self.assertIn("source=private", lines["antigravity"])
        self.assertIn("source=default", lines["codex"])


class InitTest(unittest.TestCase):
    """`init` provisions every private file from its template, and `keys`/`set` provision the one they need."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "batonworks"
        self.private = self.root / "config" / "private"
        (self.root / "config" / "mcps").mkdir(parents=True)
        hub = {"version": 1, "servers": {"mcp-jira-sync": {}, "mcp-no-template": {}}}
        (self.root / "config" / "hub.example.json").write_text(json.dumps(hub), encoding="utf-8")
        (self.root / "config" / "mcps" / "mcp-jira-sync.example.json").write_text('{"jira": {"api_token": ""}}', encoding="utf-8")
        for name in ("projects", "agents"):
            (self.root / "config" / f"{name}.example.json").write_text("{}", encoding="utf-8")
        for target in (patch.object(private_config, "HUB_ROOT", self.root),
                       patch.object(private_config, "PRIVATE_ROOT", self.private)):
            target.start()
            self.addCleanup(target.stop)

    def run_main(self, *argv: str) -> str:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            private_config.main(list(argv))
        return output.getvalue()

    def test_init_creates_every_file_then_lists_what_to_fill(self) -> None:
        text = self.run_main("init")
        self.assertIn("created config/private/mcps/mcp-jira-sync.json", text)
        self.assertIn("no template for mcp-no-template", text)
        self.assertIn("created config/private/projects.json", text)
        self.assertIn("created config/private/agents.json", text)
        self.assertIn("Files to fill:", text)
        self.assertIn("1. config/private/mcps/mcp-jira-sync.json (Jira address, email, API token)", text)
        self.assertNotIn("mcp-no-template.json (", text)
        self.assertNotIn(str(self.root), text)

    def test_a_second_init_leaves_every_file_alone(self) -> None:
        self.run_main("init")
        edited = self.private / "projects.json"
        edited.write_text('{"mine": true}', encoding="utf-8")
        text = self.run_main("init")
        self.assertIn("exists  config/private/projects.json", text)
        self.assertNotIn("created", text)
        self.assertEqual(edited.read_text(encoding="utf-8"), '{"mine": true}')

    def test_init_for_one_server_touches_only_its_file(self) -> None:
        text = self.run_main("init", "--server", "mcp-jira-sync")
        self.assertIn("created config/private/mcps/mcp-jira-sync.json", text)
        self.assertFalse((self.private / "projects.json").exists())

    def test_init_for_an_unknown_server_is_refused(self) -> None:
        with self.assertRaises(SystemExit) as caught:
            self.run_main("init", "--server", "not-a-child")
        self.assertIn("not-a-child", str(caught.exception))

    def test_keys_and_set_provision_the_missing_file_instead_of_failing(self) -> None:
        self.assertIn("jira.api_token = <set>", self.run_main("keys", "mcp-jira-sync"))
        (self.private / "mcps" / "mcp-jira-sync.json").unlink()
        self.assertIn("set jira.host", self.run_main("set", "mcp-jira-sync", "jira.host", '"jira.example.com"'))
        saved = json.loads((self.private / "mcps" / "mcp-jira-sync.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["jira"]["host"], "jira.example.com")

    def test_keys_for_a_server_without_a_template_still_fails(self) -> None:
        with self.assertRaises(SystemExit) as caught:
            self.run_main("keys", "mcp-no-template")
        self.assertIn("No private config", str(caught.exception))

    def test_keys_reports_a_provisioning_failure_instead_of_a_missing_file(self) -> None:
        with patch.object(private_config.private_templates, "copy_if_missing", side_effect=PermissionError("denied")):
            with self.assertRaises(SystemExit) as caught:
                self.run_main("keys", "mcp-jira-sync")
        self.assertEqual(str(caught.exception), "Could not create the private config (PermissionError)")

    def test_a_template_that_cannot_be_copied_gives_exit_code_one(self) -> None:
        with patch.object(private_config.private_templates, "copy_if_missing", side_effect=OSError("denied")):
            with self.assertRaises(SystemExit) as caught:
                self.run_main("init")
        self.assertEqual(caught.exception.code, 1)

    def test_an_unreadable_template_list_gives_exit_code_one(self) -> None:
        (self.root / "config" / "hub.example.json").write_text("not json", encoding="utf-8")
        with self.assertRaises(SystemExit) as caught:
            self.run_main("init")
        self.assertIn("Could not read the template list", str(caught.exception))  # a message exits with code 1


if __name__ == "__main__":
    unittest.main()
