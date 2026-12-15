"""The child protocol on HubRuntime (spec 016, FR-012 to FR-014): routes by state, tool meaning in `_meta`, status,
reserved tools, and the manifest pin."""
from __future__ import annotations

import asyncio
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from mcp.types import CallToolRequestParams, CallToolResult, TextContent, Tool

from batonworks.core.audit import AuditLog
from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.core.settings import ChildrenSettings, PolicySettings, SecuritySettings, Settings
from batonworks.core.tool_meta import TOOL_META_KEY
from batonworks.hub.children.protocol_runtime import MANIFEST_PIN_TOOL
from batonworks.hub.server import HubRuntime

ROUTES = (
    ToolRoute("feature", "child", "read_item", "child__read"),
    ToolRoute("feature", "child", "extra", "child__extra"),
    ToolRoute("feature", "child", "baton_fetch", "child__fetch"),
)
MANIFEST = {
    "schema": "batonworks.describe/v1", "protocol": "1.0", "domain": "items",
    "tools": {"read_item": {"kind": "read", "entities": {"project": "project"}}},
}
HEALTH = {"schema": "batonworks.health/v1", "status": "ok", "groups": {}, "upstream": "skipped"}


def read_only(name: str) -> Tool:
    return Tool(name=name, description=f"{name} tool", input_schema={"type": "object"}, annotations={"readOnlyHint": True})


TOOLS = {name: read_only(name) for name in ("read_item", "extra", "baton_describe", "baton_health", "baton_fetch")}


class FakeChild:
    def __init__(self, bcp: bool = True, manifest: Any = MANIFEST, gate: asyncio.Event | None = None) -> None:
        self.tools = dict(TOOLS) if bcp else {name: tool for name, tool in TOOLS.items() if not name.startswith("baton_")}
        self.manifest, self.gate = manifest, gate
        self.calls: list[str] = []

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        self.calls.append(name)
        if self.gate is not None:
            await self.gate.wait()
        payload = {"baton_describe": self.manifest, "baton_health": HEALTH}.get(name, {"ok": True})
        return CallToolResult(content=[TextContent(type="text", text="ok")], structured_content=payload)


class ServerProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.audit = AuditLog(self.root / "audit.jsonl")
        self.addCleanup(self.audit.close)
        child = ServerConfig("child", "python", (), self.root, {}, (), timeout_seconds=60.0)
        self.config = HubConfig(self.root / "hub.json", {"child": child}, ROUTES)

    def runtime(self, *, mode: str = "strict", pins: bool = False, pin_mode: str = "warn") -> HubRuntime:
        settings = Settings(children=ChildrenSettings(protocol_mode=mode), policy=PolicySettings(mode="off"),
                            security=SecuritySettings(tool_pin_mode=pin_mode))
        runtime = HubRuntime(self.config, self.audit, settings, pin_path=self.root / "pins.json" if pins else None)
        runtime._starting = False
        return runtime

    async def connect(self, runtime: HubRuntime, child: Any) -> None:
        runtime.child_connected("child", child, dict(child.tools))
        await asyncio.gather(*list(runtime._background))

    def exposed(self, runtime: HubRuntime) -> dict[str, Tool]:
        return {tool.name: tool for tool in runtime.public_tools if not tool.name.startswith("hub__")}

    def events(self, name: str) -> list[dict]:
        lines = (self.root / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        return [event for event in map(json.loads, lines) if event["event"] == name]

    async def test_a_compliant_child_routes_only_described_tools_with_their_meaning(self) -> None:
        runtime = self.runtime()
        await self.connect(runtime, FakeChild())
        exposed = self.exposed(runtime)
        self.assertEqual(sorted(exposed), ["child__read"])
        self.assertEqual(exposed["child__read"].meta[TOOL_META_KEY],
                         {"kind": "read", "entities": {"project": "project"}, "server": "child"})
        skipped = {event["tool"]: event["reason"] for event in self.events("route.skipped")}
        self.assertEqual(skipped["extra"], "not described by the child's manifest")
        self.assertEqual(skipped["baton_fetch"], "reserved protocol tool")
        self.assertEqual(runtime.protocol_status(), {"child": {"state": "compliant", "reason": "ok", "protocol": "1.0"}})

    async def test_a_pending_child_is_held_back_until_its_probe_settles(self) -> None:
        runtime = self.runtime()
        gate = asyncio.Event()
        runtime.child_connected("child", FakeChild(gate=gate), dict(TOOLS))
        self.assertEqual(self.exposed(runtime), {})
        self.assertEqual(runtime.protocol_status()["child"]["state"], "pending")
        gate.set()
        await asyncio.gather(*list(runtime._background))
        self.assertIn("child__read", self.exposed(runtime))

    async def test_a_rejected_child_is_not_routed_and_others_keep_working(self) -> None:
        runtime = self.runtime()
        await self.connect(runtime, FakeChild(manifest={"schema": "nope"}))
        self.assertEqual(self.exposed(runtime), {})
        self.assertEqual(runtime.protocol_status()["child"], {"state": "rejected", "reason": "invalid_manifest"})
        self.assertEqual(self.events("child.protocol.rejected")[0]["reason"], "invalid_manifest")

    async def test_a_cache_sync_tool_is_named_in_hub_terms_and_listed_as_a_cache_refresh(self) -> None:
        manifest = copy.deepcopy(MANIFEST)
        manifest["tools"]["read_item"]["cache"] = {"missing_error": "cache_missing", "sync_tool": "extra"}
        manifest["tools"]["extra"] = {"kind": "cache_sync", "writes": "local_cache"}
        child = FakeChild(manifest=manifest)
        child.tools["extra"] = Tool(name="extra", input_schema={"type": "object"}, annotations={"readOnlyHint": False})
        runtime = self.runtime()
        await self.connect(runtime, child)
        self.assertEqual(self.exposed(runtime)["child__read"].meta[TOOL_META_KEY]["cache"]["sync_tool"], "child__extra")
        self.assertEqual(runtime._call_facts["child__read"].meaning["cache"]["sync_tool"], "child__extra")
        self.assertEqual(runtime.cache_refresh_tools(["child"]), ["child__extra"])
        self.assertEqual(runtime.cache_refresh_tools(["other"]), [])

    async def test_a_cache_sync_tool_that_is_not_routed_drops_the_cache_declaration(self) -> None:
        manifest = copy.deepcopy(MANIFEST)
        manifest["tools"]["read_item"]["cache"] = {"missing_error": "cache_missing", "sync_tool": "unrouted"}
        manifest["tools"]["unrouted"] = {"kind": "cache_sync", "writes": "local_cache"}
        child = FakeChild(manifest=manifest)
        child.tools["unrouted"] = Tool(name="unrouted", input_schema={"type": "object"}, annotations={"readOnlyHint": False})
        runtime = self.runtime()
        await self.connect(runtime, child)
        self.assertNotIn("cache", self.exposed(runtime)["child__read"].meta[TOOL_META_KEY])

    async def test_by_default_a_child_without_baton_describe_is_rejected_and_nothing_is_read_or_called(self) -> None:
        runtime, child = self.runtime(mode="strict"), FakeChild(bcp=False)
        (self.root / "contracts" / "child").mkdir(parents=True)  # a leftover kept manifest is never read
        (self.root / "contracts" / "child" / "manifest.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
        runtime.child_connected("child", child, dict(child.tools))
        self.assertEqual(runtime.protocol_status()["child"], {"state": "rejected", "reason": "not_bcp"})
        self.assertEqual(self.exposed(runtime), {})
        self.assertEqual(child.calls, [])
        self.assertEqual(self.events("child.protocol.rejected")[0]["reason"], "not_bcp")
        self.assertEqual(Settings().children.protocol_mode, "strict")

    async def test_in_legacy_mode_an_outside_server_is_routed_without_meanings(self) -> None:
        runtime, child = self.runtime(mode="legacy"), FakeChild(bcp=False)
        runtime.child_connected("child", child, dict(child.tools))
        self.assertEqual(runtime.protocol_status()["child"]["state"], "legacy")
        self.assertNotIn(TOOL_META_KEY, self.exposed(runtime)["child__read"].meta or {})
        self.assertEqual(child.calls, [])

    async def test_hub_status_reports_the_protocol_state(self) -> None:
        runtime = self.runtime()
        await self.connect(runtime, FakeChild())
        result = await runtime.call_tool(SimpleNamespace(request_id="s"), CallToolRequestParams(name="hub__status", arguments={}))
        self.assertEqual(json.loads(result.content[0].text)["protocol"]["child"]["state"], "compliant")

    async def test_a_changed_manifest_is_audited_and_held_under_enforce(self) -> None:
        runtime = self.runtime(pins=True, pin_mode="enforce")
        await self.connect(runtime, FakeChild())
        self.assertIn("child__read", self.exposed(runtime))
        changed = copy.deepcopy(MANIFEST)
        changed["tools"]["read_item"]["entities"] = {"project": "project", "env": "env"}
        runtime.supervisors["child"] = SimpleNamespace(tools=dict(TOOLS))
        runtime.clients["child"] = FakeChild(manifest=changed)
        await runtime.child_tools_changed("child")
        await asyncio.gather(*list(runtime._background))
        self.assertEqual(len(self.events("child.protocol.changed")), 1)
        self.assertIn(MANIFEST_PIN_TOOL, [e["tool"] for e in self.events("tool.definition.changed")])
        self.assertNotIn("child__read", self.exposed(runtime))
        runtime.accept_pins("child")
        self.assertIn("child__read", self.exposed(runtime))


if __name__ == "__main__":
    unittest.main()
