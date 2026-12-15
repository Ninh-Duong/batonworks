from __future__ import annotations

import asyncio
import json
import random
import re
import threading
import time
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from mcp.types import CallToolRequestParams, CallToolResult, TextContent, Tool

from tests.helpers.bcp import connect
from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.hub.results.full_results import FullResultStore
from batonworks.hub.server import FULL_RESULT_TOOL, HubRuntime
from batonworks.core.settings import PolicySettings, Settings


class FullResultsTest(unittest.TestCase):
    def test_put_and_page_round_trip_with_pagination(self) -> None:
        store = FullResultStore(max_entries=10, ttl_seconds=60.0)
        text = "abcdefghij" * 10  # 100 chars
        rid = store.put(text)
        self.assertTrue(rid.startswith("r-"))

        # First page
        page1 = store.page(rid, offset=0, limit=40)
        self.assertIsNotNone(page1)
        self.assertEqual(page1["offset"], 0)
        self.assertEqual(page1["limit"], 40)
        self.assertEqual(page1["total_chars"], 100)
        self.assertEqual(page1["text"], text[:40])
        self.assertEqual(page1["next_offset"], 40)

        # Second page
        page2 = store.page(rid, offset=40, limit=40)
        self.assertIsNotNone(page2)
        self.assertEqual(page2["text"], text[40:80])
        self.assertEqual(page2["next_offset"], 80)

        # Third (final) page
        page3 = store.page(rid, offset=80, limit=40)
        self.assertIsNotNone(page3)
        self.assertEqual(page3["text"], text[80:100])
        self.assertIsNone(page3["next_offset"])

        # Out-of-bounds offset
        page4 = store.page(rid, offset=200, limit=40)
        self.assertIsNotNone(page4)
        self.assertEqual(page4["text"], "")
        self.assertIsNone(page4["next_offset"])

    def test_lru_eviction_when_max_entries_exceeded(self) -> None:
        store = FullResultStore(max_entries=2, ttl_seconds=60.0)
        r1 = store.put("result 1")
        r2 = store.put("result 2")

        # Access r1 to make it most recently used
        self.assertIsNotNone(store.page(r1))

        # Add r3, which should evict r2 (least recently used)
        r3 = store.put("result 3")
        self.assertIsNotNone(store.page(r1))
        self.assertIsNone(store.page(r2))
        self.assertIsNotNone(store.page(r3))

    def test_ttl_expiry_with_simulated_clock(self) -> None:
        current_time = 100.0

        def clock() -> float:
            return current_time

        store = FullResultStore(max_entries=5, ttl_seconds=10.0, clock=clock)
        rid = store.put("result content")
        self.assertIsNotNone(store.page(rid))

        # Advance clock past TTL
        current_time = 111.0
        self.assertIsNone(store.page(rid))

    def test_a_store_with_no_room_keeps_nothing_and_does_not_raise(self) -> None:
        store = FullResultStore(max_entries=0, ttl_seconds=60.0)  # B13: used to raise StopIteration
        self.assertIsNone(store.put("anything"))

    def test_unknown_result_id_returns_none(self) -> None:
        store = FullResultStore(max_entries=5, ttl_seconds=60.0)
        self.assertIsNone(store.page("r-nonexistent"))

    def test_search_json_records_and_fields_projection(self) -> None:
        store = FullResultStore(max_entries=5, ttl_seconds=60.0)
        payload = '{"rows":[{"Id":1,"TenantId":967,"Extra":"aaa"},{"Id":2,"TenantId":976,"Extra":"bbb"}]}'
        rid = store.put(payload)

        found = store.search(rid, contains="976", fields=["Id", "TenantId"])
        self.assertIsNotNone(found)
        self.assertIn('"rows_matched": "1/2"'.replace(": ", ":"), found["text"])
        self.assertIn('"TenantId":976', found["text"])
        self.assertNotIn("Extra", found["text"])

        with self.assertRaises(ValueError):
            store.search(rid, regex="[unclosed")

    def test_search_plain_text_lines_and_single_line_snippets(self) -> None:
        store = FullResultStore(max_entries=5, ttl_seconds=60.0)
        rid_lines = store.put("ok 1\nFAIL needle here\nok 3")
        res = store.search(rid_lines, regex=r"needle\s+here")
        self.assertIn("L2: FAIL needle here", res["text"])

        rid_blob = store.put(("a" * 300) + "Target976Token" + ("b" * 300))
        res_blob = store.search(rid_blob, contains="976token")
        self.assertIn("Target976Token", res_blob["text"])


