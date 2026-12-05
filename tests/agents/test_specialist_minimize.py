"""P6: a specialist's tool result is cut before it is redacted, and minimized off the event loop."""
from __future__ import annotations

import json
import threading
import unittest
from unittest.mock import AsyncMock, MagicMock

from mcp.types import CallToolResult, TextContent, Tool

from batonworks.agents.specialists import SpecialistExecutor, minimize_model_content
from batonworks.hub.results.shape import SUMMARY_REDACTION_MARGIN

LIMIT = 500


class MinimizeTest(unittest.TestCase):
    def test_the_redactor_never_sees_more_than_the_limit_plus_its_margin(self) -> None:
        seen: list[int] = []

        def redactor(text: str) -> str:
            seen.append(len(text))
            return text

        out = minimize_model_content("line of log text " * 100_000, limit=LIMIT, redactor=redactor)
        self.assertEqual(len(out), LIMIT)
        self.assertLessEqual(max(seen), LIMIT + SUMMARY_REDACTION_MARGIN)

    def test_a_secret_cut_by_the_limit_is_still_redacted(self) -> None:
        secret = "sk-" + "a" * 40
        text = "x " * ((LIMIT - 10) // 2) + secret + " tail" * 2000
        out = minimize_model_content(text, limit=LIMIT)
        self.assertNotIn("sk-aaaa", out)

    def test_sensitive_fields_and_emails_are_still_removed_from_a_large_json_result(self) -> None:
        rows = [{"id": i, "password": "p4ss", "note": f"mail user{i}@corp.test now"} for i in range(5000)]
        out = minimize_model_content(json.dumps({"rows": rows}), limit=2000)
        self.assertNotIn("p4ss", out)
        self.assertNotIn("@corp.test", out)
        self.assertIn("[REDACTED_EMAIL]", out)

    def test_small_text_is_unchanged_apart_from_redaction(self) -> None:
        self.assertEqual(minimize_model_content("plain text", limit=LIMIT), "plain text")


class ToolExchangeThreadTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_result_is_minimized_on_a_worker_thread(self) -> None:
        threads: list[threading.Thread] = []

        def redact_content(text: str, *, limit: int) -> str:
            threads.append(threading.current_thread())
            return text[:limit]

        result = CallToolResult(content=[TextContent(type="text", text="data " * 1000)])
        executor = SpecialistExecutor(
            runtime=MagicMock(audit=MagicMock(redact_content=redact_content)), provider=object(),
            save_result=MagicMock(), call_tool=AsyncMock(return_value=result), tool_result_chars=LIMIT,
        )
        call = MagicMock(call_id="c1", arguments={}, **{"name": "logs__query"})
        exchange, _ = await executor._run_tool_call("job-1", "logs", call, Tool(name="logs__query", input_schema={"type": "object"}))
        self.assertEqual(len(exchange.text), LIMIT)
        self.assertNotEqual(threads, [])
        self.assertNotIn(threading.main_thread(), threads)


if __name__ == "__main__":
    unittest.main()
