from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock


TOOL = {"name": "logs__search", "description": "Search logs", "input_schema": {"type": "object"}}


class ModelProviderTest(unittest.TestCase):
    def test_openai_normalizes_final_text_and_multiple_function_calls(self) -> None:
        from batonworks.llm.providers import OpenAIProvider

        response = SimpleNamespace(output=[
            SimpleNamespace(type="message", content=[SimpleNamespace(type="output_text", text="Found evidence")]),
            SimpleNamespace(type="function_call", call_id="c1", name="logs__search", arguments='{"q":"500"}'),
            SimpleNamespace(type="function_call", call_id="c2", name="source__search", arguments='{"q":"retry"}'),
        ])
        client = SimpleNamespace(responses=SimpleNamespace(create=AsyncMock(return_value=response)))
        provider = OpenAIProvider("test-model", "test-only-key", client=client)

        turn = asyncio.run(provider.complete([{"role": "user", "content": "find the cause"}], [TOOL]))

        self.assertEqual(turn.text, "Found evidence")
        self.assertEqual([call.call_id for call in turn.tool_calls], ["c1", "c2"])
        sent = client.responses.create.await_args.kwargs
        self.assertEqual(sent["model"], "test-model")
        self.assertEqual(sent["tools"][0]["name"], "logs__search")

    def test_anthropic_normalizes_text_and_tool_use(self) -> None:
        from batonworks.llm.providers import AnthropicProvider

        response = SimpleNamespace(content=[
            SimpleNamespace(type="text", text="Need one lookup"),
            SimpleNamespace(type="tool_use", id="tool-1", name="logs__search", input={"q": "500"}),
        ])
        client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(return_value=response)))
        provider = AnthropicProvider("test-model", "test-only-key", client=client)

        turn = asyncio.run(provider.complete([{"role": "user", "content": "find errors"}], [TOOL]))

        self.assertEqual(turn.text, "Need one lookup")
        self.assertEqual(turn.tool_calls[0].arguments, {"q": "500"})
        self.assertEqual(client.messages.create.await_args.kwargs["tools"][0]["name"], "logs__search")

    def test_gemini_normalizes_text_and_function_calls(self) -> None:
        from batonworks.llm.providers import GeminiProvider

        response = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[
            SimpleNamespace(text="Found a matching service"),
            SimpleNamespace(function_call=SimpleNamespace(id="g1", name="logs__search", args={"q": "500"})),
        ]))])
        models = SimpleNamespace(generate_content=AsyncMock(return_value=response))
        client = SimpleNamespace(aio=SimpleNamespace(models=models))
        provider = GeminiProvider("test-model", "test-only-key", client=client)

        turn = asyncio.run(provider.complete([{"role": "user", "content": "find errors"}], [TOOL]))

        self.assertEqual(turn.text, "Found a matching service")
        self.assertEqual(turn.tool_calls[0].call_id, "g1")
        self.assertEqual(models.generate_content.await_args.kwargs["model"], "test-model")

    def test_malformed_arguments_and_provider_errors_are_sanitized(self) -> None:
        from batonworks.llm.providers import OpenAIProvider, ProviderError

        malformed = SimpleNamespace(output=[SimpleNamespace(
            type="function_call", call_id="bad", name="logs__search", arguments="{bad",
        )])
        provider = OpenAIProvider(
            "test-model", "do-not-leak-this-key",
            client=SimpleNamespace(responses=SimpleNamespace(create=AsyncMock(return_value=malformed))),
        )
        with self.assertRaises(ProviderError):
            asyncio.run(provider.complete([], [TOOL]))

        failing = OpenAIProvider(
            "test-model", "do-not-leak-this-key",
            client=SimpleNamespace(responses=SimpleNamespace(create=AsyncMock(side_effect=RuntimeError("do-not-leak-this-key")))),
        )
        with self.assertRaises(ProviderError) as caught:
            asyncio.run(failing.complete([], [TOOL]))
        self.assertNotIn("do-not-leak-this-key", str(caught.exception))

    def test_openai_responses_are_not_stored(self) -> None:
        from batonworks.llm.providers import OpenAIProvider

        client = SimpleNamespace(responses=SimpleNamespace(create=AsyncMock(return_value=SimpleNamespace(output=[]))))
        asyncio.run(OpenAIProvider("test-model", "test-only-key", client=client).complete([], [TOOL]))
        self.assertIs(client.responses.create.await_args.kwargs["store"], False)

    def test_sdk_clients_get_an_explicit_retry_limit_and_the_timeout(self) -> None:
        import sys
        from unittest.mock import MagicMock, patch

        from batonworks.llm.config import DEFAULT_OPENCODE_BASE_URL
        from batonworks.llm.providers import (
            DEFAULT_TIMEOUT_SECONDS, MAX_RETRIES, AnthropicProvider, GeminiProvider, OpenAIProvider, OpenCodeProvider,
        )

        openai, anthropic, genai = MagicMock(), MagicMock(), MagicMock()
        google = MagicMock(genai=genai)
        modules = {"openai": openai, "anthropic": anthropic, "google": google, "google.genai": genai}
        with patch.dict(sys.modules, modules):
            OpenAIProvider("test-model", "test-only-key")._create_client()
            OpenCodeProvider("test-model", "test-only-key")._create_client()
            AnthropicProvider("test-model", "test-only-key")._create_client()
            GeminiProvider("test-model", "test-only-key")._create_client()
        self.assertEqual(MAX_RETRIES, 2)
        for factory in (openai.AsyncOpenAI, anthropic.AsyncAnthropic):
            self.assertEqual(factory.call_args.kwargs["max_retries"], MAX_RETRIES)
            self.assertEqual(factory.call_args.kwargs["timeout"], DEFAULT_TIMEOUT_SECONDS)
        self.assertEqual(openai.AsyncOpenAI.call_args.kwargs["base_url"], DEFAULT_OPENCODE_BASE_URL)
        options = genai.Client.call_args.kwargs["http_options"]
        self.assertEqual(options["retry_options"], {"attempts": MAX_RETRIES + 1})
        self.assertEqual(options["timeout"], int(DEFAULT_TIMEOUT_SECONDS * 1000))

    def test_opencode_normalizes_chat_completion_and_sanitizes_errors(self) -> None:
        from batonworks.llm.providers import OpenCodeProvider, ProviderError

        message = SimpleNamespace(
            content=None,
            tool_calls=[SimpleNamespace(id="tc1", function=SimpleNamespace(name="logs__search", arguments='{"q":"500"}'))],
        )
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
            create=AsyncMock(return_value=SimpleNamespace(choices=[SimpleNamespace(message=message)])),
        )))
        provider = OpenCodeProvider("test-model", "test-only-key", client=client)
        turn = asyncio.run(provider.complete([
            {"role": "system", "content": "sys"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "tc0", "name": "logs__search", "arguments": {"q": "1"}}]},
            {"role": "tool", "tool_call_id": "tc0", "content": "ok"},
        ], [TOOL]))

        self.assertEqual(turn.text, "")
        self.assertEqual(turn.tool_calls[0].call_id, "tc1")
        self.assertEqual(turn.tool_calls[0].arguments, {"q": "500"})
        sent = client.chat.completions.create.await_args.kwargs
        self.assertEqual(sent["tools"][0]["function"]["name"], "logs__search")

        failing = OpenCodeProvider(
            "test-model", "do-not-leak-this-key",
            client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
                create=AsyncMock(side_effect=RuntimeError("do-not-leak-this-key")),
            ))),
        )
        with self.assertRaises(ProviderError) as caught:
            asyncio.run(failing.complete([{"role": "user", "content": "hi"}], []))
        self.assertNotIn("do-not-leak-this-key", str(caught.exception))


