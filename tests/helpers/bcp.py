"""Connect a fake child to a HubRuntime as the protocol would settle it, without a running probe (spec 016).

A default child's ID gets its manifest from `tests/fixtures/manifests/<server-id>.json` (what the real child's
`baton_describe` answers) and is compliant; any other child is routed as an outside server in `legacy` mode.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from batonworks.core.access import Access
from batonworks.core.child_protocol import parse_manifest
from batonworks.hub.children.protocol_probe import COMPLIANT, LEGACY, ProtocolState, manifest_hash

# For a fake child without a manifest: a tool of it that is not `readOnlyHint` is `execute`, which starts off.
EXECUTE_ON = Access({"execute": True})
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "manifests"


def fixture_manifest(server_id: str) -> dict[str, Any] | None:
    path = FIXTURES / f"{server_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def connect(runtime: Any, server_id: str, client: Any, tools: dict[str, Any], manifest: dict[str, Any] | None = None) -> None:
    """Connect the child, give it its settled state and rebuild its routes."""
    runtime.child_connected(server_id, client, tools)
    payload = manifest if manifest is not None else fixture_manifest(server_id)
    runtime.protocol_states[server_id] = ProtocolState(LEGACY) if payload is None else ProtocolState(
        COMPLIANT, "ok", payload["protocol"], parse_manifest(payload), manifest_hash(payload))
    runtime._rebuild_child_routes(server_id)
