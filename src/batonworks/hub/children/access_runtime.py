"""The user's access switches on HubRuntime (spec 021): the gate every child call passes, and what is off, for plans,
`hub__status` and the settings API.

The switches are `ServerConfig.access`; what a tool needs comes from its `CallFacts`. The gate reads memory only.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from mcp.types import CallToolResult

from ...core.access import DATA, ENVS, GROUPS, LABELS, READ, SCHEMA, Access, ToolAccess, tool_access
from ...core.config import HubConfig, ToolRoute
from ..planning.policy import CallFacts
from ..results.runtime import error_result

# The switch key of a group without environments, in the settings API.
ALL_ENVS = "all"


def _needed(facts: CallFacts) -> ToolAccess:
    return tool_access(facts.meaning, facts.read_only, facts.accepts_env)


class AccessMixin:
    """Methods of HubRuntime for the access switches."""

    def _access(self, server_id: str) -> Access:
        server = self.config.servers.get(server_id)
        return server.access if server is not None else Access()

    def _tool_access(self, server_id: str) -> dict[str, ToolAccess]:
        """What each routed tool of the child needs, by exposed name."""
        return {name: _needed(facts) for name, facts in self._call_facts.items()
                if facts.server_id == server_id}

    def _access_denied(self, route: ToolRoute, arguments: Mapping[str, Any], request_id: str) -> CallToolResult | None:
        """The refusal of a call whose group the user turned off, or None. It runs before the cache and in every policy mode."""
        facts = self._call_facts.get(route.exposed_name) or CallFacts(route.exposed_name, route.server_id, False, False)
        refusal = _needed(facts).refusal(route.server_id, self._access(route.server_id), arguments)
        if refusal is None:
            return None
        self.audit.write(
            "tool.call.denied", level=logging.WARNING, request_id=request_id, feature=route.feature,
            server=route.server_id, tool=route.tool_name, reason=f"access:{refusal.group}",
        )
        return error_result(refusal.message)

    def _resource_denied(self, server_id: str) -> str | None:
        """Why a child's resource may not be read, or None. A resource names no environment, so it needs every read group on."""
        refusals = (ToolAccess(group, "read").refusal(server_id, self._access(server_id), {}) for group in (READ, SCHEMA, DATA))
        return next((refusal.message for refusal in refusals if refusal is not None), None)

    def _off_groups(self, server_id: str, env: str | None = None) -> dict[str, list[str]]:
        """The groups of the child's routed tools that are off, with the environments; with `env`, only what it affects."""
        access, off = self._access(server_id), {}
        tools = self._tool_access(server_id).values()
        for group in GROUPS:
            needing = [tool for tool in tools if tool.group == group]
            on = access.on(group)
            by_env = any(tool.env_arguments for tool in needing)
            if needing and len(on) < len(ENVS) and not (by_env and env in on):
                off[group] = [name for name in ENVS if name not in on]
        return off

    def access_off(self) -> dict[str, dict[str, list[str]]]:
        """Every child with something off: group -> environments."""
        return {server_id: off for server_id in self.config.servers if (off := self._off_groups(server_id))}

    def _plan_access_refusal(self, plan: Any) -> str | None:
        """Why the plan cannot work: every tool it would use of one child is off in its environment."""
        for server_id in sorted(plan.servers):
            tools = [tool for name, tool in self._tool_access(server_id).items()
                     if plan.playbook is None or name in plan.playbook.tools]
            if tools and all(tool.is_off(self._access(server_id), plan.env) for tool in tools):
                return (f"No access: the user turned off everything this plan needs from {server_id}"
                        f"{f' in {plan.env.upper()}' if plan.env else ''}. Tell the user; they can turn it on in batonworks "
                        "Status > Settings > MCPs. Do not plan around it with another environment or tool.")
        return None

    def _plan_access_notes(self, plan: Any) -> str:
        """The lines `hub__plan` adds when something the plan's children offer is off."""
        lines = [f"- {server_id}: {LABELS[group]} in {', '.join(envs).upper()}"
                 for server_id in sorted(plan.servers) for group, envs in self._off_groups(server_id, plan.env).items()]
        if not lines:
            return ""
        return "\n".join(["\nTurned off by the user (the Hub refuses these calls; tell the user when the task needs one):", *lines])

    def access_groups(self) -> dict[str, list[dict[str, Any]]]:
        """For the settings API: each child with routed tools, its groups and their switches (`all` when the group has no
        environments, None when the child does not support the group)."""
        found = {}
        for server_id in self.config.servers:
            tools, access = self._tool_access(server_id).values(), self._access(server_id)
            state = self.protocol_states.get(server_id)
            unsupported = state.manifest.unsupported if state is not None and state.manifest is not None else ()
            groups = []
            for group in GROUPS:
                needing, on = [tool for tool in tools if tool.group == group], access.on(group)
                if any(tool.env_arguments for tool in needing):
                    groups.append({"group": group, "switches": {env: env in on for env in ENVS}})
                elif needing:
                    groups.append({"group": group, "switches": {ALL_ENVS: len(on) == len(ENVS)}})
                elif group in unsupported:
                    groups.append({"group": group, "switches": None})
            if tools:
                found[server_id] = groups
        return found

    def _keep_live_access(self, new_config: HubConfig) -> HubConfig:
        """A reloaded config with the switches now in use for the children that run: one may have been clicked while it
        was read, and a change made by hand waits for a Hub restart."""
        return replace(new_config, servers={
            server_id: replace(server, access=self.config.servers.get(server_id, server).access)
            for server_id, server in new_config.servers.items()})

    def apply_access(self, server_id: str, access: Access) -> None:
        """Use the saved switches from the next call on. Turning something off also forgets stored results, so the rest of
        an earlier answer cannot be read either."""
        server = self.config.servers.get(server_id)
        if server is None:  # not running: the switches are read when the child starts
            return
        self.config = replace(self.config, servers={**self.config.servers, server_id: replace(server, access=access)})
        if self.full_results is not None and any(server.access.on(group) - access.on(group) for group in GROUPS):
            self.full_results.clear()
        self.audit.write("access.changed", server=server_id, off=self._off_groups(server_id))
