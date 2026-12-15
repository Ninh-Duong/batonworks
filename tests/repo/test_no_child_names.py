"""The Hub's policy, workflow and agents name no child tool (spec 016, P4, T040): they read the tool's meaning instead."""
from __future__ import annotations

import json
import re
import unittest

from batonworks.core.config import HUB_ROOT

SRC = HUB_ROOT / "src" / "batonworks"
CHECKED = (*sorted((SRC / "hub" / "planning").glob("*.py")), SRC / "core" / "tool_meta.py", SRC / "hub" / "server.py",
           *sorted((SRC / "agents").glob("*.py")))
CONFIG = json.loads((HUB_ROOT / "config" / "hub.example.json").read_text(encoding="utf-8"))
ROUTES = [tool for feature in CONFIG["features"].values() for tool in feature["tools"]]
PREFIXES = sorted({tool["exposeAs"].split("__")[0] for tool in ROUTES})
NAME = re.compile(r"\b(?:" + "|".join(map(re.escape, PREFIXES)) + r")__\w*")
SERVERS = re.compile("|".join(map(re.escape, CONFIG["servers"])))


class NoChildNamesTest(unittest.TestCase):
    def test_no_exposed_tool_name_or_child_prefix_is_written_in_the_core_paths(self) -> None:
        found = [f"{path.relative_to(HUB_ROOT).as_posix()}:{number}: {match}"
                 for path in CHECKED for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                 for match in NAME.findall(line)]
        self.assertEqual(found, [])

    def test_no_agent_module_names_a_child_server(self) -> None:
        found = [path.name for path in sorted((SRC / "agents").glob("*.py")) if SERVERS.search(path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [])

    def test_no_legacy_parser_or_kept_manifest_is_left(self) -> None:
        sources = [*SRC.rglob("*.py"), *(HUB_ROOT / "schemas").glob("*.json")]
        self.assertEqual([p.name for p in sources if "legacy_parser" in p.read_text(encoding="utf-8")], [])
        self.assertEqual(sorted((HUB_ROOT / "contracts").glob("*/manifest.json")), [])

    def test_the_patterns_match_what_they_are_meant_to_catch(self) -> None:
        self.assertTrue(NAME.search('if tool == "jira__read_ticket":'))
        self.assertTrue(NAME.search('name.startswith("source__")'))
        self.assertFalse(NAME.search('KB_PREFIX = "kb__"'))
        self.assertTrue(SERVERS.search('"mcp-jira-sync"'))


if __name__ == "__main__":
    unittest.main()
