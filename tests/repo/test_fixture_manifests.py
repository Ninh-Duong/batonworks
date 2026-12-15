"""The test fixture manifests of the default children: what each real child's `baton_describe` answers (spec 016)."""
from __future__ import annotations

import json
import unittest

from batonworks.core.child_protocol import validate_payload
from batonworks.core.config import HUB_ROOT
from tests.helpers.bcp import fixture_manifest

CONFIG = json.loads((HUB_ROOT / "config" / "hub.example.json").read_text(encoding="utf-8"))


class FixtureManifestTests(unittest.TestCase):
    def test_each_default_child_has_a_valid_manifest_of_exactly_its_allowlisted_tools(self) -> None:
        tools = [tool for feature in CONFIG["features"].values() for tool in feature["tools"]]
        for server_id in CONFIG["servers"]:
            with self.subTest(server_id=server_id):
                payload = fixture_manifest(server_id)
                self.assertEqual(validate_payload("describe", payload), [])
                self.assertEqual(set(payload["tools"]), {tool["name"] for tool in tools if tool["server"] == server_id})
                for name, meaning in payload["tools"].items():
                    self.assertIn(meaning.get("cache", {}).get("sync_tool", name), payload["tools"], name)


if __name__ == "__main__":
    unittest.main()
