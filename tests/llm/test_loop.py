"""The shared model and tool loop (spec 011 T065)."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from typing import Any

from mcp.types import CallToolResult, TextContent

from batonworks.llm.harness import Exchange
from batonworks.llm.loop import LoopError, StopLoop, json_object, minimize_model_content, run_model_loop, validate_tool_call
from batonworks.llm.providers import ModelToolCall, ModelTurn


class ScriptedProvider:
    """Returns the turns in order and records the messages of every request."""

    def __init__(self, *turns: ModelTurn) -> None:
        self.turns = list(turns)
        self.requests: list[list[dict[str, Any]]] = []

    async def complete(self, messages, tools, *, max_output_tokens: int = 0) -> ModelTurn:
        self.requests.append([dict(message) for message in messages])
        return self.turns.pop(0)


def call(name: str = "read", call_id: str = "c1", **arguments: Any) -> ModelToolCall:
    return ModelToolCall(call_id, name, arguments)


def ask(*calls: ModelToolCall) -> ModelTurn:
    return ModelTurn("", tuple(calls))


BASE = [{"role": "system", "content": "be brief"}, {"role": "user", "content": "task"}]
TOOLS = [SimpleNamespace(name="read", input_schema={"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]})]


class RunModelLoopTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_turn_without_a_tool_call_ends_the_loop_with_its_text(self) -> None:
        provider = ScriptedProvider(ModelTurn("  the answer  "))

        async def never(_: ModelToolCall) -> tuple[Exchange, Any]:
            raise AssertionError("no tool was requested")

        outcome = await run_model_loop(provider, BASE, TOOLS, never, max_rounds=3)
        self.assertEqual((outcome.text, outcome.records, outcome.exhausted), ("the answer", [], False))

    async def test_each_tool_call_goes_to_the_handler_and_its_answer_reaches_the_next_request(self) -> None:
        provider = ScriptedProvider(ask(call(n=1), call(call_id="c2", n=2)), ModelTurn("done"))
        seen: list[str] = []

        async def handle(request: ModelToolCall) -> tuple[Exchange, Any]:
            seen.append(request.call_id)
            return Exchange(request.call_id, f"src-{request.call_id}", f"result of {request.call_id}"), f"record-{request.call_id}"

        outcome = await run_model_loop(provider, BASE, TOOLS, handle, max_rounds=3)
        self.assertEqual((seen, outcome.records, outcome.text), (["c1", "c2"], ["record-c1", "record-c2"], "done"))
        second = provider.requests[1]
        self.assertEqual([m["role"] for m in second], ["system", "user", "assistant", "tool", "tool"])
        self.assertEqual([m["content"] for m in second if m["role"] == "tool"], ["result of c1", "result of c2"])
        self.assertEqual(second[2]["tool_calls"][0]["arguments"], {"n": 1})

    async def test_the_loop_stops_at_the_round_limit_and_says_so(self) -> None:
        provider = ScriptedProvider(*[ask(call(call_id=f"c{n}", n=n)) for n in range(5)])

        async def handle(request: ModelToolCall) -> tuple[Exchange, Any]:
            return Exchange(request.call_id, "", "x"), None

        outcome = await run_model_loop(provider, BASE, TOOLS, handle, max_rounds=3)
        self.assertEqual((outcome.exhausted, outcome.text, len(provider.requests), len(outcome.records)), (True, "", 3, 3))

    async def test_older_results_are_cleared_to_fit_the_context_but_evidence_ids_stay(self) -> None:
        provider = ScriptedProvider(*[ask(call(call_id=f"c{n}", n=n)) for n in range(5)], ModelTurn("done"))

        async def handle(request: ModelToolCall) -> tuple[Exchange, Any]:
            return Exchange(request.call_id, f"src-{request.call_id}", "x" * 400), None

        await run_model_loop(provider, BASE, TOOLS, handle, max_rounds=8, context_chars=1500)
        last_tools = [m["content"] for m in provider.requests[-1] if m["role"] == "tool"]
        self.assertTrue(any(text.startswith("[cleared; evidence src-c0") for text in last_tools), last_tools)
        self.assertEqual(last_tools[-1], "x" * 400)  # the newest result stays whole

    async def test_a_handler_can_stop_the_loop_and_the_calls_so_far_are_kept(self) -> None:
        provider = ScriptedProvider(ask(call(call_id="c1", n=1)), ask(call(call_id="c2", n=2)), ModelTurn("never"))

        async def handle(request: ModelToolCall) -> tuple[Exchange, Any]:
            if request.call_id == "c2":
                raise StopLoop
            return Exchange(request.call_id, "", "x"), request.call_id

        outcome = await run_model_loop(provider, BASE, TOOLS, handle, max_rounds=5)
        self.assertEqual((outcome.stopped, outcome.records, outcome.exhausted, outcome.text), (True, ["c1"], False, ""))
        self.assertEqual(len(provider.requests), 2)

    async def test_a_provider_error_ends_the_loop(self) -> None:
        class Broken:
            async def complete(self, *args, **kwargs):
                raise RuntimeError("down")

        async def handle(_: ModelToolCall) -> tuple[Exchange, Any]:
            raise AssertionError

        with self.assertRaises(RuntimeError):
            await run_model_loop(Broken(), BASE, TOOLS, handle, max_rounds=2)


class ValidateToolCallTest(unittest.TestCase):
    def test_a_valid_call_returns_the_tool(self) -> None:
        self.assertIs(validate_tool_call(call(n=3), TOOLS), TOOLS[0])

    def test_a_tool_that_was_not_offered_and_bad_arguments_are_refused_with_a_safe_message(self) -> None:
        with self.assertRaisesRegex(LoopError, "not offered"):
            validate_tool_call(call("other", n=1), TOOLS)
        with self.assertRaisesRegex(LoopError, "do not match the tool schema"):
            validate_tool_call(call(n="three"), TOOLS)


class MinimizeModelContentTest(unittest.TestCase):
    def test_sensitive_fields_and_emails_never_reach_a_provider(self) -> None:
        text = minimize_model_content({"user": "a@example.com", "password": "hunter2", "note": "mail me at c@example.com"})
        self.assertNotIn("hunter2", text)
        self.assertNotIn("@b.example", text)
        self.assertNotIn("c@example.com", text)
        self.assertIn("[REDACTED_EMAIL]", text)

    def test_the_text_is_cut_to_the_limit_and_a_tool_result_is_read_as_text(self) -> None:
        result = CallToolResult(content=[TextContent(type="text", text="a" * 500)])
        self.assertEqual(len(minimize_model_content(result, limit=100)), 100)


class JsonObjectTest(unittest.TestCase):
    def test_the_object_is_found_in_a_bare_answer_a_fence_and_a_sentence(self) -> None:
        for text in ('{"a": 1}', 'Here it is:\n```json\n{"a": 1}\n```', 'Sure. {"a": 1} Hope it helps.'):
            with self.subTest(text=text):
                self.assertEqual(json_object(text), {"a": 1})

    def test_anything_that_is_not_one_json_object_is_none(self) -> None:
        for text in ("", "no braces", "{broken", "{not: json}", "[1, 2]", '"text"', "}{", '{"a": 1} and {"b": 2}'):
            with self.subTest(text=text):
                self.assertIsNone(json_object(text))


if __name__ == "__main__":
    unittest.main()