class ProviderFactoryTest(unittest.TestCase):
    """`create_provider` and `create_team_providers` live in `llm`: the flow part only receives the providers."""

    def test_an_unconfigured_or_unsupported_agent_gets_no_provider(self) -> None:
        from batonworks.llm.config import AgentConfig
        from batonworks.llm.providers import create_provider

        with self.assertRaisesRegex(ValueError, "not configured"):
            create_provider(AgentConfig("ticket", None, None))
        with self.assertRaisesRegex(ValueError, "Unsupported provider"):
            create_provider(AgentConfig("ticket", "unknown", "example-model", "test-only-key"))

    def test_the_team_gets_a_provider_for_each_configured_agent_and_skips_a_broken_one(self) -> None:
        from batonworks.llm.config import AgentConfig
        from batonworks.llm.providers import create_team_providers

        def factory(config: AgentConfig) -> str:
            if config.name == "source":
                raise ValueError("package missing")
            return f"provider-{config.name}"

        agents = {
            "ticket": AgentConfig("ticket", "openai", "example-model", "test-only-key"),
            "source": AgentConfig("source", "openai", "example-model", "test-only-key"),
            "pr": AgentConfig("pr", None, None),
            "writer": AgentConfig("writer", None, None, runner="codex"),
        }
        self.assertEqual(create_team_providers(agents, factory), {"ticket": "provider-ticket"})


if __name__ == "__main__":
    unittest.main()
