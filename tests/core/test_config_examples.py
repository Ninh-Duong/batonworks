import json
import math
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse

from batonworks.core import config
from batonworks.core.config import HUB_ROOT
from batonworks.core.projects import load_projects
from batonworks.core.settings import parse_settings
from batonworks.llm.config import read_agent_report


class ConfigExamplesTest(unittest.TestCase):
    def test_every_example_config_is_valid_json_object(self) -> None:
        paths = sorted((HUB_ROOT / "config").rglob("*.example.json"))
        self.assertGreaterEqual(len(paths), 2)
        for path in paths:
            with self.subTest(path=path.relative_to(HUB_ROOT)):
                self.assertIsInstance(json.loads(path.read_text(encoding="utf-8")), dict)

    def test_the_sql_server_template_lists_every_key_the_child_reads(self) -> None:
        config = json.loads((HUB_ROOT / "config" / "mcps" / "mcp-sqlserver.example.json").read_text(encoding="utf-8"))
        for key in ("connect_timeout", "query_timeout", "lock_timeout_ms", "masked_column_patterns", "context_directory"):
            self.assertIn(key, config["mssql"])

    def test_every_child_config_example_has_valid_launch_fields(self) -> None:
        paths = sorted((HUB_ROOT / "config" / "mcps").glob("*.example.json"))
        self.assertTrue(paths)
        for path in paths:
            with self.subTest(path=path.name):
                config = json.loads(path.read_text(encoding="utf-8"))
                transport = config.get("transport")
                self.assertIn(transport, ("stdio", "streamable-http"))
                if transport == "stdio":
                    self.assertIsInstance(config.get("command"), str)
                    self.assertTrue(config["command"].strip())
                    self.assertIsInstance(config.get("cwd"), str)
                    self.assertTrue(config["cwd"].strip())
                    self.assertIsInstance(config.get("args", []), list)
                    self.assertTrue(all(isinstance(arg, str) for arg in config.get("args", [])))
                    self.assertIsInstance(config.get("env", {}), dict)
                    self.assertTrue(all(isinstance(key, str) and isinstance(value, str) for key, value in config.get("env", {}).items()))
                    self.assertIsInstance(config.get("inheritEnv", []), list)
                    self.assertTrue(all(isinstance(name, str) for name in config.get("inheritEnv", [])))
                else:
                    parsed = urlparse(str(config.get("url", "")))
                    self.assertIn(parsed.scheme, ("https", "http"))
                    self.assertTrue(parsed.hostname)
                    if parsed.scheme == "http":
                        self.assertIn(parsed.hostname, ("127.0.0.1", "localhost", "::1"))
                    self.assertIsInstance(config.get("headers", {}), dict)
                    self.assertTrue(all(isinstance(k, str) and k.strip() and isinstance(v, str)
                                        for k, v in config.get("headers", {}).items()))
                for key, default in (("timeoutSeconds", 60), ("connectTimeoutSeconds", 120)):
                    timeout = config.get(key, default)
                    self.assertIsInstance(timeout, (int, float))
                    self.assertNotIsInstance(timeout, bool)
                    self.assertTrue(math.isfinite(timeout) and timeout > 0)

    def test_hub_example_has_only_disabled_routes_to_known_servers(self) -> None:
        config = json.loads((HUB_ROOT / "config" / "hub.example.json").read_text(encoding="utf-8"))
        self.assertEqual(type(config.get("version")), int)
        self.assertEqual(config["version"], 1)
        self.assertIsInstance(config.get("servers"), dict)
        self.assertIsInstance(config.get("features"), dict)
        self.assertTrue(all(item.get("enabled") is False for item in config["servers"].values()))
        for feature in config["features"].values():
            self.assertIs(feature.get("enabled"), False)
            for tool in feature.get("tools", []):
                self.assertIn(tool.get("server"), config["servers"])


    def test_every_default_child_has_one_https_repository_url_for_setup_to_clone(self) -> None:
        servers = json.loads((HUB_ROOT / "config" / "hub.example.json").read_text(encoding="utf-8"))["servers"]
        owners = set()
        for server_id, server in servers.items():
            url = urlparse(server.get("repository", ""))
            self.assertEqual((url.scheme, url.netloc), ("https", "github.com"), server_id)
            self.assertTrue(url.path.endswith(f"/{server_id}.git"), server_id)
            self.assertFalse(url.username or url.password or url.query, server_id)  # never a credential in a tracked URL
            owners.add(url.path.split("/")[1])
        self.assertEqual(len(owners), 1)

    def test_hub_example_cache_ttls_skip_writes_and_pr_data(self) -> None:
        config = json.loads((HUB_ROOT / "config" / "hub.example.json").read_text(encoding="utf-8"))
        ttl = {tool["name"]: tool.get("cacheSeconds", 0) for feature in config["features"].values() for tool in feature["tools"]}
        for name in ("jira_sync_ticket", "export_openobserve_logs", "sync_my_open_prs", "get_pr_context_pack"):
            self.assertEqual(ttl[name], 0, name)
        pr_tools = {tool["name"] for tool in config["features"]["pr"]["tools"]} - {"check_bitbucket_connection"}
        self.assertTrue(pr_tools)
        self.assertEqual({ttl[name] for name in pr_tools}, {0})
        for name in ("jira_check_connection", "check_bitbucket_connection", "list_openobserve_organizations"):
            self.assertEqual(ttl[name], 300, name)
        for name in ("search_openobserve_logs", "query_logs", "jira_read_ticket", "read_ai_context"):
            self.assertEqual(ttl[name], 60, name)
        self.assertTrue(all(isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
                            for value in ttl.values()))

