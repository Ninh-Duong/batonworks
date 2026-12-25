from __future__ import annotations

import asyncio
import unittest
from typing import Any

from batonworks.hub.ext.bitnet.client import BitnetClient
from batonworks.hub.ext.bitnet.planner import BitnetPlanAssistant
from batonworks.core.extensions import PlanContext


class _FakeBitnetClient(BitnetClient):
    def __init__(self, reply: dict[str, Any] | None = None, should_raise: bool = False, delay: float = 0.0) -> None:
        self.reply = reply
        self.should_raise = should_raise
        self.delay = delay
        self.called = False
        self.system = ""

    async def complete_json(
        self, system: str, user: str, *, max_tokens: int = 256, timeout: float = 3.0,
    ) -> dict[str, Any] | None:
        self.called = True
        self.system = system
        if self.delay:
            await asyncio.sleep(self.delay)  # ignores `timeout`, like a request stuck past its budget
        if self.should_raise:
            raise RuntimeError("Client exploded")
        return self.reply


class BitnetPlannerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.playbooks = {
            "log-errors": "when you have a request ID",
            "jira-ticket-bug": "when you have a Jira ticket key",
        }
        self.servers = ("mcp-server-logs", "mcp-sqlserver")
        self.envs = ("dev", "stg", "prod")

    def _context(self, task: str) -> PlanContext:
        return PlanContext(
            task=task,
            playbooks=self.playbooks,
            servers=self.servers,
            envs=self.envs,
        )

    async def test_resolved_by_rules_never_calls_client(self) -> None:
        # Task specifies rcid (playbook), servers (logs, sql) and env (prod)
        task = "check rcid: 12345678-1234-1234-1234-123456789abc sql logs production hom nay"
        client = _FakeBitnetClient(reply={"env": "dev"})
        assistant = BitnetPlanAssistant(client)

        hints = await assistant.hints(self._context(task))
        self.assertFalse(client.called)
        self.assertIsNotNone(hints)
        self.assertEqual(hints.source, "rules")
        self.assertEqual(hints.env, "prod")

    async def test_model_fills_env_gives_bitnet_source(self) -> None:
        # Task only gives logs; env is missing
        task = "check logs hom nay"
        client = _FakeBitnetClient(reply={"env": "prod"})
        assistant = BitnetPlanAssistant(client)

        hints = await assistant.hints(self._context(task))
        self.assertTrue(client.called)
        self.assertIsNotNone(hints)
        self.assertEqual(hints.source, "bitnet")
        self.assertEqual(hints.env, "prod")
        self.assertIn("mcp-server-logs", hints.servers)

    async def test_model_returns_out_of_enum_env_dropped(self) -> None:
        task = "check logs hom nay"
        client = _FakeBitnetClient(reply={"env": "invalid-env"})
        assistant = BitnetPlanAssistant(client)

        hints = await assistant.hints(self._context(task))
        self.assertTrue(client.called)
        self.assertIsNotNone(hints)
        self.assertEqual(hints.source, "rules")
        self.assertIsNone(hints.env)

    async def test_model_returns_none_falls_back_to_rules(self) -> None:
        task = "check logs hom nay"
        client = _FakeBitnetClient(reply=None)
        assistant = BitnetPlanAssistant(client)

        hints = await assistant.hints(self._context(task))
        self.assertTrue(client.called)
        self.assertIsNotNone(hints)
        self.assertEqual(hints.source, "rules")
        self.assertIsNone(hints.env)

    async def test_client_raises_falls_back_to_rules(self) -> None:
        task = "check logs hom nay"
        client = _FakeBitnetClient(should_raise=True)
        assistant = BitnetPlanAssistant(client)

        hints = await assistant.hints(self._context(task))
        self.assertTrue(client.called)
        self.assertIsNotNone(hints)
        self.assertEqual(hints.source, "rules")

    async def test_slow_model_keeps_rule_hints_within_budget(self) -> None:
        task = "check logs in production hom nay"
        client = _FakeBitnetClient(reply={"playbook": "log-errors"}, delay=5)
        assistant = BitnetPlanAssistant(client, timeout=0.05)

        hints = await asyncio.wait_for(assistant.hints(self._context(task)), 1)
        self.assertTrue(client.called)
        self.assertIsNotNone(hints)
        self.assertEqual(hints.source, "rules")
        self.assertIsNone(hints.playbook)
        self.assertEqual(hints.servers, ("mcp-server-logs",))
        self.assertEqual(hints.env, "prod")

    async def test_a_window_the_model_proposes_is_ignored_and_never_asked_for(self) -> None:
        # COMMON-R09: no time window is inferred; the prompt does not even offer a window key
        task = "investigate logs"
        client = _FakeBitnetClient(reply={"window_hours": 12, "env": "dev"})
        assistant = BitnetPlanAssistant(client)

        hints = await assistant.hints(self._context(task))
        self.assertEqual(hints.env, "dev")
        self.assertFalse(hasattr(hints, "since") or hasattr(hints, "until"))
        self.assertNotIn("window", client.system)

    async def test_rule_value_not_overwritten_by_model(self) -> None:
        # Rule finds env="prod", client proposes env="dev"
        task = "check logs in production"
        client = _FakeBitnetClient(reply={"env": "dev", "playbook": "log-errors"})
        assistant = BitnetPlanAssistant(client)

        hints = await assistant.hints(self._context(task))
        self.assertTrue(client.called)
        self.assertIsNotNone(hints)
        self.assertEqual(hints.env, "prod")  # rule value preserved!
        self.assertEqual((hints.playbook, hints.source), ("log-errors", "bitnet"))  # bitnet filled the playbook it was missing

    async def test_a_playbook_found_by_the_rules_never_waits_for_the_model(self) -> None:
        client = _FakeBitnetClient(reply={"env": "dev"})
        hints = await BitnetPlanAssistant(client).hints(self._context("find the cause of rcid 0HN-123"))
        self.assertFalse(client.called)
        self.assertEqual((hints.playbook, hints.env, hints.source), ("log-errors", None, "rules"))

    async def test_completely_empty_unresolved_returns_none(self) -> None:
        task = "hello world"
        client = _FakeBitnetClient(reply=None)
        assistant = BitnetPlanAssistant(client)

        hints = await assistant.hints(self._context(task))
        self.assertIsNone(hints)

    async def test_model_fills_playbook_and_servers(self) -> None:
        task = "unclear task"
        client = _FakeBitnetClient(reply={"playbook": "log-errors", "servers": ["mcp-sqlserver"]})
        assistant = BitnetPlanAssistant(client)

        hints = await assistant.hints(self._context(task))
        self.assertIsNotNone(hints)
        self.assertEqual(hints.playbook, "log-errors")
        self.assertEqual(hints.servers, ("mcp-sqlserver",))
        self.assertEqual(hints.source, "bitnet")


if __name__ == "__main__":
    unittest.main()
