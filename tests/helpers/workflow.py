"""Offline runtime with the real pilot playbook and fake child tools."""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from mcp.types import CallToolRequestParams, CallToolResult, TextContent, Tool

from batonworks.core.config import CONTRACTS_ROOT, HUB_ROOT, HubConfig, ServerConfig, ToolRoute
from batonworks.hub.planning.playbooks import load_playbooks
from batonworks.core.projects import LogTarget, ProjectConfig
from batonworks.hub.server import HubRuntime
from batonworks.core.settings import Settings, PolicySettings


class FakeWorkflowClient:
    def __init__(self) -> None:
        self.calls = []
        self.failure = False
        self.result = None
        self.queue = []

    async def call_tool(self, name, arguments, **kwargs):
        self.calls.append((name, arguments))
        if self.queue:
            return self.queue.pop(0)
        if name == "search" and self.result is None:
            return CallToolResult(content=[TextContent(type="text", text=json.dumps({"matches": [{"path": "app.py", "line": 1}], "total": 1}))])
        return self.result or CallToolResult(content=[TextContent(type="text", text="evidence")], is_error=self.failure)


def exposed_meanings() -> dict[str, dict]:
    """Exposed tool name -> its kept-manifest meaning in Hub names, as the Hub gives a plan's workflow."""
    hub = json.loads((HUB_ROOT / "config" / "hub.example.json").read_text(encoding="utf-8"))
    exposed = {(t["server"], t["name"]): t["exposeAs"] for f in hub["features"].values() for t in f["tools"]}
    meanings = {}
    for server_id in hub["servers"]:
        manifest = json.loads((CONTRACTS_ROOT / server_id / "manifest.json").read_text(encoding="utf-8"))
        for name, meaning in manifest["tools"].items():
            if "cache" in meaning:
                meaning = {**meaning, "cache": {**meaning["cache"], "sync_tool": exposed[server_id, meaning["cache"]["sync_tool"]]}}
            meanings[exposed[server_id, name]] = {**meaning, "server": server_id}
    return meanings


def keep_fixture_manifests(contracts: Path) -> None:
    """The default children's kept manifests, keyed by this fixture's tool names (the exposed name after `__`)."""
    by_server: dict[str, dict] = {}
    for name, meaning in exposed_meanings().items():
        tool = {key: value for key, value in meaning.items() if key != "server"}
        if "cache" in tool:
            tool["cache"] = {**tool["cache"], "sync_tool": tool["cache"]["sync_tool"].split("__")[1]}
        by_server.setdefault(meaning["server"], {})[name.split("__")[1]] = tool
    for server_id, tools in by_server.items():
        (contracts / server_id).mkdir(parents=True, exist_ok=True)
        (contracts / server_id / "manifest.json").write_text(json.dumps(
            {"schema": "batonworks.describe/v1", "protocol": "1.0", "domain": "fixture", "tools": tools}), encoding="utf-8")


def runtime_fixture(root: Path, mode: str = "enforce"):
    playbooks = load_playbooks()
    ids = {"logs": "mcp-server-logs", "source": "mcp-read-source", "jira": "mcp-jira-sync", "pr": "mcp-pr-companion", "sql": "mcp-sqlserver"}
    servers = {sid: ServerConfig(sid, "python", (), root, {}, ()) for sid in ids.values()}
    names = dict.fromkeys(name for playbook in playbooks.values() for name in playbook.tools)
    routes = tuple(ToolRoute(name.split("__")[0], ids[name.split("__")[0]], name.split("__")[1], name) for name in names)
    settings = Settings(policy=PolicySettings(mode=mode, confirm_playbook="off"))
    audit = MagicMock()
    project = ProjectConfig("orders", ("dev", "prod"), "dev", logs={"dev": LogTarget("org", "stream", "request_id")})
    runtime = HubRuntime(HubConfig(root / "hub.json", servers, routes), audit, settings,
                         projects={"orders": project}, playbooks=playbooks)
    keep_fixture_manifests(root / "contracts")
    runtime.protocol_probe.contracts_root = root / "contracts"
    client = FakeWorkflowClient()
    for sid in servers:
        tools = {}
        for route in routes:
            if route.server_id == sid:
                props = {"env": {"type": "string"}} if route.feature == "logs" and route.tool_name != "read_ai_context" else {}
                tools[route.tool_name] = Tool(name=route.tool_name, input_schema={"type": "object", "properties": props},
                                              annotations={"readOnlyHint": not (route.feature == "pr" and route.tool_name != "list_synced_prs"
                                                                               or route.exposed_name == "jira__sync_ticket")})
        runtime.child_connected(sid, client, tools)
    return runtime, client


async def call(runtime, name, arguments):
    return await runtime.call_tool(SimpleNamespace(request_id="test"), CallToolRequestParams(name=name, arguments=arguments))


async def create_plan(runtime, **overrides):
    args = {"task": "Find request failure", "playbook": "rcid-bug", "project": "orders", "env": "dev", "rcid": "request-1",
            "since": "2026-11-22T00:00:00Z", "until": "2026-11-22T01:00:00Z", **overrides}
    result = await call(runtime, "hub__plan", {key: value for key, value in args.items() if value is not None})
    if result.is_error:
        raise AssertionError(result.content)
    return re.search(r'hub_plan_id="([^"]+)"', result.content[0].text)[1]
