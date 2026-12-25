"""Code and ticket reads reach the client whole and in order (spec 022, FR-003); logs and SQL are still condensed."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from mcp.types import CallToolRequestParams, CallToolResult, TextContent

from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.core.settings import PolicySettings, ResultsSettings, Settings
from batonworks.hub.results.condense import cut_end, fair_share
from batonworks.hub.results.full_results import FullResultStore
from batonworks.hub.results.shape import CONDENSED_META_KEY
from batonworks.hub.server import HubRuntime
from tests.helpers.bcp import connect, fixture_manifest
from tests.helpers.fakes import tool

SERVERS = ("mcp-read-source", "mcp-jira-sync", "mcp-server-logs", "mcp-sqlserver")
READ, TICKET, LOGS = "source__read", "jira_read_ticket", "search_openobserve_logs"
BUDGET = 48000


def numbered(chars: int, word: str = "line") -> str:
    """At least `chars` characters of lines that `group_lines` would fold and reorder."""
    lines = [f"{word} {i} " + ("error" if i % 7 == 0 else "value") for i in range(chars // 10)]
    return "\n".join(lines)[:chars]


class EchoClient:
    """A child that answers with the text registered for the `n` argument."""

    def __init__(self) -> None:
        self.texts: dict[str, str] = {}

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        return CallToolResult(content=[TextContent(type="text", text=self.texts[arguments["n"]])])


class WholeReadTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        manifests = {sid: fixture_manifest(sid) or {} for sid in SERVERS}
        routes = tuple(ToolRoute("f", sid, name, name) for sid in SERVERS for name in manifests[sid]["tools"])
        servers = {sid: ServerConfig(sid, "python", (), root, {}, ()) for sid in SERVERS}
        self.audit = MagicMock()
        settings = Settings(policy=PolicySettings(mode="off"), results=ResultsSettings(whole_read_chars=BUDGET))
        self.runtime = HubRuntime(HubConfig(root / "hub.json", servers, routes), self.audit, settings)
        self.child = EchoClient()
        for sid in SERVERS:
            connect(self.runtime, sid, self.child, {name: tool(name, True) for name in manifests[sid]["tools"]})
        self.runtime.enable_core_condenser()

    async def call(self, name: str, text: str) -> CallToolResult:
        self.child.texts["one"] = text
        params = CallToolRequestParams(name=name, arguments={"n": "one"})
        return await self.runtime.call_tool(SimpleNamespace(request_id=7), params)

    async def batch(self, *items: tuple[str, str]) -> list[str]:
        """The text of each call of a batch of (tool, answer), without its header."""
        self.child.texts = {str(i): text for i, (_, text) in enumerate(items)}
        calls = [{"tool": name, "arguments": {"n": str(i)}} for i, (name, _) in enumerate(items)]
        params = CallToolRequestParams(name="hub__batch", arguments={"calls": calls})
        result = await self.runtime.call_tool(SimpleNamespace(request_id=7), params)
        texts = [block.text for block in result.content]
        self.assertEqual(len(texts), 2 * len(items))
        return texts[1::2]

    def full_text(self, answer: str) -> str:
        rid = answer.split('result_id="')[1].split('"')[0]
        text, offset = "", 0
        while offset is not None:
            page = self.runtime.full_results.page(rid, offset=offset, limit=50000)
            text, offset = text + page["text"], page["next_offset"]
        return text

    def test_the_manifests_name_the_code_and_ticket_reads_and_no_log_or_sql_tool(self) -> None:
        whole = {name for name in self.runtime.routes if self.runtime._is_whole_read(name)}
        self.assertEqual(whole, {
            "source__read", "source__read_symbol", "source__outline", "source__trace", "source__callers", TICKET,
        })
        self.assertFalse(self.runtime._is_whole_read("unknown"))

    async def test_a_long_code_read_is_whole_and_the_condenser_is_not_asked(self) -> None:
        self.runtime.condenser = MagicMock()
        text = numbered(BUDGET)
        result = await self.call(READ, text)
        self.assertEqual([block.text for block in result.content], [text])
        self.runtime.condenser.condense.assert_not_called()

    async def test_a_long_ticket_keeps_its_order(self) -> None:
        text = numbered(30000, "comment")
        self.assertEqual((await self.call(TICKET, text)).content[0].text, text)

    async def test_a_batch_of_code_reads_is_whole(self) -> None:
        texts = [numbered(9000 + i, f"file{i}") for i in range(5)]
        self.assertEqual(await self.batch(*[(READ, text) for text in texts]), texts)

    async def test_a_read_over_the_budget_is_cut_at_its_end(self) -> None:
        text = numbered(BUDGET * 2)
        result = await self.call(READ, text)
        answer = result.content[0].text
        kept = answer.split("\n[... ")[0]
        self.assertTrue(text.startswith(kept))
        self.assertGreater(len(kept), BUDGET - 100)
        self.assertLess(len(answer), BUDGET + 300)
        self.assertEqual(self.full_text(answer), text)
        self.assertIn(CONDENSED_META_KEY, result.meta)

    async def test_a_json_read_over_the_budget_stays_valid_json_and_uses_the_budget(self) -> None:
        code = numbered(BUDGET * 2)
        text = json.dumps({"path": "a.py", "text": code, "next_line": 9})
        answer = (await self.call(READ, text)).content[0].text
        body = json.loads(answer.split("\n\n[Condensed by batonworks:")[0])
        self.assertEqual((body["path"], body["next_line"]), ("a.py", 9))
        kept = body["text"].split("...(+")[0]
        self.assertTrue(code.startswith(kept))
        self.assertGreater(len(kept), BUDGET * 3 // 4)
        self.assertEqual(self.full_text(answer), text)

    async def test_a_batch_over_the_budget_cuts_only_the_big_reads_and_once(self) -> None:
        small, big, bigger = numbered(8000, "small"), numbered(60000, "big"), numbered(90000, "bigger")
        with patch.object(self.runtime.full_results, "put", wraps=self.runtime.full_results.put) as put:
            answers = await self.batch((READ, small), (READ, big), (TICKET, bigger))
        self.assertEqual(put.call_count, 2)
        self.assertEqual(answers[0], small)
        for answer, text in zip(answers[1:], (big, bigger), strict=True):
            self.assertEqual(answer.count("[Condensed by batonworks:"), 1)
            kept = answer.split("\n[... ")[0]
            self.assertTrue(text.startswith(kept))
            self.assertGreater(len(kept), 19900)
            self.assertEqual(self.full_text(answer), text)
        self.assertLess(sum(map(len, answers)), BUDGET + 600)

    async def test_logs_beside_a_code_read_are_packed_as_without_it(self) -> None:
        logs = numbered(8000, "log")
        code = numbered(40000)
        alone = await self.batch((LOGS, logs), (LOGS, logs + "x"))
        mixed = await self.batch((LOGS, logs), (LOGS, logs + "x"), (READ, code))
        self.assertEqual(mixed[2], code)
        for before, after in zip(alone, mixed, strict=False):
            self.assertIn("[Condensed by batonworks:", after)
            self.assertEqual(before.split("\n\n[Condensed")[0], after.split("\n\n[Condensed")[0])
        self.assertEqual((await self.batch((LOGS, logs), (READ, code)))[0], logs)  # the read does not fill packChars

    async def test_a_read_the_store_cannot_hold_is_returned_whole(self) -> None:
        self.runtime.full_results = FullResultStore(max_entries=10, ttl_seconds=60.0, max_bytes=100)
        text = numbered(BUDGET + 5000)
        self.assertEqual((await self.call(READ, text)).content[0].text, text)
        self.assertEqual(await self.batch((READ, text), (READ, "short")), [text, "short"])

    async def test_a_failed_cut_returns_the_read_whole(self) -> None:
        text = numbered(BUDGET + 5000)
        with patch("batonworks.hub.results.runtime.cut_end", side_effect=RuntimeError("boom")):
            self.assertEqual(await self.batch((READ, text), (READ, "short")), [text, "short"])
        sources = [call.kwargs["source"] for call in self.audit.write.call_args_list if call.args[0] == "tool.result.condensed"]
        self.assertEqual(sources, ["fallback"])


class CutEndTest(unittest.TestCase):
    def test_a_long_list_loses_its_last_items_only(self) -> None:
        comments = [{"id": i, "body": "error " * (i % 5)} for i in range(500)]
        cut = cut_end(json.dumps({"key": "A-1", "comments": comments}), 3000)
        body = json.loads(cut.text)
        self.assertLessEqual(len(cut.text), 3000)
        self.assertGreater(len(cut.text), 2800)
        *kept, note = body["comments"]
        self.assertEqual(kept, comments[:len(kept)])
        self.assertEqual(note, f"...(+{500 - len(kept)} items)")

    def test_json_that_fits_as_a_table_is_lossless(self) -> None:
        cut = cut_end(json.dumps([{"a_long_column": i} for i in range(100)]), 1000)
        self.assertTrue(cut.lossless)
        self.assertEqual(json.loads(cut.text)["_count"], 100)

    def test_json_with_nothing_to_cut_and_a_tiny_budget_stay_valid_json(self) -> None:
        wide = json.dumps({f"key{i}": i for i in range(1000)})
        self.assertTrue(json.loads(cut_end(wide, 500).text)["_cut"].startswith('{"key0":0,'))
        self.assertEqual(json.loads(cut_end(wide, 1).text), {})

    def test_fair_share_keeps_small_texts_whole_and_splits_the_rest(self) -> None:
        self.assertEqual(fair_share([10, 100, 100], 110), 50)
        self.assertEqual(fair_share([10, 20], 30), 30)
        self.assertEqual(fair_share([], 30), 30)


if __name__ == "__main__":
    unittest.main()
