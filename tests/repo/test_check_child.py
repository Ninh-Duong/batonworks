"""The conformance checker against the template child (spec 016, P6, T060): it passes, and each broken mode fails by name."""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from unittest.mock import patch

from batonworks.core.config import HUB_ROOT
from mcp import StdioServerParameters
from mcp.types import Tool, ToolAnnotations

from scripts.check_child import Check, _local_read, check_child, main, verdict

TEMPLATE = HUB_ROOT / "templates" / "child-mcp" / "server.py"
CHECK_SECONDS = 60


def run(mode: str = "ok") -> list[Check]:
    env = {**os.environ, "TEMPLATE_CHILD_MODE": mode}
    return asyncio.run(asyncio.wait_for(check_child(StdioServerParameters(command=sys.executable, args=[str(TEMPLATE)], env=env)), CHECK_SECONDS))


def failed(checks: list[Check]) -> dict[str, str]:
    return {check.name: check.detail for check in checks if not check.ok}


class CheckChildTest(unittest.TestCase):
    def test_the_template_passes_every_check(self) -> None:
        checks = run()
        self.assertEqual(failed(checks), {})
        self.assertEqual({c.name for c in checks},
                         {"handshake", "manifest", "tools", "health", "envelope:list_items", "fetch"})
        self.assertTrue(verdict(checks))

    def test_each_broken_mode_fails_with_its_reason(self) -> None:
        expected = {"no_marker": ("handshake", "not_bcp"), "bad_manifest": ("manifest", "invalid_manifest"),
                    "bad_annotation": ("tools", "annotation_mismatch"), "bad_envelope": ("envelope:list_items", "invalid_envelope")}
        for mode, (name, reason) in expected.items():
            with self.subTest(mode=mode):
                problems = failed(run(mode))
                self.assertIn(name, problems)
                self.assertTrue(problems[name].startswith(reason), problems[name])

    def test_main_prints_one_line_per_check_and_the_verdict(self) -> None:
        with patch("builtins.print") as printed:
            code = main(["--command", f'"{sys.executable}" "{TEMPLATE}"'])
        lines = [call.args[0] for call in printed.call_args_list]
        self.assertEqual((code, lines[-1]), (0, "child_check=PASS"))
        self.assertTrue(all(line.startswith(("PASS ", "FAIL ")) for line in lines[:-1]))

    def test_only_local_reads_without_arguments_are_called(self) -> None:
        def tool(read_only: bool, remote: bool | None = None, required: tuple[str, ...] = ()) -> Tool:
            schema = {"type": "object", "required": list(required)}
            return Tool(name="t", input_schema=schema, annotations=ToolAnnotations(read_only_hint=read_only, open_world_hint=remote))

        self.assertTrue(_local_read(tool(True)))
        self.assertTrue(_local_read(tool(True, remote=False)))
        self.assertFalse(_local_read(tool(True, remote=True)), "an upstream call is never made")
        self.assertFalse(_local_read(tool(False)), "a write is never called")
        self.assertFalse(_local_read(tool(True, required=("env",))), "arguments are never invented")

    def test_an_unknown_server_id_is_a_usage_error(self) -> None:
        with patch("builtins.print") as printed:
            code = main(["no-such-child"])
        self.assertEqual(code, 2)
        self.assertIn("no-such-child", printed.call_args_list[0].args[0])


if __name__ == "__main__":
    unittest.main()
