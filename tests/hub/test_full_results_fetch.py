"""Result envelopes on HubRuntime and paging through `baton_fetch` (spec 016, P5, T052)."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from mcp.types import CallToolRequestParams, CallToolResult, TextContent, Tool

from tests.helpers.bcp import connect
from batonworks.core.audit import AuditLog
from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.core.settings import PolicySettings, Settings
from batonworks.hub.results.full_results import FullResultStore
from batonworks.hub.results.runtime import RESULT_META_KEY
from batonworks.hub.server import HubRuntime

MANIFEST = {"schema": "batonworks.describe/v1", "protocol": "1.0", "domain": "items",
            "tools": {"read_item": {"kind": "read", "evidence": ["row"]}}}
HEALTH = {"schema": "batonworks.health/v1", "status": "ok", "groups": {}, "upstream": "skipped"}


def envelope(rows: list[int], cursor: str | None, total: int = 4) -> dict[str, Any]:
    page: dict[str, Any] = {"returned": len(rows), "total": total, "ref": "q-1"}
    if cursor:
        page["next_cursor"] = cursor
    return {"schema": "batonworks.result/v1", "status": "partial" if cursor else "ok", "data": {"rows": rows},
            "evidence": [{"id": f"E{n}", "type": "row", "ref": f"items#{n}"} for n in rows], "page": page}


class PagingChild:
    """A compliant child whose read returns the first page; `baton_fetch` gives the rest, or `not_found` for a lost ref."""

    def __init__(self, bcp: bool = True) -> None:
        names = ("read_item", "baton_describe", "baton_health", "baton_fetch") if bcp else ("read_item",)
        self.tools = {name: Tool(name=name, input_schema={"type": "object"}, annotations={"readOnlyHint": True}) for name in names}
        self.fetches: list[dict] = []
        self.lost = False

    async def call_tool(self, name: str, arguments: dict, **_kwargs: Any) -> CallToolResult:
        if name == "baton_fetch":
            self.fetches.append(arguments)
            if self.lost:
                payload = {"schema": "batonworks.result/v1", "status": "error", "error": {"kind": "not_found", "message": "expired"}}
                return CallToolResult(content=[TextContent(type="text", text="expired")], structured_content=payload, is_error=True)
            payload = envelope([3, 4], None) if arguments["cursor"] == "c2" else envelope([5], None)
        else:
            payload = {"baton_describe": MANIFEST, "baton_health": HEALTH}.get(name, envelope([1, 2], "c2"))
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload))], structured_content=payload)


class FullResultsFetchTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.audit = AuditLog(self.root / "audit.jsonl")
        self.addCleanup(self.audit.close)

    async def runtime(self, child: PagingChild) -> HubRuntime:
        config = HubConfig(self.root / "hub.json", {"child": ServerConfig("child", "python", (), self.root, {}, ())},
                           (ToolRoute("feature", "child", "read_item", "child__read"),))
        runtime = HubRuntime(config, self.audit, Settings(policy=PolicySettings(mode="off")))
        runtime._starting = False
        runtime.full_results = FullResultStore(16, 600.0)
        connect(runtime, "child", child, dict(child.tools))
        await asyncio.gather(*list(runtime._background))
        return runtime

    async def call(self, runtime: HubRuntime, name: str, arguments: dict) -> CallToolResult:
        return await runtime.call_tool(SimpleNamespace(request_id="t"), CallToolRequestParams(name=name, arguments=arguments))

    async def test_a_cut_native_result_links_its_next_page_and_the_full_result_tool_pages_through_baton_fetch(self) -> None:
        child = PagingChild()
        runtime = await self.runtime(child)
        first = await self.call(runtime, "child__read", {})
        summary = first.meta[RESULT_META_KEY]
        self.assertEqual((summary["status"], summary["evidence"]), ("partial", ["child:E1", "child:E2"]))
        rid = summary["result_id"]
        self.assertTrue(rid.startswith("f-"))
        self.assertIn(rid, first.content[-1].text)
        second = await self.call(runtime, "hub__get_full_result", {"result_id": rid})
        self.assertFalse(second.is_error, second.content)
        self.assertEqual(child.fetches, [{"ref": "q-1", "cursor": "c2"}])
        body = json.loads(second.content[0].text)
        self.assertEqual((body["data"], body["evidence"]), ({"rows": [3, 4]}, ["child:E3", "child:E4"]))
        self.assertNotIn("next_result_id", body)

    async def test_an_expired_ref_reports_not_found(self) -> None:
        child = PagingChild()
        runtime = await self.runtime(child)
        rid = (await self.call(runtime, "child__read", {})).meta[RESULT_META_KEY]["result_id"]
        child.lost = True
        result = await self.call(runtime, "hub__get_full_result", {"result_id": rid})
        self.assertTrue(result.is_error)
        self.assertIn("not_found", result.content[0].text)

    async def test_an_unknown_child_page_id_is_refused_without_a_call(self) -> None:
        child = PagingChild()
        runtime = await self.runtime(child)
        result = await self.call(runtime, "hub__get_full_result", {"result_id": "f-000000000000"})
        self.assertTrue(result.is_error)
        self.assertEqual(child.fetches, [])

    async def test_a_legacy_child_gets_a_wrapped_summary_and_no_child_page(self) -> None:
        child = PagingChild(bcp=False)
        runtime = await self.runtime(child)
        result = await self.call(runtime, "child__read", {})
        self.assertEqual(result.meta[RESULT_META_KEY]["status"], "partial")
        self.assertNotIn("result_id", result.meta[RESULT_META_KEY])
        self.assertEqual(child.fetches, [])

    async def test_the_client_gets_the_text_and_the_summary_but_no_envelope_without_data(self) -> None:
        child = PagingChild()
        runtime = await self.runtime(child)
        bare = {"schema": "batonworks.result/v1", "status": "ok"}
        runtime.clients["child"] = SimpleNamespace(call_tool=AsyncMock(return_value=CallToolResult(
            content=[TextContent(type="text", text="45 columns")], structured_content=bare)))
        result = await self.call(runtime, "child__read", {})
        self.assertEqual((result.structured_content, result.content[0].text), (None, "45 columns"))
        self.assertEqual(result.meta[RESULT_META_KEY]["status"], "ok")


if __name__ == "__main__":
    unittest.main()
