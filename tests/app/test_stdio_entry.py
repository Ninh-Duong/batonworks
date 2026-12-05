"""The stdio entry point runs one Hub over standard input and output and always logs its start and stop (spec 011 T021)."""
from __future__ import annotations

import importlib
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from batonworks.app import stdio


def _inputs() -> SimpleNamespace:
    config = SimpleNamespace(config_path=Path("hub.json"), servers={"alpha": object(), "beta": object()})
    return SimpleNamespace(
        config=config, settings=object(), playbooks=object(), projects=object(), client_profiles=object(),
    )


class StdioEntryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.audit = MagicMock()
        self.runtime = MagicMock(public_tools=[1, 2, 3])
        self.runtime.connect = AsyncMock()
        self.server = MagicMock()
        self.server.run = AsyncMock()
        self.streams = (object(), object())

        @asynccontextmanager
        async def fake_stdio_server():
            yield self.streams

        patcher = patch.multiple(
            stdio,
            AuditLog=MagicMock(return_value=self.audit),
            load_start_inputs=MagicMock(return_value=_inputs()),
            HubRuntime=MagicMock(return_value=self.runtime),
            create_mcp_server=MagicMock(return_value=self.server),
            stdio_server=fake_stdio_server,
            tool_pins_path=MagicMock(return_value=Path("pins.json")),
            plans_snapshot_path=MagicMock(return_value=Path("plans.json")),
            repo_relative=MagicMock(return_value="config/private/hub.json"),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def events(self) -> list[str]:
        return [call.args[0] for call in self.audit.write.call_args_list]

    async def test_serve_runs_the_server_over_the_stdio_streams(self) -> None:
        await stdio.serve()
        self.server.run.assert_awaited_once_with(*self.streams, self.server.create_initialization_options.return_value)
        self.runtime.connect.assert_awaited_once()
        self.runtime.enable_core_condenser.assert_called_once_with()
        self.assertEqual(self.events(), ["hub.started", "hub.stopped"])
        started = self.audit.write.call_args_list[0].kwargs
        self.assertEqual((started["servers"], started["tool_count"]), (["alpha", "beta"], 3))
        self.audit.close.assert_called_once_with()

    async def test_serve_logs_the_stop_and_closes_the_audit_log_when_the_server_fails(self) -> None:
        self.server.run.side_effect = RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            await stdio.serve()
        self.assertEqual(self.events(), ["hub.started", "hub.stopped"])
        self.audit.close.assert_called_once_with()

    async def test_serve_closes_the_audit_log_when_the_inputs_are_bad(self) -> None:
        stdio.load_start_inputs.side_effect = ValueError("bad config")
        with self.assertRaises(ValueError):
            await stdio.serve()
        self.assertEqual(self.events(), [])
        self.audit.close.assert_called_once_with()


class StdioMainTest(unittest.TestCase):
    def test_main_runs_serve_once(self) -> None:
        with patch.object(stdio, "serve", new=MagicMock(return_value="coroutine")), \
                patch.object(stdio.asyncio, "run") as run:
            stdio.main()
        run.assert_called_once_with("coroutine")

    def test_python_dash_m_uses_the_same_entry_point(self) -> None:
        self.assertIs(importlib.import_module("batonworks.__main__").main, stdio.main)


if __name__ == "__main__":
    unittest.main()
