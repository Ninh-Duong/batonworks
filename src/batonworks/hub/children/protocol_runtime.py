"""Batonworks Child Protocol on HubRuntime: each child's protocol state, what it blocks, and its manifest pin.

The state comes from `protocol_probe`. A `pending` or `rejected` child's tools are not routed, the reserved `baton_*`
tools never are, and a compliant child's tools are routed only when its manifest describes them. The manifest hash is
pinned with the tool pins under MANIFEST_PIN_TOOL, so a changed manifest is audited like a changed tool definition and,
with `security.toolPinMode` `enforce`, holds the child's tools until the pins are accepted.
"""
from __future__ import annotations

import asyncio
from typing import Any

from mcp.types import Tool

from ...core.child_protocol import RESERVED_TOOLS, ToolMeaning
from .protocol_probe import COMPLIANT, PENDING, REJECTED, ProtocolProbe, ProtocolState, first_state

MANIFEST_PIN_TOOL = "baton_describe:manifest"


class ProtocolMixin:
    """Methods of HubRuntime for the child protocol."""

    def _setup_protocol(self) -> None:
        children = self.settings.children
        self.protocol_states: dict[str, ProtocolState] = {}
        self.protocol_probe = ProtocolProbe(self.audit, children.describe_timeout_seconds)
        # Probes started while the Hub starts: `connect` waits for them before it registers the first routes.
        self._starting_probes: set[asyncio.Task[None]] = set()

    def _start_protocol(self, server_id: str, client: Any, tools: dict[str, Tool], *, again: bool = False) -> None:
        """Set the state known at connect and probe the rest in the background, off the tool-call path.

        `again` (after tools/list_changed) keeps the current state, and so the routes, until the new probe settles.
        """
        first = first_state(tools, self.settings.children.protocol_mode)
        if first.state != PENDING:  # settled now: nothing to ask a child without `baton_describe`
            self.config_sources.forget(server_id)
            self.protocol_probe.audit_first(server_id, first, len(tools))
            self.protocol_states[server_id] = first
            return
        if not (again and server_id in self.protocol_states):
            self.protocol_states[server_id] = first
        try:
            asyncio.get_running_loop()
        except RuntimeError:  # no loop (sync tests): the first state stays
            return
        probe = asyncio.ensure_future(self._probe_protocol(server_id, client, tools))
        self._keep_background(probe)
        if self._starting:
            self._starting_probes.add(probe)

    async def _wait_for_protocol_probes(self) -> None:
        """Wait for the probes started during startup, so the first routes already follow each child's settled state.

        A child whose probe is slower than two describe timeouts is not waited for: its routes follow when it settles.
        """
        probes = {probe for probe in self._starting_probes if not probe.done()}
        self._starting_probes.clear()
        if probes:
            await asyncio.wait(probes, timeout=2 * self.settings.children.describe_timeout_seconds)

    async def _probe_protocol(self, server_id: str, client: Any, tools: dict[str, Tool]) -> None:
        state, groups = await self.protocol_probe.probe(server_id, client, tools)
        if self.clients.get(server_id) is not client:
            return  # the child reconnected meanwhile; the newer probe decides
        self._settle_protocol(server_id, state, groups)

    def _settle_protocol(self, server_id: str, state: ProtocolState, groups: dict[str, str] | None) -> None:
        before = self.protocol_states.get(server_id)
        if before is not None and before.manifest_hash and state.manifest_hash and before.manifest_hash != state.manifest_hash:
            self.audit.write("child.protocol.changed", server_id=server_id, old=before.manifest_hash[:12], new=state.manifest_hash[:12])
        self.protocol_states[server_id] = state
        if groups is not None:
            self.config_sources.record(server_id, groups)
        same_routes = before is not None and (before.state, before.manifest_hash) == (state.state, state.manifest_hash)
        if not self._starting and not same_routes:
            self._schedule_announcement(self._rebuild_child_routes(server_id))

    def _protocol_block(self, server_id: str, tool_name: str) -> str | None:
        """Why the protocol holds this tool back, or None."""
        if tool_name in RESERVED_TOOLS:
            return "reserved protocol tool"
        state = self.protocol_states.get(server_id)
        if state is None:
            return None
        if state.state in (PENDING, REJECTED):
            return f"protocol {state.state}" + (f" ({state.reason})" if state.state == REJECTED else "")
        if state.state == COMPLIANT and tool_name not in state.manifest.tools:
            return "not described by the child's manifest"
        if self.settings.security.tool_pin_mode == "enforce" and MANIFEST_PIN_TOOL in self._pin_changes.get(server_id, ()):
            return "manifest pin mismatch"
        return None

    def tool_meaning(self, server_id: str, tool_name: str) -> ToolMeaning | None:
        """What the child's manifest declares for one of its tools."""
        state = self.protocol_states.get(server_id)
        return state.manifest.tools.get(tool_name) if state is not None and state.manifest is not None else None

    def protocol_status(self) -> dict[str, dict[str, str]]:
        return {server_id: state.as_status() for server_id, state in self.protocol_states.items()}

    def _pin_tools(self, server_id: str) -> dict[str, Tool]:
        """The child's tools as the pins see them, plus one entry for its manifest when it has one."""
        tools = dict(self._discovered.get(server_id, {}))
        state = self.protocol_states.get(server_id)
        if state is not None and state.manifest_hash:
            tools[MANIFEST_PIN_TOOL] = Tool(name=MANIFEST_PIN_TOOL, description=state.manifest_hash, input_schema={"type": "object"})
        return tools