_ALPHABET = ("a", "é", "漢", "\U0001f600")  # 1, 2, 3 and 4 UTF-8 bytes


def _random_text(rng: random.Random, length: int) -> str:
    return "".join(rng.choice(_ALPHABET) for _ in range(length))


def _live_bytes(store: FullResultStore, sizes: dict[str, int]) -> tuple[int, int]:
    """Total bytes and count of the stored entries that are still retrievable."""
    live = [size for rid, size in sizes.items() if store.page(rid) is not None]
    return sum(live), len(live)


class FullResultByteCapTest(unittest.TestCase):
    def test_oldest_entries_are_evicted_to_fit_max_bytes(self) -> None:
        store = FullResultStore(max_entries=10, ttl_seconds=60.0, max_bytes=10)
        first = store.put("aaaa")
        second = store.put("bbbb")
        third = store.put("cccc")
        self.assertIsNone(store.page(first))
        self.assertIsNotNone(store.page(second))
        self.assertIsNotNone(store.page(third))

    def test_byte_count_is_utf8_bytes_not_characters(self) -> None:
        store = FullResultStore(max_entries=10, ttl_seconds=60.0, max_bytes=10)
        self.assertIsNone(store.put("é" * 6))  # 6 characters, 12 bytes
        self.assertIsInstance(store.put("é" * 5), str)  # 5 characters, 10 bytes: fits exactly

    def test_oversized_entry_returns_none_and_evicts_nothing(self) -> None:
        store = FullResultStore(max_entries=10, ttl_seconds=60.0, max_bytes=10)
        kept = store.put("abcde")
        self.assertIsInstance(kept, str)
        self.assertIsNone(store.put("x" * 11))
        page = store.page(kept)
        self.assertIsNotNone(page)
        self.assertEqual(page["text"], "abcde")

    def test_total_bytes_never_exceed_max_bytes_under_random_sizes(self) -> None:
        rng = random.Random(20261115)
        max_bytes = 4096
        store = FullResultStore(max_entries=1000, ttl_seconds=60.0, max_bytes=max_bytes)
        sizes: dict[str, int] = {}
        for _ in range(300):
            text = _random_text(rng, rng.randint(0, 2000))
            rid = store.put(text)
            if rid is None:
                continue
            sizes[rid] = len(text.encode("utf-8"))
            self.assertIsNotNone(store.page(rid))
            total, _ = _live_bytes(store, sizes)
            self.assertLessEqual(total, max_bytes)
        total, count = _live_bytes(store, sizes)
        self.assertGreater(count, 0)
        self.assertLess(count, len(sizes))  # the cap forced some evictions


class _EchoClient:
    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        return CallToolResult(content=[TextContent(type="text", text="ok")])


