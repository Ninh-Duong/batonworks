"""Whether a connected child follows the Batonworks Child Protocol, and what its manifest declares (docs/child-protocol.md).

A child follows the protocol when it lists `baton_describe`. (The `capabilities.experimental` marker is optional: MCP's
2026-07-28 discover handshake does not carry it to the client.) At connect the child gets a first state at once:
`pending` (probe to run), `rejected` (no `baton_describe`), or `legacy` when `children.protocolMode` is `legacy`: an
outside server the Hub routes without meanings. Only a pending child is probed, in the background, off the tool-call
path: the probe calls `baton_describe` and `baton_health` (`check: "config"`) under a timeout, validates both, and
checks the manifest against the listed tools. The probe never raises; only reason codes and names are audited, never values.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ...core.audit import AuditLog, describe_exception
from ...core.child_protocol import (Manifest, ManifestError, check_against_tools, parse_manifest,
                                    result_payload, supports_protocol, validate_payload)

PENDING, COMPLIANT, LEGACY, REJECTED = "pending", "compliant", "legacy", "rejected"
DESCRIBE_TOOL = "baton_describe"


@dataclass(frozen=True)
class ProtocolState:
    state: str
    reason: str = "ok"
    protocol: str | None = None
    manifest: Manifest | None = None
    manifest_hash: str | None = None

    def as_status(self) -> dict[str, str]:
        status = {"state": self.state, "reason": self.reason}
        return status | ({"protocol": self.protocol} if self.protocol else {})


def first_state(tools: Mapping[str, Any], mode: str) -> ProtocolState:
    """The state known at connect, before any call: from the listed tools and `children.protocolMode` alone."""
    if DESCRIBE_TOOL in tools:
        return ProtocolState(PENDING)
    return ProtocolState(LEGACY) if mode == "legacy" else ProtocolState(REJECTED, "not_bcp")


def manifest_hash(payload: Any) -> str:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ProtocolProbe:
    def __init__(self, audit: AuditLog, timeout_seconds: float) -> None:
        self.audit = audit
        self.timeout_seconds = timeout_seconds

    async def probe(self, server_id: str, client: Any, tools: Mapping[str, Any]) -> tuple[ProtocolState, dict[str, str] | None]:
        """A pending child's settled state and, when it is compliant, its config-source groups. Never raises."""
        state, groups = await self._describe(server_id, client, tools)
        if state.state == COMPLIANT:  # a failed probe was audited with its detail
            self.audit.write("child.protocol.accepted", server_id=server_id, state=state.state, protocol=state.protocol,
                             tool_count=len(tools), manifest=True)
        return state, groups

    def audit_first(self, server_id: str, state: ProtocolState, tool_count: int) -> None:
        """Audit a state settled at connect: a child without `baton_describe`, rejected or routed as legacy."""
        if state.state == REJECTED:
            self.audit.write("child.protocol.rejected", level=logging.WARNING, server_id=server_id, reason=state.reason)
        elif state.state == LEGACY:
            self.audit.write("child.protocol.accepted", server_id=server_id, state=state.state, protocol=None,
                             tool_count=tool_count, manifest=False)

    async def _describe(self, server_id: str, client: Any, tools: Mapping[str, Any]) -> tuple[ProtocolState, dict[str, str] | None]:
        try:
            describe = await asyncio.wait_for(client.call_tool(DESCRIBE_TOOL, {}), self.timeout_seconds)
            health = await asyncio.wait_for(client.call_tool("baton_health", {"check": "config"}), self.timeout_seconds)
        except Exception as exc:  # gone, slow or broken: reject without touching the tool-call path
            return self._rejected(server_id, "describe_failed", describe_exception(exc)[0]), None
        payload = result_payload(describe)
        protocol = payload.get("protocol") if isinstance(payload, dict) else None
        if protocol is not None and not supports_protocol(protocol):
            return self._rejected(server_id, "unsupported_protocol", "protocol"), None
        try:
            manifest = parse_manifest(payload)
        except ManifestError as exc:  # audit the JSON paths only: schema messages can quote the child's values
            paths = "; ".join(part.split(":", 1)[0] for part in exc.detail.split("; "))
            return self._rejected(server_id, exc.reason, paths), None
        problems = check_against_tools(manifest, tools)
        health_payload = result_payload(health)
        if not problems and validate_payload("health", health_payload):
            problems = ["health_failed: invalid baton_health result"]
        if problems:
            return self._rejected(server_id, problems[0].split(":", 1)[0], "; ".join(problems)), None
        state = ProtocolState(COMPLIANT, "ok", manifest.protocol, manifest, manifest_hash(payload))
        return state, dict(health_payload["groups"])

    def _rejected(self, server_id: str, reason: str, detail: str) -> ProtocolState:
        self.audit.write("child.protocol.rejected", level=logging.WARNING, server_id=server_id, reason=reason, detail=detail[:300])
        return ProtocolState(REJECTED, reason)
