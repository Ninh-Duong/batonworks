"""The model providers of the agents: one for each configured agent, built from its provider, model and key."""
from __future__ import annotations

from collections.abc import Callable

from ..core.settings import JobSettings
from ..llm.config import AGENT_NAMES, DEFAULT_OPENCODE_BASE_URL, AgentConfig
from ..llm.providers import (
    PACKAGE_MISSING_MESSAGE, AnthropicProvider, GeminiProvider, ModelProvider, OpenAIProvider, OpenCodeProvider,
    provider_package_installed,
)


def create_provider(
    config: AgentConfig, *, prompt_cache: bool = JobSettings().prompt_cache,
    timeout_seconds: float = JobSettings().provider_timeout_seconds,
) -> ModelProvider:
    if not config.configured or not config.provider or not config.model or not config.api_key:
        raise ValueError("Agent is not configured")
    provider_types = {
        "openai": OpenAIProvider,
        "anthropic": AnthropicProvider,
        "gemini": GeminiProvider,
        "opencode": OpenCodeProvider,
    }
    provider_type = provider_types.get(config.provider)
    if provider_type is None:
        raise ValueError("Unsupported provider")
    if not provider_package_installed(config.provider):
        raise ValueError(PACKAGE_MISSING_MESSAGE)
    if provider_type is AnthropicProvider:
        return AnthropicProvider(
            config.model, config.api_key, prompt_cache=prompt_cache, timeout_seconds=timeout_seconds,
        )
    if provider_type is OpenCodeProvider:
        return OpenCodeProvider(
            config.model, config.api_key, base_url=config.base_url or DEFAULT_OPENCODE_BASE_URL,
            timeout_seconds=timeout_seconds,
        )
    return provider_type(config.model, config.api_key, timeout_seconds=timeout_seconds)


def create_team_providers(
    agents: dict[str, AgentConfig], provider_factory: Callable[[AgentConfig], ModelProvider],
) -> dict[str, ModelProvider]:
    """The model provider of each configured agent among the ten; the Writer runs a coding CLI and has none."""
    providers: dict[str, ModelProvider] = {}
    for name in AGENT_NAMES:
        config = agents.get(name)
        if config and config.provider and config.configured:
            try:
                providers[name] = provider_factory(config)
            except Exception:
                continue  # a broken agent is unavailable; the others still start
    return providers
