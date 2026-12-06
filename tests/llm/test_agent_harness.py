from __future__ import annotations

import inspect
import json
import unittest
from types import SimpleNamespace

from mcp.types import CallToolResult, TextContent

from batonworks.agents.readers import run_reader, ReaderTask
from batonworks.agents.roster import AgentSpec
from batonworks.llm import loop
from batonworks.llm.harness import ContextBudget, Exchange
from batonworks.llm.providers import AnthropicProvider, ModelProvider, ModelToolCall, ModelTurn, OpenAIProvider
from batonworks.core.settings import FlowSettings, JobSettings


def _exchanges(count: int, size: int) -> list[Exchange]:
    return [
        Exchange(
            tool_call_id=f"call-{index}",
            source_id=f"logs-{index:08x}",
            text=f"row {index}\n" + "x" * size,
        )
        for index in range(count)
    ]


def _total(exchanges: list[Exchange]) -> int:
    return sum(len(exchange.text) for exchange in exchanges)


class ContextBudgetTest(unittest.TestCase):
    def test_transcript_over_the_budget_is_brought_under_it(self) -> None:
        compacted = ContextBudget(max_chars=3000).compact(_exchanges(10, 1000))
        self.assertLessEqual(_total(compacted), 3000)

    def test_every_source_and_call_id_survives(self) -> None:
        exchanges = _exchanges(10, 1000)
        compacted = ContextBudget(max_chars=500).compact(exchanges)
        self.assertEqual(len(compacted), len(exchanges))
        self.assertEqual([e.source_id for e in compacted], [e.source_id for e in exchanges])
        self.assertEqual([e.tool_call_id for e in compacted], [e.tool_call_id for e in exchanges])

    def test_last_exchanges_stay_verbatim_when_the_budget_allows(self) -> None:
        exchanges = _exchanges(10, 1000)
        compacted = ContextBudget(max_chars=5000, keep_last_rounds=3).compact(exchanges)
        self.assertEqual([e.text for e in compacted[-3:]], [e.text for e in exchanges[-3:]])
        for older in compacted[:-3]:
            self.assertTrue(older.text.startswith("[cleared; evidence "), older.text)

    def test_cleared_note_keeps_the_source_id_and_first_line(self) -> None:
        exchanges = [
            Exchange("call-0", "logs-abc", "first line\nsecond line"),
            Exchange("call-1", "logs-def", "last result"),
        ]
        compacted = ContextBudget(max_chars=10000, keep_last_rounds=1).compact(exchanges)
        self.assertEqual(compacted[0].text, "[cleared; evidence logs-abc: first line]")
        self.assertEqual(compacted[1].text, "last result")

    def test_cleared_first_line_is_cut_for_one_long_line(self) -> None:
        exchanges = [Exchange("call-0", "logs-abc", "z" * 5000)]
        compacted = ContextBudget(max_chars=10000, keep_last_rounds=0).compact(exchanges)
        self.assertEqual(compacted[0].text, "[cleared; evidence logs-abc: " + "z" * 120 + "]")

    def test_result_without_evidence_is_cleared_without_a_source(self) -> None:
        exchanges = [Exchange("call-0", "", "Error: bad arguments")]
        compacted = ContextBudget(max_chars=10000, keep_last_rounds=0).compact(exchanges)
        self.assertEqual(compacted[0].text, "[cleared: Error: bad arguments]")
        self.assertEqual(compacted[0].source_id, "")

    def test_input_list_is_not_changed(self) -> None:
        exchanges = _exchanges(6, 800)
        before = [e.text for e in exchanges]
        ContextBudget(max_chars=1000).compact(exchanges)
        self.assertEqual([e.text for e in exchanges], before)

    def test_budget_too_small_for_the_notes_is_best_effort(self) -> None:
        exchanges = _exchanges(4, 300)
        compacted = ContextBudget(max_chars=0).compact(exchanges)
        self.assertEqual(len(compacted), 4)
        self.assertTrue(all(e.text.startswith("[cleared; evidence ") for e in compacted))

    def test_empty_transcript_stays_empty(self) -> None:
        self.assertEqual(ContextBudget(max_chars=10).compact([]), [])


