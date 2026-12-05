"""The stdio entry point: one Hub for one client process, over standard input and output.

Started by the `batonworks` command and by `python -m batonworks`. The shared service (`service.py`) is the other entry.
"""
from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack

from mcp.server.stdio import stdio_server

from ..core.audit import AuditLog
from ..hub.instructions import repo_relative
from ..hub.server import HubRuntime, create_mcp_server, plans_snapshot_path, tool_pins_path
from .bootstrap import load_start_inputs


async def serve() -> None:
    audit = AuditLog(async_writes=True)
    try:
        inputs = load_start_inputs(audit)
        runtime = HubRuntime(
            inputs.config, audit, inputs.settings, playbooks=inputs.playbooks, projects=inputs.projects,
            client_profiles=inputs.client_profiles, shared_service=False,
            pin_path=tool_pins_path(), plan_path=plans_snapshot_path(),
        )
        async with AsyncExitStack() as stack:
            await runtime.connect(stack)
            runtime.enable_core_condenser()
            server = create_mcp_server(runtime)
            audit.write(
                "hub.started",
                config=repo_relative(inputs.config.config_path),
                servers=list(inputs.config.servers),
                tool_count=len(runtime.public_tools),
            )
            try:
                async with stdio_server() as (read_stream, write_stream):
                    await server.run(read_stream, write_stream, server.create_initialization_options())
            finally:
                audit.write("hub.stopped")
    finally:
        audit.close()


def main() -> None:
    asyncio.run(serve())
