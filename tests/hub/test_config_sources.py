"""config_sources: the groups of a child's own `baton_health` report clear required-settings gaps they cover."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from mcp.types import CallToolResult, TextContent, Tool
from starlette.applications import Starlette
from starlette.testclient import TestClient

from batonworks.core import child_requirements as req
from batonworks.hub import hub_settings
from batonworks.core.audit import AuditLog
from batonworks.core.config import HubConfig, ServerSwitch
from batonworks.core.settings import ChildrenSettings, Settings
from batonworks.hub.children.config_sources import ConfigSources, gaps_after_reports
from batonworks.hub.admin.api import DashboardHandlers
from batonworks.hub.admin.settings_api import SettingsHandlers, settings_payload
from batonworks.hub.server import HubRuntime

LOGIN = req.MissingGroup("mssql_login", ("mssql.server", "mssql.password"))
UNNAMED = req.MissingGroup(None, ("x.one",))


MANIFEST = {"schema": "batonworks.describe/v1", "protocol": "1.0", "domain": "data", "tools": {"run": {"kind": "read"}}}
TOOLS = {name: Tool(name=name, input_schema={"type": "object"}, annotations={"readOnlyHint": True})
         for name in ("run", "baton_describe", "baton_health", "baton_fetch")}


class BcpChild:
    """A compliant child whose `baton_health` reports these groups."""

    def __init__(self, groups: dict[str, str]) -> None:
        self.health = {"schema": "batonworks.health/v1", "status": "ok", "groups": groups, "upstream": "skipped"}

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        payload = {"baton_describe": MANIFEST, "baton_health": self.health}[name]
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload))], structured_content=payload)


class AuditCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.audit = AuditLog(Path(self.tmp.name) / "audit.jsonl")

    def tearDown(self) -> None:
        self.audit.close()
        self.tmp.cleanup()

    def events(self) -> list[dict]:
        path = Path(self.tmp.name) / "audit.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
        return [event for event in map(json.loads, lines) if event.get("event") == "child_config_status"]


class RecordTest(AuditCase):
    def test_a_report_is_stored_and_audited_by_names_only_and_forget_drops_it(self) -> None:
        sources = ConfigSources(self.audit)
        sources.record("child", {"mssql_login": "local"})
        self.assertEqual(sources.report("child"), {"mssql_login": "local"})
        self.assertEqual([(e["groups"], e["ok"]) for e in self.events()], [({"mssql_login": "local"}, True)])
        sources.forget("child")
        self.assertEqual(sources.reports(), {})


class GapsTest(unittest.TestCase):
    def test_a_reported_source_clears_only_its_group(self) -> None:
        keys = {"sql": ("mssql.server", "mssql.password", "x.one"), "old": ("a.b",)}
        groups = {"sql": (LOGIN, UNNAMED)}
        self.assertEqual(gaps_after_reports(keys, groups, {"sql": {"mssql_login": "local"}}),
                         {"sql": ["x.one"], "old": ["a.b"]})
        self.assertEqual(gaps_after_reports(keys, groups, {"sql": {"mssql_login": "unset"}})["sql"],
                         ["mssql.server", "mssql.password", "x.one"])

    def test_a_child_with_every_group_reported_has_no_gap(self) -> None:
        self.assertEqual(gaps_after_reports({"sql": LOGIN.keys}, {"sql": (LOGIN,)}, {"sql": {"mssql_login": "env"}}), {})


class RuntimeTest(AuditCase):
    def runtime(self) -> HubRuntime:
        config = HubConfig(Path(self.tmp.name) / "hub.json", {}, (), incomplete={"sql": LOGIN.keys},
                           incomplete_groups={"sql": (LOGIN,)})
        return HubRuntime(config, self.audit, Settings(children=ChildrenSettings(protocol_mode="legacy")))

    async def test_a_compliant_child_health_report_clears_its_gap_until_it_reconnects_without_one(self) -> None:
        runtime = self.runtime()
        self.assertEqual(runtime.config_incomplete(), {"sql": list(LOGIN.keys)})
        runtime._starting = True  # only the probe matters here, not route registration
        runtime.child_connected("sql", BcpChild({"mssql_login": "local"}), dict(TOOLS))
        await asyncio.gather(*runtime._background)
        self.assertEqual(runtime.config_incomplete(), {})
        self.assertEqual(runtime.config_source_reports(), {"sql": {"mssql_login": "local"}})
        runtime.child_connected("sql", BcpChild({}), {"run": TOOLS["run"]})  # back as an outside server: no report
        self.assertEqual(runtime.config_incomplete(), {"sql": list(LOGIN.keys)})

    def test_without_an_event_loop_the_file_gaps_stay(self) -> None:
        runtime = self.runtime()
        runtime._start_protocol("sql", BcpChild({"mssql_login": "local"}), dict(TOOLS))
        self.assertEqual(runtime.config_incomplete(), {"sql": list(LOGIN.keys)})


class SettingsPayloadTest(unittest.TestCase):
    def settings(self) -> hub_settings.HubSettings:
        switch = ServerSwitch("sql", True, missing=LOGIN.keys, requirements="declared", missing_groups=(LOGIN,))
        old = ServerSwitch("old", True, missing=("a.b",), requirements="declared")
        return hub_settings.HubSettings(False, (switch, old), True)

    def test_reported_groups_are_not_missing(self) -> None:
        payload = settings_payload(self.settings(), {"sql": {"mssql_login": "local"}})
        self.assertEqual([item["missing"] for item in payload["servers"]], [[], ["a.b"]])
        self.assertEqual(settings_payload(self.settings())["servers"][0]["missing"], list(LOGIN.keys))

    def test_the_dashboard_hands_the_runtime_reports_to_the_settings_route(self) -> None:
        store = SimpleNamespace(read_settings=self.settings)
        runtime = SimpleNamespace(config_source_reports=lambda: {"sql": {"mssql_login": "hub"}})
        handlers = DashboardHandlers(runtime, settings=SettingsHandlers(store=store))
        with TestClient(Starlette(routes=handlers.settings.routes())) as client:
            servers = client.get("/dashboard/api/settings").json()["servers"]
        self.assertEqual(servers[0]["missing"], [])

    def test_an_explicit_report_source_is_kept(self) -> None:
        handlers = SettingsHandlers(source_reports=dict)
        first = handlers.source_reports
        handlers.use_source_reports(lambda: {})
        self.assertIs(handlers.source_reports, first)


if __name__ == "__main__":
    unittest.main()