class _RecordingProvider(ModelProvider):
    """Returns scripted turns and records the size of each transcript it is sent."""

    def __init__(self, turns: list[ModelTurn]) -> None:
        self.turns = list(turns)
        self.sizes: list[int] = []
        self.transcripts: list[list[dict]] = []

    async def complete(self, messages: list[dict], tools: list, *, max_output_tokens: int = 2048) -> ModelTurn:
        self.transcripts.append(list(messages))
        self.sizes.append(sum(len(str(message.get("content") or "")) for message in messages))
        return self.turns.pop(0)


def _query_turns(count: int) -> list[ModelTurn]:
    turns = [
        ModelTurn(text="", tool_calls=(ModelToolCall(f"call-{index}", "logs__query", {"n": index}),))
        for index in range(count)
    ]
    return [*turns, ModelTurn(text="All checked", tool_calls=())]


SPEC = AgentSpec("runtime", "read-logs", ("logs",), "none", ("task", "kb"), "reader-evidence", "You are the logs specialist.")


class _Hub:
    """A hub client with one read-only logs tool, whose result text is a function of the call's arguments."""

    def __init__(self, text_for=lambda arguments: "rows") -> None:
        self.text_for = text_for

    async def plan(self, task: str, **options) -> str:
        return "plan-1"

    async def list_tools(self) -> list:
        return LOG_TOOLS

    async def call(self, name: str, arguments) -> CallToolResult:
        return CallToolResult(content=[TextContent(type="text", text=self.text_for(arguments))], is_error=False)


async def _read(provider: ModelProvider, hub: _Hub | None = None, **options):
    async def record(item) -> None:
        pass

    return await run_reader(SPEC, provider, hub or _Hub(), ReaderTask("Analyze logs"), take_call=lambda: None, record=record, **options)


class ReaderContextBudgetTest(unittest.IsolatedAsyncioTestCase):
    async def test_transcript_stays_within_context_chars_over_ten_rounds(self) -> None:
        provider = _RecordingProvider(_query_turns(10))
        hub = _Hub(lambda arguments: f"row {arguments['n']}\n" + "x" * 1000)
        outcome = await _read(provider, hub, max_rounds=11, context_chars=3000)
        self.assertEqual(outcome.summary, "All checked")
        self.assertEqual(len(provider.sizes), 11)
        self.assertLessEqual(max(provider.sizes), 3000, provider.sizes)
        first_ref = outcome.evidence_ids[0]
        self.assertIn(f"[cleared; evidence {first_ref}:", str(provider.transcripts[-1]))
        self.assertEqual(len(outcome.evidence_ids), 10)


class ReaderLimitsTest(unittest.IsolatedAsyncioTestCase):
    async def test_result_chars_truncates_the_text_the_model_reads(self) -> None:
        call = ModelToolCall("call-0", "logs__query", {})
        provider = _RecordingProvider([ModelTurn(text="", tool_calls=(call,)), ModelTurn(text="Done", tool_calls=())])
        await _read(provider, _Hub(lambda arguments: "word " * 200), result_chars=100)
        tool_messages = [m for m in provider.transcripts[-1] if m["role"] == "tool"]
        self.assertEqual(len(tool_messages[0]["content"]), 100)

    def test_limits_default_to_the_settings_values(self) -> None:
        defaults = {name: parameter.default for name, parameter in inspect.signature(run_reader).parameters.items()}
        self.assertEqual(defaults["max_rounds"], FlowSettings().max_rounds_per_agent)
        self.assertEqual(defaults["result_chars"], JobSettings().tool_result_chars)
        self.assertEqual(defaults["context_chars"], JobSettings().context_chars)
        self.assertEqual(loop.MAX_TOOL_RESULT_CHARS, JobSettings().tool_result_chars)


