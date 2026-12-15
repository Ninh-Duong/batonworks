"""The knowledge base tools kb__search and kb__read (spec 011 T049, contracts/tools-and-api.md)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from mcp.types import CallToolRequestParams, CallToolResult, Tool

from tests.helpers.bcp import connect
from batonworks.core.config import HubConfig, ServerConfig, ToolRoute
from batonworks.core.settings import KbSettings, PolicySettings, Settings
from batonworks.hub.kb import READ_TOOL, SEARCH_TOOL, KnowledgeBase
from batonworks.hub.server import HubRuntime


HEADING = "B" + chr(0xE1) + "o c" + chr(0xE1) + "o l" + chr(0x1ED7) + "i"  # a Vietnamese heading, built without typing it


def payload(result: CallToolResult) -> dict:
    return json.loads(result.content[0].text)


class KbFixture(unittest.IsolatedAsyncioTestCase):
    def make_kb(self, settings: KbSettings | None = None) -> KnowledgeBase:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.write("standards/ticket-analysis.md", f"language: request\n## Summary\n## {HEADING}\n## Risks\n")
        self.write("standards/coding.md", "Keep functions short.\nNo secrets in code.\n")
        self.write("decisions/0001-names.md", "We chose batonworks as the name.\n")
        self.write("private/alpha/notes.md", "The alpha project uses a stored procedure for orders.\n")
        self.write("standards/notes.txt", "stored procedure in a text file\n")  # not Markdown
        return KnowledgeBase(self.root, settings or KbSettings())

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class SearchTest(KbFixture):
    async def test_search_folds_case_and_diacritics_and_returns_path_line_text(self) -> None:
        kb = self.make_kb()
        result = payload(await kb.call(SEARCH_TOOL, {"query": "bao CAO loi"}))
        self.assertEqual(result["matches"], [{"path": "standards/ticket-analysis.md", "line": 3, "text": f"## {HEADING}"}])
        self.assertFalse(result["truncated"])

    async def test_the_area_filter_limits_the_search_to_one_folder(self) -> None:
        kb = self.make_kb()
        everywhere = payload(await kb.call(SEARCH_TOOL, {"query": "name"}))
        only_standards = payload(await kb.call(SEARCH_TOOL, {"query": "name", "area": "standards"}))
        self.assertEqual([m["path"] for m in everywhere["matches"]], ["decisions/0001-names.md"])
        self.assertEqual(only_standards["matches"], [])
        private = payload(await kb.call(SEARCH_TOOL, {"query": "stored procedure", "area": "private"}))
        self.assertEqual([m["path"] for m in private["matches"]], ["private/alpha/notes.md"])

    async def test_only_markdown_files_are_searched(self) -> None:
        kb = self.make_kb()
        paths = [m["path"] for m in payload(await kb.call(SEARCH_TOOL, {"query": "stored procedure"}))["matches"]]
        self.assertEqual(paths, ["private/alpha/notes.md"])  # standards/notes.txt is skipped

    async def test_the_limit_caps_the_matches_and_sets_truncated(self) -> None:
        kb = self.make_kb()
        self.write("standards/many.md", "\n".join(f"item {n} of the list" for n in range(30)))
        result = payload(await kb.call(SEARCH_TOOL, {"query": "item", "limit": 3}))
        self.assertEqual(len(result["matches"]), 3)
        self.assertTrue(result["truncated"])
        exact = payload(await kb.call(SEARCH_TOOL, {"query": "item", "limit": 20}))
        self.assertEqual(len(exact["matches"]), 20)
        self.assertTrue(exact["truncated"])

    async def test_the_default_limit_comes_from_the_settings(self) -> None:
        kb = self.make_kb(KbSettings(search_limit=2))
        self.write("standards/many.md", "\n".join(f"item {n}" for n in range(10)))
        self.assertEqual(len(payload(await kb.call(SEARCH_TOOL, {"query": "item"}))["matches"]), 2)

    async def test_a_matching_line_is_cut_to_300_characters(self) -> None:
        kb = self.make_kb()
        self.write("standards/long.md", "needle " + "x" * 1000)
        match = payload(await kb.call(SEARCH_TOOL, {"query": "needle"}))["matches"][0]
        self.assertEqual(len(match["text"]), 300)

    async def test_a_file_over_the_size_bound_is_skipped(self) -> None:
        kb = self.make_kb(KbSettings(max_file_bytes=40))
        self.write("standards/big.md", "needle " + "x" * 100)
        self.assertEqual(payload(await kb.call(SEARCH_TOOL, {"query": "needle"}))["matches"], [])
        self.assertEqual(payload(await kb.call(READ_TOOL, {"path": "standards/big.md"}))["lines"][0][:6], "needle")  # still readable

    async def test_a_folder_link_that_leaves_kb_is_neither_searched_nor_read(self) -> None:
        kb = self.make_kb()
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / "secret.md").write_text("needle in another folder", encoding="utf-8")
        link = self.root / "standards" / "linked"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:  # no symlink right on this account: a Windows junction needs none
            made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True, check=False)
            if made.returncode != 0:
                self.skipTest("this account can create neither a symbolic link nor a junction")
        # A folder link is removed with rmdir on Windows (junction or symbolic link) and with unlink on POSIX; never follow it.
        self.addCleanup(lambda: (os.rmdir if os.name == "nt" else os.unlink)(link) if link.is_dir() else None)
        self.assertEqual(payload(await kb.call(SEARCH_TOOL, {"query": "needle"}))["matches"], [])
        refused = await kb.call(READ_TOOL, {"path": "standards/linked/secret.md"})
        self.assertEqual((refused.is_error, payload(refused)["error_type"]), (True, "invalid_path"))

    async def test_bad_arguments_are_tool_errors(self) -> None:
        kb = self.make_kb()
        for arguments in ({"query": "a"}, {"query": "x" * 201}, {"query": "ok", "limit": 0}, {"query": "ok", "limit": 21},
                          {"query": "ok", "area": "other"}, {}, {"query": 5}):
            with self.subTest(arguments=arguments):
                result = await kb.call(SEARCH_TOOL, arguments)
                self.assertTrue(result.is_error)
                self.assertEqual(payload(result)["error_type"], "invalid_arguments")

    async def test_search_and_read_run_on_a_worker_thread(self) -> None:
        kb = self.make_kb()
        seen: list[int] = []
        original = kb._search

        def spy(*args, **kwargs):
            seen.append(threading.get_ident())
            return original(*args, **kwargs)

        kb._search = spy  # type: ignore[method-assign]
        await kb.call(SEARCH_TOOL, {"query": "stored"})
        self.assertNotEqual(seen, [threading.get_ident()])
        self.assertEqual(len(seen), 1)


class ReadTest(KbFixture):
    async def test_read_returns_the_lines_of_one_file(self) -> None:
        kb = self.make_kb()
        result = payload(await kb.call(READ_TOOL, {"path": "standards/coding.md"}))
        self.assertEqual(result, {"path": "standards/coding.md", "offset": 1,
                                  "lines": ["Keep functions short.", "No secrets in code."], "next_offset": None})

    async def test_read_pages_with_offset_and_limit(self) -> None:
        kb = self.make_kb()
        self.write("standards/long.md", "\n".join(f"line {n}" for n in range(1, 11)))
        first = payload(await kb.call(READ_TOOL, {"path": "standards/long.md", "limit": 4}))
        self.assertEqual((first["lines"], first["next_offset"]), (["line 1", "line 2", "line 3", "line 4"], 5))
        second = payload(await kb.call(READ_TOOL, {"path": "standards/long.md", "offset": 5, "limit": 4}))
        self.assertEqual((second["lines"][0], second["next_offset"]), ("line 5", 9))
        last = payload(await kb.call(READ_TOOL, {"path": "standards/long.md", "offset": 9, "limit": 4}))
        self.assertEqual((last["lines"], last["next_offset"]), (["line 9", "line 10"], None))
        beyond = payload(await kb.call(READ_TOOL, {"path": "standards/long.md", "offset": 50}))
        self.assertEqual((beyond["lines"], beyond["next_offset"]), ([], None))

    async def test_the_default_page_size_comes_from_the_settings(self) -> None:
        kb = self.make_kb(KbSettings(read_lines=3))
        self.write("standards/long.md", "\n".join(f"line {n}" for n in range(1, 11)))
        self.assertEqual(len(payload(await kb.call(READ_TOOL, {"path": "standards/long.md"}))["lines"]), 3)

    async def test_a_very_long_line_is_cut(self) -> None:
        kb = self.make_kb()
        self.write("standards/wide.md", "y" * 5000)
        self.assertEqual(len(payload(await kb.call(READ_TOOL, {"path": "standards/wide.md"}))["lines"][0]), 2000)

    async def test_paths_outside_kb_and_non_markdown_files_are_refused(self) -> None:
        kb = self.make_kb()
        outside = self.root.parent / "outside.md"
        outside.write_text("outside\n", encoding="utf-8")
        self.addCleanup(outside.unlink)
        for path in ("../outside.md", "standards/../../outside.md", str(outside), "/etc/passwd", "standards\\..\\..\\outside.md",
                     "standards/notes.txt", "standards", "", "standards/coding.md\x00.txt"):
            with self.subTest(path=path):
                result = await kb.call(READ_TOOL, {"path": path})
                self.assertTrue(result.is_error)
                self.assertEqual(payload(result)["error_type"], "invalid_path")

    async def test_a_missing_file_is_a_not_found_error(self) -> None:
        kb = self.make_kb()
        result = await kb.call(READ_TOOL, {"path": "standards/missing.md"})
        self.assertEqual((result.is_error, payload(result)["error_type"]), (True, "not_found"))

    async def test_bad_page_arguments_are_tool_errors(self) -> None:
        kb = self.make_kb()
        for arguments in ({"path": "standards/coding.md", "offset": 0}, {"path": "standards/coding.md", "limit": 0},
                          {"path": "standards/coding.md", "limit": 401}, {"path": 5}, {}):
            with self.subTest(arguments=arguments):
                self.assertEqual(payload(await kb.call(READ_TOOL, arguments))["error_type"], "invalid_arguments")


class _EchoClient:
    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        raise AssertionError("a kb call must never reach a child")


class KbThroughTheHubTest(KbFixture):
    """The tools are Hub tools: listed with the plan id, allowed in every plan, refused without one, and audited."""

    async def asyncSetUp(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        servers = {"logs-child": ServerConfig("logs-child", "python", (), root, {}, ())}
        routes = (ToolRoute("logs", "logs-child", "query", "logs__query"),)
        self.audit = MagicMock()
        settings = Settings(policy=PolicySettings(mode="enforce", confirm_playbook="off"))
        self.make_kb()  # writes the fixture files under self.root
        self.runtime = HubRuntime(HubConfig(root / "hub.json", servers, routes), self.audit, settings, kb_root=self.root)
        connect(self.runtime, "logs-child", _EchoClient(), {
            "query": Tool(name="query", input_schema={"type": "object"}, annotations={"readOnlyHint": True}),
        })

    async def call(self, name: str, arguments: dict) -> CallToolResult:
        return await self.runtime.call_tool(SimpleNamespace(request_id=1), CallToolRequestParams(name=name, arguments=arguments))

    async def plan_id(self) -> str:
        result = await self.call("hub__plan", {"task": "t", "servers": ["logs-child"], "steps": ["logs__query"]})
        return re.search(r'hub_plan_id="([^"]+)"', result.content[0].text)[1]

    def events(self, name: str) -> list[dict]:
        return [c.kwargs for c in self.audit.write.call_args_list if c.args[0] == name]

    async def test_both_tools_are_listed_read_only_with_the_plan_id(self) -> None:
        listed = await self.runtime.list_tools(SimpleNamespace(request_id=1, session=None), None)
        tools = {tool.name: tool for tool in listed.tools}
        for name in (SEARCH_TOOL, READ_TOOL):
            self.assertTrue(tools[name].annotations.read_only_hint)
            self.assertIn("hub_plan_id", tools[name].input_schema["properties"])
            self.assertNotIn("hub_plan_id", tools[name].input_schema.get("required", []))

    async def test_a_call_without_a_plan_is_refused(self) -> None:
        result = await self.call(SEARCH_TOOL, {"query": "name"})
        self.assertTrue(result.is_error)
        self.assertTrue(result.content[0].text.startswith("Policy:"))
        self.assertEqual(self.events("tool.call.denied")[-1]["reason"], "policy:no_plan")

    async def test_a_plan_that_names_no_kb_server_still_allows_the_tools(self) -> None:
        plan_id = await self.plan_id()
        found = await self.call(SEARCH_TOOL, {"query": "name", "hub_plan_id": plan_id})
        self.assertFalse(found.is_error, found.content)
        self.assertEqual(payload(found)["matches"][0]["path"], "decisions/0001-names.md")
        page = await self.call(READ_TOOL, {"path": "standards/coding.md", "hub_plan_id": plan_id})
        self.assertFalse(page.is_error, page.content)

    async def test_a_tool_error_is_audited_as_failed_and_a_success_as_succeeded(self) -> None:
        plan_id = await self.plan_id()
        await self.call(SEARCH_TOOL, {"query": "name", "hub_plan_id": plan_id})
        await self.call(READ_TOOL, {"path": "../x.md", "hub_plan_id": plan_id})
        tools = {name: [e["tool"] for e in self.events(name) if e["tool"] != "hub__plan"]  # hub__plan audits too
                 for name in ("tool.call.succeeded", "tool.call.failed")}
        self.assertEqual(tools, {"tool.call.succeeded": [SEARCH_TOOL], "tool.call.failed": [READ_TOOL]})

    async def test_an_identical_repeat_in_the_plan_is_refused_like_for_any_tool(self) -> None:
        arguments = {"query": "name", "hub_plan_id": await self.plan_id()}
        await self.call(SEARCH_TOOL, arguments)
        again = await self.call(SEARCH_TOOL, arguments)
        self.assertEqual(self.events("tool.call.denied")[-1]["reason"], "policy:repeat")
        self.assertTrue(again.is_error)

    async def test_off_mode_needs_no_plan(self) -> None:
        self.runtime.settings = Settings(policy=PolicySettings(mode="off"))
        self.assertFalse((await self.call(SEARCH_TOOL, {"query": "name"})).is_error)


if __name__ == "__main__":
    unittest.main()
