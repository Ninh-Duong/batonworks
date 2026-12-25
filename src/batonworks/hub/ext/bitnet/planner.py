from __future__ import annotations

import asyncio
from typing import Any

from ....core.extensions import PlanAssistant, PlanContext, PlanHints
from .client import BitnetClient
from .rules import parse_rules


_KEY_SPECS = {
    "playbook": "playbook (one of {ids} or null)",
    "servers": "servers (array, subset of {servers})",
    "env": "env (one of {envs} or null)",
}


def _build_system_prompt(context: PlanContext, unresolved: frozenset[str]) -> str:
    parts: list[str] = []
    if "playbook" in unresolved:
        ids_str = ", ".join(sorted(context.playbooks)) if context.playbooks else "none"
        parts.append(_KEY_SPECS["playbook"].format(ids=ids_str))
    if "servers" in unresolved:
        srv_str = ", ".join(sorted(context.servers)) if context.servers else "none"
        parts.append(_KEY_SPECS["servers"].format(servers=srv_str))
    if "env" in unresolved:
        envs_str = ", ".join(sorted(context.envs if context.envs else ("dev", "stg", "prod")))
        parts.append(_KEY_SPECS["env"].format(envs=envs_str))

    keys_spec = ", ".join(parts)
    return (
        "You map an operator request to a JSON object. "
        "Reply with one JSON object only, no prose. "
        f"Keys: {keys_spec}. Use null when unsure."
    )


def _validate_model_reply(
    reply: dict[str, Any] | None, context: PlanContext, unresolved: frozenset[str],
) -> tuple[str | None, tuple[str, ...], str | None]:
    if not reply or not isinstance(reply, dict):
        return None, (), None

    playbook = None
    if "playbook" in unresolved:
        val = reply.get("playbook")
        if isinstance(val, str) and val in context.playbooks:
            playbook = val

    servers: list[str] = []
    if "servers" in unresolved:
        val = reply.get("servers")
        if isinstance(val, list):
            servers = [s for s in val if isinstance(s, str) and s in context.servers]

    env = None
    if "env" in unresolved:
        val = reply.get("env")
        valid_envs = set(context.envs if context.envs else ("dev", "stg", "prod"))
        if isinstance(val, str) and val in valid_envs:
            env = val

    return playbook, tuple(servers), env


class BitnetPlanAssistant(PlanAssistant):
    def __init__(self, client: BitnetClient, *, timeout: float = 3.0) -> None:
        self.client = client
        self.timeout = timeout

    async def hints(self, context: PlanContext) -> PlanHints | None:
        try:
            return await self._get_hints(context)
        except Exception:
            try:
                rule_res = parse_rules(context)
                return rule_res.hints if _has_hints(rule_res.hints) else None
            except Exception:
                return None

    assist_plan = hints

    async def _get_hints(self, context: PlanContext) -> PlanHints | None:
        rule_res = parse_rules(context)
        # A playbook the rules found settles the plan: waiting for the model would only add seconds.
        if rule_res.hints.playbook or not rule_res.unresolved:
            return rule_res.hints

        system = _build_system_prompt(context, rule_res.unresolved)
        try:
            # The model gets the whole budget; when it runs out, the rule hints still stand.
            model_reply = await asyncio.wait_for(
                self.client.complete_json(system, context.task, max_tokens=128, timeout=self.timeout), self.timeout,
            )
        except TimeoutError:
            model_reply = None
        m_pb, m_srv, m_env = _validate_model_reply(model_reply, context, rule_res.unresolved)

        final_pb = rule_res.hints.playbook or m_pb
        final_srv = rule_res.hints.servers or m_srv
        final_env = rule_res.hints.env or m_env
        if not any((final_pb, final_srv, final_env)):
            return None

        source = "bitnet" if (m_pb or m_srv or m_env) else "rules"
        return PlanHints(playbook=final_pb, servers=final_srv, env=final_env, source=source)


def _has_hints(hints: PlanHints) -> bool:
    return bool(hints.playbook or hints.servers or hints.env)