class FullResultPlanRuleTest(unittest.IsolatedAsyncioTestCase):
    """B7: a direct `hub__get_full_result` follows the plan rule `hub__batch` already applies."""

    mode = "enforce"

    async def asyncSetUp(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        servers = {"logs-child": ServerConfig("logs-child", "python", (), root, {}, ())}
        routes = (ToolRoute("logs", "logs-child", "query", "logs__query"),)
        self.audit = MagicMock()
        settings = Settings(policy=PolicySettings(mode=self.mode, confirm_playbook="off"))
        self.runtime = HubRuntime(HubConfig(root / "hub.json", servers, routes), self.audit, settings)
        connect(self.runtime, "logs-child", _EchoClient(), {
            "query": Tool(name="query", input_schema={"type": "object"}, annotations={"readOnlyHint": True}),
        })
        self.runtime.full_results = FullResultStore(max_entries=10, ttl_seconds=60.0)
        self.rid = self.runtime.full_results.put("alpha beta") or ""

    async def call(self, name: str, arguments: dict) -> CallToolResult:
        params = CallToolRequestParams(name=name, arguments=arguments)
        return await self.runtime.call_tool(SimpleNamespace(request_id=1), params)

    async def plan_id(self) -> str:
        result = await self.call("hub__plan", {"task": "t", "servers": ["logs-child"], "steps": ["logs__query"]})
        return re.search(r'hub_plan_id="([^"]+)"', result.content[0].text)[1]

    def events(self, name: str) -> list[dict]:
        return [c.kwargs for c in self.audit.write.call_args_list if c.args[0] == name]

    async def test_a_call_without_a_plan_is_refused_and_audited(self) -> None:
        result = await self.call(FULL_RESULT_TOOL, {"result_id": self.rid})
        self.assertTrue(result.is_error)
        self.assertTrue(result.content[0].text.startswith("Policy:"))
        self.assertEqual(self.events("tool.call.denied")[-1]["reason"], "policy:no_plan")

    async def test_a_call_with_an_unknown_plan_is_refused(self) -> None:
        result = await self.call(FULL_RESULT_TOOL, {"result_id": self.rid, "hub_plan_id": "plan-nope"})
        self.assertTrue(result.is_error)
        self.assertEqual(self.events("tool.call.denied")[-1]["reason"], "policy:unknown_plan")

    async def test_a_call_with_a_plan_returns_the_page(self) -> None:
        result = await self.call(FULL_RESULT_TOOL, {"result_id": self.rid, "hub_plan_id": await self.plan_id()})
        self.assertFalse(result.is_error, result.content)
        self.assertIn("alpha", result.content[0].text)

    async def test_an_identical_repeat_in_the_plan_is_refused_like_in_a_batch(self) -> None:
        arguments = {"result_id": self.rid, "hub_plan_id": await self.plan_id()}
        await self.call(FULL_RESULT_TOOL, arguments)
        again = await self.call(FULL_RESULT_TOOL, arguments)
        self.assertTrue(again.is_error)
        self.assertEqual(self.events("tool.call.denied")[-1]["reason"], "policy:repeat")

    async def test_off_mode_needs_no_plan(self) -> None:
        self.runtime.settings = Settings(policy=PolicySettings(mode="off"))
        result = await self.call(FULL_RESULT_TOOL, {"result_id": self.rid})
        self.assertFalse(result.is_error, result.content)

    async def test_the_tool_schema_accepts_the_plan_id(self) -> None:
        listed = await self.runtime.list_tools(SimpleNamespace(request_id=1, session=None), None)
        schema = next(tool for tool in listed.tools if tool.name == FULL_RESULT_TOOL).input_schema
        self.assertIn("hub_plan_id", schema["properties"])

    async def test_failures_are_audited_as_failed(self) -> None:
        plan_id = await self.plan_id()
        self.audit.reset_mock()
        unknown = await self.call(FULL_RESULT_TOOL, {"result_id": "r-gone", "hub_plan_id": plan_id})
        bad = await self.call(FULL_RESULT_TOOL, {"result_id": self.rid, "regex": "[", "hub_plan_id": plan_id})
        self.assertTrue(unknown.is_error and bad.is_error)
        self.assertEqual(len(self.events("tool.call.failed")), 2)
        self.assertEqual(self.events("tool.call.succeeded"), [])


class FullResultLoopTest(unittest.IsolatedAsyncioTestCase):
    """P1: a client regex over a large stored result must not stall the Hub's event loop."""

    async def asyncSetUp(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        settings = Settings(policy=PolicySettings(mode="off"))
        self.runtime = HubRuntime(HubConfig(root / "hub.json", {}, ()), MagicMock(), settings)
        self.runtime.full_results = FullResultStore(max_entries=10, ttl_seconds=60.0)

    async def call(self, name: str, arguments: dict) -> CallToolResult:
        params = CallToolRequestParams(name=name, arguments=arguments)
        return await self.runtime.call_tool(SimpleNamespace(request_id=1), params)

    async def test_the_loop_stays_responsive_while_a_slow_regex_runs(self) -> None:
        # IsolatedAsyncioTestCase runs the loop in debug mode, which reads source lines (a file read, so a GIL hand-off to the
        # regex thread for a whole search) for every callback it schedules: that measures debug mode, not the Hub, whose loop runs
        # without it. The check is also relative to the run time, so a faster or slower machine cannot change its meaning.
        asyncio.get_running_loop().set_debug(False)
        text = chr(10).join("a" * 100 + "b" for _ in range(40))  # about 3 s of polynomial backtracking, line by line
        rid = self.runtime.full_results.put(text)
        worst = 0.0

        async def heartbeat() -> None:
            nonlocal worst
            last = time.monotonic()
            for _ in range(12):
                await asyncio.sleep(0.05)
                now = time.monotonic()
                worst = max(worst, now - last - 0.05)
                last = now

        beat = asyncio.create_task(heartbeat())
        await asyncio.sleep(0.01)  # the heartbeat has taken its first timestamp
        started = time.monotonic()
        slow = asyncio.create_task(self.call(FULL_RESULT_TOOL, {"result_id": rid, "regex": "a*a*a*c"}))
        await asyncio.gather(slow, beat)
        elapsed = time.monotonic() - started
        # Run on the loop, one tick would wait for the whole search; on a thread it loses about one line of it (1/40).
        self.assertLess(worst, elapsed / 4)
        self.assertFalse(slow.result().is_error)
        self.assertFalse((await self.call("hub__status", {})).is_error)

    async def test_a_regex_over_the_length_bound_is_refused(self) -> None:
        rid = self.runtime.full_results.put("alpha")
        limit = Settings().results.full_result_max_regex_chars
        self.assertEqual(limit, 256)
        ok = await self.call(FULL_RESULT_TOOL, {"result_id": rid, "regex": "a" * limit})
        self.assertFalse(ok.is_error)
        refused = await self.call(FULL_RESULT_TOOL, {"result_id": rid, "regex": "a" * (limit + 1)})
        self.assertTrue(refused.is_error)
        self.assertIn(str(limit), refused.content[0].text)

    async def test_a_nested_quantifier_regex_is_refused_audited_and_fast(self) -> None:
        rid = self.runtime.full_results.put("a" * 26 + "b")
        started = time.monotonic()
        refused = await self.call(FULL_RESULT_TOOL, {"result_id": rid, "regex": "(a+)+$"})
        self.assertLess(time.monotonic() - started, 0.5)  # the same pattern took 4.7 s on a worker thread
        self.assertTrue(refused.is_error)
        self.assertIn("nested", refused.content[0].text)
        failed = [c for c in self.runtime.audit.write.call_args_list if c.args[0] == "tool.call.failed"]
        self.assertEqual(len(failed), 1)

    def test_the_line_cap_is_a_setting(self) -> None:
        from batonworks.core.settings import parse_settings

        self.assertEqual(Settings().results.full_result_max_regex_line_chars, 1024)
        parsed = parse_settings({"results": {"fullResultMaxRegexLineChars": 80}})
        self.assertEqual(parsed.results.full_result_max_regex_line_chars, 80)

    def test_the_regex_bound_is_a_setting(self) -> None:
        from batonworks.core.settings import parse_settings

        self.assertEqual(parse_settings({"results": {"fullResultMaxRegexChars": 40}}).results.full_result_max_regex_chars, 40)


class RegexGuardTest(unittest.TestCase):
    """P1 follow-up: a pattern with nested quantifiers is refused, and one line is matched only up to a cap."""

    def store(self, text: str) -> tuple[FullResultStore, str]:
        store = FullResultStore(max_entries=5, ttl_seconds=60.0)
        return store, store.put(text) or ""

    def test_nested_quantifiers_are_refused_before_any_match_runs(self) -> None:
        store, rid = self.store("a" * 26 + "b")
        for pattern in ("(a+)+$", "(a*)*", "(.*)+x", "((a)+)*", "(a{1,5})+", r"(?:\w+\s?)+$", "(x(a+)y)+"):
            with self.subTest(pattern=pattern):
                started = time.monotonic()
                with self.assertRaises(ValueError) as caught:
                    store.search(rid, regex=pattern)
                self.assertIn("nested", str(caught.exception))
                self.assertLess(time.monotonic() - started, 0.5)

    def test_ordinary_patterns_are_still_accepted(self) -> None:
        store, rid = self.store("id=12.34.56 ERROR boom\nok")
        for pattern in (r"(\d+\.){2}", "(ERROR|WARN)+", "[(a+)+]", r"\(a+\)+", r"(\d+){2}", r"id=\d+", r"(?i)error\s+b.*m"):
            with self.subTest(pattern=pattern):
                store.search(rid, regex=pattern)

    def test_one_long_backtracking_line_is_matched_on_its_first_chars_only(self) -> None:
        store, rid = self.store("a" * 300_000 + "b\nneedle")
        started = time.monotonic()
        found = store.search(rid, regex="a*a*a*c", regex_line_chars=60)
        self.assertLess(time.monotonic() - started, 2.0)  # uncapped: hours
        self.assertIn("1 line", found["text"])
        self.assertIn("60", found["text"])

    def test_the_cap_does_not_hide_a_match_in_the_first_chars(self) -> None:
        store, rid = self.store("needle " + "x" * 5000 + "\nshort")
        found = store.search(rid, regex="needle", regex_line_chars=100)
        self.assertIn("L1: needle", found["text"])

    def test_json_rows_are_capped_and_the_cut_is_reported(self) -> None:
        rows = [{"Id": 1, "Note": "a" * 5000 + "tail"}, {"Id": 2, "Note": "short tail"}]
        store, rid = self.store(json.dumps(rows))
        found = store.search(rid, regex="tail", regex_line_chars=100)
        body = json.loads(found["text"])
        self.assertEqual(body["matches"], 1)  # row 1 matched on its first 100 chars: "tail" is past them
        self.assertEqual(body["regex_cut"], 1)

    def test_a_single_long_blob_is_searched_window_by_window(self) -> None:
        store, rid = self.store("x" * 20_000 + "Needle" + "x" * 20_000)
        found = store.search(rid, regex="needle", regex_line_chars=500)
        self.assertIn("Needle", found["text"])
        self.assertNotIn("[0 matches]", found["text"])


class FullResultThreadSafetyTest(unittest.TestCase):
    def test_puts_and_reads_from_several_threads_keep_the_byte_count_exact(self) -> None:
        store = FullResultStore(max_entries=5, ttl_seconds=60.0, max_bytes=200)
        errors: list[BaseException] = []

        def work() -> None:
            try:
                for index in range(300):
                    rid = store.put("x" * (index % 40 + 1))
                    if rid is not None:
                        store.page(rid)
            except BaseException as exc:  # noqa: BLE001 - the test reports whatever a thread raised
                errors.append(exc)

        threads = [threading.Thread(target=work) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(store._total_bytes, sum(entry[2] for entry in store._entries.values()))


if __name__ == "__main__":
    unittest.main()
