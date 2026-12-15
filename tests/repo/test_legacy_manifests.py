"""The legacy BCP manifests of the default children (spec 016, P3, T030)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from batonworks.core.config import CONTRACTS_ROOT, HUB_ROOT
from batonworks.hub.children.protocol_probe import LEGACY, ProtocolProbe
from scripts.check_rules import check_manifests

CONFIG = json.loads((HUB_ROOT / "config" / "hub.example.json").read_text(encoding="utf-8"))


class LegacyManifestTests(unittest.TestCase):
    def test_check_rules_accepts_the_shipped_manifests(self) -> None:
        self.assertEqual(check_manifests(HUB_ROOT), [])

    def test_check_rules_reports_a_missing_invalid_or_drifted_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config").mkdir()
            servers = {"one": {}, "two": {}, "three": {}}
            tools = [{"server": "two", "name": "read"}, {"server": "three", "name": "read"}, {"server": "three", "name": "extra"}]
            (root / "config" / "hub.example.json").write_text(json.dumps({"servers": servers, "features": {"f": {"tools": tools}}}))
            for server_id, body in (("two", {"schema": "wrong"}),
                                    ("three", {"schema": "batonworks.describe/v1", "protocol": "1.0", "domain": "x",
                                               "tools": {"read": {"kind": "read", "cache": {"missing_error": "cache_missing",
                                                                                            "sync_tool": "gone"}}}})):
                (root / "contracts" / server_id).mkdir(parents=True)
                (root / "contracts" / server_id / "manifest.json").write_text(json.dumps(body))
            problems = "\n".join(check_manifests(root))
        self.assertIn("contracts/one/manifest.json is missing", problems)
        self.assertIn("contracts/two/manifest.json is invalid", problems)
        self.assertIn("contracts/three/manifest.json does not describe extra", problems)
        self.assertIn("contracts/three/manifest.json: read syncs with gone, which it does not describe", problems)

    def test_the_five_children_report_legacy_with_their_manifest(self) -> None:
        probe = ProtocolProbe(MagicMock(), 5.0, CONTRACTS_ROOT, "legacy")
        for server_id in CONFIG["servers"]:
            with self.subTest(server_id=server_id):
                state = probe.legacy_state(server_id, "ok")
                self.assertEqual((state.state, state.reason), (LEGACY, "ok"))
                self.assertIsNotNone(state.manifest)


if __name__ == "__main__":
    unittest.main()
