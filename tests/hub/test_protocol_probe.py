"""The Batonworks Child Protocol probe (spec 016, FR-010 to FR-014, FR-020): first state, describe, rejections, audit."""
from __future__ import annotations

import asyncio
import copy
import json
import tempfile
import unittest
from pathlib import Path

from mcp.types import CallToolResult, TextContent, Tool

from batonworks.core.audit import AuditLog
from batonworks.hub.children.protocol_probe import COMPLIANT, LEGACY, PENDING, REJECTED, ProtocolProbe, first_state

MANIFEST = {
    "schema": "batonworks.describe/v1", "protocol": "1.0", "domain": "items",
    "tools": {"read_item": {"kind": "read", "entities": {"project": "project"}}},
}
HEALTH = {"schema": "batonworks.health/v1", "status": "ok", "groups": {"account": "local"}, "upstream": "skipped"}


def read_only(name: str) -> Tool:
    return Tool(name=name, input_schema={"type": "object"}, annotations={"readOnlyHint": True})


TOOLS = {name: read_only(name) for name in ("read_item", "baton_describe", "baton_health", "baton_fetch")}
PLAIN = {"read_item": read_only("read_item")}


def structured(payload: object) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text="summary")], structured_content=payload)


class FakeChild:
    def __init__(self, describe: object = MANIFEST, health: object = HEALTH, delay: float = 0.0) -> None:
        self.answers = {"baton_describe": describe, "baton_health": health}
        self.delay = delay
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        self.calls.append((name, arguments))
        await asyncio.sleep(self.delay)
        return structured(self.answers[name])


class FirstStateTest(unittest.TestCase):
    def test_listing_baton_describe_decides_the_state_known_at_connect(self) -> None:
        self.assertEqual(first_state(TOOLS, "legacy").state, PENDING)
        self.assertEqual(first_state(PLAIN, "legacy").state, LEGACY)
        strict = first_state(PLAIN, "strict")
        self.assertEqual((strict.state, strict.reason), (REJECTED, "not_bcp"))


class ProbeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.audit = AuditLog(self.root / "audit.jsonl")

    def tearDown(self) -> None:
        self.audit.close()
        self.tmp.cleanup()

    def events(self, prefix: str = "child.protocol") -> list[dict]:
        path = self.root / "audit.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
        return [event for event in map(json.loads, lines) if event["event"].startswith(prefix)]

    async def probe(self, child: object, tools: dict | None = None, timeout: float = 1.0):
        return await ProtocolProbe(self.audit, timeout).probe("child", child, TOOLS if tools is None else tools)

    async def test_a_marker_and_a_valid_manifest_make_the_child_compliant(self) -> None:
        child = FakeChild()
        state, groups = await self.probe(child)
        self.assertEqual((state.state, state.reason, state.protocol), (COMPLIANT, "ok", "1.0"))
        self.assertEqual(state.manifest.tools["read_item"].kind, "read")
        self.assertEqual(len(state.manifest_hash), 64)
        self.assertEqual(groups, {"account": "local"})
        self.assertEqual(child.calls, [("baton_describe", {}), ("baton_health", {"check": "config"})])
        self.assertEqual([e["event"] for e in self.events()], ["child.protocol.accepted"])

    def test_a_state_settled_at_connect_is_audited_without_a_manifest(self) -> None:
        probe = ProtocolProbe(self.audit, 1.0)
        probe.audit_first("child", first_state(PLAIN, "strict"), 1)
        probe.audit_first("outside", first_state(PLAIN, "legacy"), 1)
        events = self.events()
        self.assertEqual([(e["event"], e.get("reason"), e.get("state")) for e in events],
                         [("child.protocol.rejected", "not_bcp", None), ("child.protocol.accepted", None, "legacy")])
        self.assertFalse(events[1]["manifest"])

    async def test_an_invalid_manifest_is_rejected_and_audits_paths_not_values(self) -> None:
        bad = copy.deepcopy(MANIFEST)
        bad["tools"]["read_item"]["kind"] = "token-sk-abcdef"
        state, groups = await self.probe(FakeChild(describe=bad))
        self.assertEqual((state.state, state.reason, groups), (REJECTED, "invalid_manifest", None))
        audit_text = (self.root / "audit.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("token-sk-abcdef", audit_text)
        self.assertIn("tools/read_item/kind", audit_text)

    async def test_a_describe_timeout_is_rejected(self) -> None:
        state, _ = await self.probe(FakeChild(delay=5), timeout=0.05)
        self.assertEqual((state.state, state.reason), (REJECTED, "describe_failed"))

    async def test_a_manifest_tool_the_child_does_not_list_is_rejected(self) -> None:
        tools = {name: tool for name, tool in TOOLS.items() if name != "read_item"}
        state, _ = await self.probe(FakeChild(), tools=tools)
        self.assertEqual((state.state, state.reason), (REJECTED, "manifest_tool_missing"))

    async def test_an_invalid_health_answer_is_rejected(self) -> None:
        state, _ = await self.probe(FakeChild(health={"status": "fine"}))
        self.assertEqual((state.state, state.reason), (REJECTED, "health_failed"))

    async def test_an_unsupported_protocol_is_rejected(self) -> None:
        state, _ = await self.probe(FakeChild(describe={**MANIFEST, "protocol": "2.0"}))
        self.assertEqual((state.state, state.reason), (REJECTED, "unsupported_protocol"))


if __name__ == "__main__":
    unittest.main()