def _key_paths(value: object, prefix: str = "") -> set[str]:
    if not isinstance(value, dict):
        return set()
    return {path for key, item in value.items() for path in ({f"{prefix}{key}"} | _key_paths(item, f"{prefix}{key}."))}


class FullExamplesTest(unittest.TestCase):
    """The `*.full.example.json` files are complete samples: never copied by Setup, but every one must really load."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.private = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _read(self, relative: str) -> dict:
        return json.loads((HUB_ROOT / "config" / relative).read_text(encoding="utf-8"))

    def test_every_child_starter_has_a_full_sample_with_all_its_keys_and_no_placeholder(self) -> None:
        for starter in sorted((HUB_ROOT / "config" / "mcps").glob("mcp-*.example.json")):
            if starter.name.endswith(".full.example.json"):
                continue
            with self.subTest(starter=starter.name):
                full = starter.with_name(starter.name.replace(".example.json", ".full.example.json"))
                self.assertTrue(full.is_file())
                sample = json.loads(full.read_text(encoding="utf-8"))
                self.assertLessEqual(_key_paths(json.loads(starter.read_text(encoding="utf-8"))), _key_paths(sample))
                # A placeholder would make the Hub skip the child as `credentials required`.
                self.assertNotIn("<SET_BY_USER>", json.dumps(sample))

    def test_every_child_full_sample_is_accepted_by_the_hub_as_that_childs_private_file(self) -> None:
        parent = Path(self.tmp.name).resolve()
        root = parent / "batonworks"
        (root / "config" / "private" / "mcps").mkdir(parents=True)
        shutil.copy2(HUB_ROOT / "config" / "hub.example.json", root / "config" / "hub.example.json")
        children = list(self._read("hub.example.json")["servers"])
        for child in children:
            (parent / child).mkdir()
            shutil.copy2(HUB_ROOT / "config" / "mcps" / f"{child}.full.example.json", root / "config" / "private" / "mcps" / f"{child}.json")
        private = root / "config" / "private"
        with patch.object(config, "HUB_ROOT", root), patch.object(config, "PRIVATE_ROOT", private),                 patch.object(config, "_DEFAULT_CONFIG", private / "hub.json"):
            private.joinpath("hub.json").write_text(json.dumps(
                {"version": 1, "servers": {child: {"enabled": True} for child in children}, "features": {}}), encoding="utf-8")
            loaded = config.load_config()
        self.assertEqual(set(loaded.servers), set(children))
        self.assertEqual(loaded.unavailable, {})

    def test_projects_full_sample_loads_with_every_optional_key(self) -> None:
        shutil.copy2(HUB_ROOT / "config" / "projects.full.example.json", self.private / "projects.json")
        projects = load_projects(private_root=self.private)
        self.assertEqual(set(projects), {"example-service", "example-readonly"})
        full = projects["example-service"]
        self.assertEqual(set(full.logs), {"dev", "stg", "prod"})
        self.assertEqual(set(full.sql), {"dev", "stg", "prod"})
        self.assertIsNotNone(full.write)
        self.assertEqual(projects["example-readonly"].allowed_envs, ("stg", "prod"))

    def test_agents_full_sample_loads_and_every_agent_is_configured_except_for_the_keys(self) -> None:
        shutil.copy2(HUB_ROOT / "config" / "agents.full.example.json", self.private / "agents.json")
        report = read_agent_report(private_root=self.private)
        self.assertIsNone(report.conflict)
        self.assertEqual(report.configs["writer"].runner, "claude-code")
        self.assertEqual({config.provider for name, config in report.configs.items() if name != "writer"},
                         {"openai", "gemini", "anthropic", "opencode"})

    def test_hub_private_sample_holds_only_known_servers_features_and_valid_settings(self) -> None:
        sample = self._read("hub.private.example.json")
        defaults = self._read("hub.example.json")
        self.assertLessEqual(set(sample["servers"]), set(defaults["servers"]))
        self.assertLessEqual(set(sample["features"]), set(defaults["features"]))
        self.assertTrue(all("tools" not in feature for feature in sample["features"].values()))
        parse_settings(sample["settings"])


if __name__ == "__main__":
    unittest.main()
