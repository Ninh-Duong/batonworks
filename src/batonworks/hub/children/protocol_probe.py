"""Whether a connected child follows the Batonworks Child Protocol, and what its manifest declares (docs/child-protocol.md).

A child follows the protocol when it lists `baton_describe`. (The `capabilities.experimental` marker is optional: MCP's
2026-07-28 discover handshake does not carry it to the client.) At connect the child gets a first state at once:
`pending` (probe to run), `legacy` (no `baton_describe`, allowed in `children.protocolMode` `legacy`) or `rejected`. The probe then runs in the background, off the tool-call path: it calls `baton_describe` and
`baton_health` (`check: "config"`) under a timeout, validates both, and checks the manifest against the listed tools.
A legacy child gets the manifest kept in `contracts/<server-id>/manifest.json`, when there is one. The probe never
raises; only reason codes and names are audited, never values.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ...core.audit import AuditLog, describe_exception
from ...core.child_protocol import (Manifest, ManifestError, check_against_tools, parse_manifest,
                                    result_payload, supports_protocol, validate_payload)

PENDING, COMPLIANT, LEGACY, REJECTED = "pending", "compliant", "legacy", "rejected"
LEGACY_MANIFEST = "manifest.json"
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
    def __init__(self, audit: AuditLog, timeout_seconds: float, contracts_root: Path, mode: str) -> None:
        self.audit = audit
        self.timeout_seconds = timeout_seconds
        self.contracts_root = contracts_root
        self.mode = mode

    async def probe(self, server_id: str, client: Any, tools: Mapping[str, Any],
                    first: ProtocolState) -> tuple[ProtocolState, dict[str, str] | None]:
        """The settled state and, for a compliant child, its config-source groups. Never raises."""
        state, groups = first, None
        if first.state == LEGACY and first.manifest is None and first.reason != "invalid_legacy_manifest":  # not read at connect
            state = await asyncio.to_thread(self.legacy_state, server_id, "ok")
        elif first.state == PENDING:
            state, groups = await self._describe(server_id, client, tools, first)
        if not (first.state == PENDING and state.state == REJECTED):  # a failed probe was audited with its detail
            self._audit(server_id, state, len(tools))
        return state, groups

    def legacy_state(self, server_id: str, reason: str) -> ProtocolState:
        """A legacy child, with its kept manifest when the file exists and is valid."""
        path = self.contracts_root / server_id / LEGACY_MANIFEST
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return ProtocolState(LEGACY, reason, manifest=parse_manifest(payload), manifest_hash=manifest_hash(payload))
        except FileNotFoundError:
            return ProtocolState(LEGACY, reason)
        except (OSError, ValueError, ManifestError) as exc:
            self.audit.write("child.protocol.rejected", level=logging.WARNING, server_id=server_id, reason="invalid_legacy_manifest",
                             error_type=type(exc).__name__)
            return ProtocolState(LEGACY, "invalid_legacy_manifest")

    async def _describe(self, server_id: str, client: Any, tools: Mapping[str, Any],
                        first: ProtocolState) -> tuple[ProtocolState, dict[str, str] | None]:
        try:
            describe = await asyncio.wait_for(client.call_tool(DESCRIBE_TOOL, {}), self.timeout_seconds)
            health = await asyncio.wait_for(client.call_tool("baton_health", {"check": "config"}), self.timeout_seconds)
        except Exception as exc:  # gone, slow or broken: fall back without touching the tool-call path
            return await self._fallback(server_id, first, "describe_failed", describe_exception(exc)[0]), None
        payload = result_payload(describe)
        protocol = payload.get("protocol") if isinstance(payload, dict) else None
        if protocol is not None and not supports_protocol(protocol):
            return await self._fallback(server_id, first, "unsupported_protocol", "protocol"), None
        try:
            manifest = parse_manifest(payload)
        except ManifestError as exc:  # audit the JSON paths only: schema messages can quote the child's values
            paths = "; ".join(part.split(":", 1)[0] for part in exc.detail.split("; "))
            return await self._fallback(server_id, first, exc.reason, paths), None
        problems = check_against_tools(manifest, tools)
        health_payload = result_payload(health)
        if not problems and validate_payload("health", health_payload):
            problems = ["health_failed: invalid baton_health result"]
        if problems:
            return await self._fallback(server_id, first, problems[0].split(":", 1)[0], "; ".join(problems)), None
        state = ProtocolState(COMPLIANT, "ok", manifest.protocol, manifest, manifest_hash(payload))
        return state, dict(health_payload["groups"])

    async def _fallback(self, server_id: str, first: ProtocolState, reason: str, detail: str) -> ProtocolState:
        """A failed probe: legacy with the kept manifest when legacy mode allows it, else rejected."""
        self.audit.write("child.protocol.rejected", level=logging.WARNING, server_id=server_id, reason=reason, detail=detail[:300])
        if self.mode == "legacy":
            legacy = await asyncio.to_thread(self.legacy_state, server_id, reason)
            if legacy.manifest is not None:
                return legacy
        return ProtocolState(REJECTED, reason, first.protocol)

    def _audit(self, server_id: str, state: ProtocolState, tool_count: int) -> None:
        if state.state == REJECTED:
            self.audit.write("child.protocol.rejected", level=logging.WARNING, server_id=server_id, reason=state.reason)
            return
        self.audit.write("child.protocol.accepted", server_id=server_id, state=state.state, protocol=state.protocol,
                         tool_count=tool_count, manifest=state.manifest is not None)