class _FakeCreate:
    """Records each request's keyword arguments and answers with a plain text reply."""

    def __init__(self) -> None:
        self.requests: list[dict] = []

    async def create(self, **kwargs) -> SimpleNamespace:
        self.requests.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")], output=[], output_text="ok")


class HarnessFakeClient:
    def __init__(self) -> None:
        self.calls = _FakeCreate()
        self.messages = self.calls
        self.responses = self.calls


def _read_only(name: str) -> SimpleNamespace:
    return SimpleNamespace(
        name=name, description=f"{name} tool", inputSchema={"type": "object"},
        annotations=SimpleNamespace(read_only_hint=True),
    )


LOG_TOOLS = [_read_only("logs__search"), _read_only("logs__query")]
SYSTEM_MESSAGE = {"role": "system", "content": "You are the logs specialist."}
USER_MESSAGE = {"role": "user", "content": "Analyze logs"}


class AnthropicPromptCacheTest(unittest.IsolatedAsyncioTestCase):
    async def _request(self, prompt_cache: bool) -> dict:
        client = HarnessFakeClient()
        provider = AnthropicProvider("test-model", "test-only-key", client=client, prompt_cache=prompt_cache)
        await provider.complete([SYSTEM_MESSAGE, USER_MESSAGE], LOG_TOOLS)
        return client.calls.requests[0]

    def test_prompt_cache_defaults_to_the_settings_value(self) -> None:
        provider = AnthropicProvider("test-model", "test-only-key")
        self.assertIs(provider.prompt_cache, JobSettings().prompt_cache)

    async def test_no_cache_control_when_prompt_cache_is_off(self) -> None:
        request = await self._request(prompt_cache=False)
        self.assertNotIn("cache_control", json.dumps(request))
        self.assertEqual(request["system"], "You are the logs specialist.")

    async def test_breakpoints_on_the_last_tool_and_the_system_block(self) -> None:
        request = await self._request(prompt_cache=True)
        self.assertEqual([tool["name"] for tool in request["tools"]], ["logs__query", "logs__search"])
        self.assertNotIn("cache_control", request["tools"][0])
        self.assertEqual(request["tools"][-1]["cache_control"], {"type": "ephemeral"})
        self.assertEqual(request["system"], [{
            "type": "text", "text": "You are the logs specialist.", "cache_control": {"type": "ephemeral"},
        }])

    async def test_no_empty_system_block_without_a_system_prompt(self) -> None:
        client = HarnessFakeClient()
        provider = AnthropicProvider("test-model", "test-only-key", client=client, prompt_cache=True)
        await provider.complete([USER_MESSAGE], [])
        self.assertEqual(client.calls.requests[0]["system"], "")

    async def test_stable_prefix_is_the_same_for_two_runs(self) -> None:
        client = HarnessFakeClient()
        provider = AnthropicProvider("test-model", "test-only-key", client=client, prompt_cache=True)
        await _read(provider)
        await _read(provider)
        first, second = client.calls.requests
        self.assertEqual(json.dumps(first["tools"]), json.dumps(second["tools"]))
        self.assertEqual(json.dumps(first["system"]), json.dumps(second["system"]))


class OpenAIToolOrderTest(unittest.IsolatedAsyncioTestCase):
    async def test_tools_are_sent_sorted_by_name(self) -> None:
        client = HarnessFakeClient()
        provider = OpenAIProvider("test-model", "test-only-key", client=client)
        await provider.complete([SYSTEM_MESSAGE, USER_MESSAGE], LOG_TOOLS)  # declared as search, then query
        request = client.calls.requests[0]
        self.assertEqual([tool["name"] for tool in request["tools"]], ["logs__query", "logs__search"])


if __name__ == "__main__":
    unittest.main()
