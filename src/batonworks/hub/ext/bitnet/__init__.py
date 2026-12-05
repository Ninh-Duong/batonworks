"""Optional local BitNet extension; see docs/bitnet.md."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ....core.audit import AuditLog
from ...admin.api import DashboardExtension
from ...results.full_results import FullResultStore
from ...server import HubRuntime
from .client import BitnetClient
from .condense import BitnetCondenser
from .planner import BitnetPlanAssistant
from .processing import ProcessingFeed
from .setup import BitnetSetup
from .sidecar import Sidecar


@dataclass
class BitnetExtension:
    sidecar: Sidecar
    setup: BitnetSetup

    def dashboard_extension(self) -> DashboardExtension:
        # The setup's status includes the sidecar's state; its route installs while BitNet is on, too.
        return DashboardExtension(name="bitnet", routes=self.setup.routes(), status_fields=self.setup.status_fields)

    async def start(self) -> None:
        await self.sidecar.start()

    async def close(self) -> None:
        await self.setup.close()
        await self.sidecar.stop()


def install_setup(runtime: HubRuntime, *, root: Path, audit: AuditLog | None) -> BitnetSetup:
    """The install state and route only, for a Hub that runs without the BitNet extension."""
    return BitnetSetup(root, runtime.settings.bitnet, audit)


def _allowed_tools(runtime: HubRuntime) -> set[tuple[str, str]]:
    routes = getattr(getattr(runtime, "config", None), "routes", ()) or ()
    return {(r.server_id, r.tool_name) for r in routes if hasattr(r, "server_id") and hasattr(r, "tool_name")}


def install(runtime: HubRuntime, *, root: Path, audit: AuditLog) -> BitnetExtension:
    settings = runtime.settings.bitnet
    processing = ProcessingFeed(_allowed_tools(runtime))
    runtime.processing_observer = processing
    client = BitnetClient(settings.port)
    runtime.plan_assistant = BitnetPlanAssistant(client, timeout=settings.plan_timeout_seconds)
    runtime.condenser = BitnetCondenser(
        client, max_chars=settings.condense_min_chars, timeout=settings.condense_timeout_seconds,
        chunk_chars=settings.condense_chunk_chars,
    )
    runtime.full_results = FullResultStore(
        settings.full_result_max_entries, settings.full_result_ttl_seconds, max_bytes=settings.full_result_max_bytes,
    )
    sidecar = Sidecar(root, settings, audit, log_dir=getattr(runtime, "child_log_dir", None))
    return BitnetExtension(sidecar, BitnetSetup(root, settings, audit, sidecar=sidecar, processing_feed=processing))
