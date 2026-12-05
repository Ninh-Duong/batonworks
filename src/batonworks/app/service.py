from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack, suppress
from pathlib import Path
from typing import Any
from collections.abc import Callable

import uvicorn

from ..core.audit import AuditLog
from ..core.config import HUB_ROOT
from ..core.extensions import ACTIVITY_UI, BITNET, KNOWN_EXTENSIONS, read_launch_extensions, saved_extensions
from ..hub.http import create_http_app
from ..llm.config import load_agent_configs
from ..hub.admin.api import create_dashboard_routes
from ..flow.runner import JobRunner
from .flow_wiring import FlowWiring, build_flow
from ..flow.store import JobStore
from ..ops.preflight import refresh_windows_path
from .bootstrap import load_settings_logged, load_start_inputs
from ..hub.server import HubRuntime, create_mcp_server, enable_core_condenser, plans_snapshot_path, tool_pins_path
from ..hub.service_config import load_service_config, new_admin_token, write_connection_file
from ..core.settings import HttpSettings


async def run_http() -> None:
    """Run the shared service on 127.0.0.1 and the configured port (settings.http.port)."""
    settings = load_settings_logged()
    service_config = load_service_config(port=settings.http.port)
    admin_token = new_admin_token()
    audit = AuditLog(logs=settings.logs, async_writes=True)
    try:
        await asyncio.to_thread(_publish_connection, service_config, admin_token, audit)
        requested = read_launch_extensions(audit=audit) | saved_extensions()
        inputs = load_start_inputs(audit, settings)
        config, playbooks, projects = inputs.config, inputs.playbooks, inputs.projects
        agent_configs = load_agent_configs()
        job_store = _open_job_store(settings.jobs.retention_days)
        runtime = HubRuntime(
            config, audit, settings, playbooks=playbooks, projects=projects,
            client_profiles=inputs.client_profiles, shared_service=True,
            pin_path=tool_pins_path(), plan_path=plans_snapshot_path(),
        )
        try:
            async with AsyncExitStack() as stack:
                await runtime.connect(stack)
                job_runner = JobRunner(
                    store=job_store, runtime=runtime, projects=projects, agents=agent_configs, limits=settings.jobs,
                    condense_min_chars=settings.bitnet.condense_min_chars,
                    condense_timeout_seconds=settings.bitnet.condense_timeout_seconds,
                )
                job_runner.resume_queued_jobs()
                job_runner.watch_pending_approvals()
                hub_root = HUB_ROOT
                extensions = install_extensions(
                    requested, runtime, job_store, audit, job_runner=job_runner, root=hub_root,
                )
                tokens = (service_config.token, admin_token)
                flow = build_flow(runtime, job_store, agent_configs, projects, settings)
                await _serve(runtime, job_runner, extensions, service_config.host, service_config.port, tokens, job_store, flow)
        finally:
            job_store.close()
    finally:
        audit.close()


async def _serve(
    runtime: HubRuntime, job_runner: JobRunner, extensions: dict[str, Any] | Any, host: str, port: int,
    tokens: tuple[str, str], job_store: JobStore, flow: FlowWiring | None = None,
) -> None:
    """`tokens` is (client token, admin token)."""
    ext_map = extensions if isinstance(extensions, dict) else ({ACTIVITY_UI: extensions} if extensions is not None else {})
    shutdown_event = asyncio.Event()
    app = _build_http_app(runtime, job_runner, tokens, host, port, shutdown_event, ext_map, flow)
    if flow is not None:
        await flow.engine.recover()
    installed_names = list(ext_map.keys())
    runtime.audit.write(
        "hub.started",
        servers=list(runtime.config.servers),
        tool_count=len(runtime.public_tools) + len(job_runner.tool_definitions()) + (len(flow.tools.tool_definitions()) if flow else 0),
        transport="streamable-http",
        host=host,
        port=port,
        extensions=installed_names,
    )
    for ext in ext_map.values():
        if hasattr(ext, "start"):
            res = ext.start()
            if asyncio.iscoroutine(res):
                await res
    ui = ext_map.get(ACTIVITY_UI)
    try:
        await _serve_until_stopped(
            app, host, port, shutdown_event, job_store, ui.close_listeners if ui is not None else None,
            drain_seconds=runtime.settings.http.shutdown_drain_seconds,
        )
    finally:
        if flow is not None:
            await flow.engine.close()
        await job_runner.close()
        for ext in ext_map.values():
            if hasattr(ext, "close"):
                res = ext.close()
                if asyncio.iscoroutine(res):
                    await res
        runtime.audit.write("hub.stopped")


def install_extensions(
    requested: frozenset[str],
    runtime: HubRuntime,
    store: JobStore | None = None,
    audit: AuditLog | None = None,
    *,
    job_runner: JobRunner | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Install the extensions requested for this start; the default is none (fast mode)."""
    for name in sorted(requested - KNOWN_EXTENSIONS):
        if audit is not None:
            audit.write("extension.unknown", level=logging.WARNING, extension=name)
    installed: dict[str, Any] = {}
    if ACTIVITY_UI in requested:
        from ..hub.ext.activity_ui import install as install_activity_ui

        installed[ACTIVITY_UI] = install_activity_ui(runtime, store=store, audit=audit)
    hub_root = root or HUB_ROOT
    if BITNET in requested:
        from ..hub.ext.bitnet import install as install_bitnet

        installed[BITNET] = install_bitnet(runtime, job_runner, root=hub_root, audit=audit)
    else:
        # Only BitNet's install state and route, so the desktop app can offer the install; no tool-call hooks.
        from ..hub.ext.bitnet import install_setup
        from ..hub.ext.bitnet.setup import SETUP_EXTENSION

        enable_core_condenser(runtime)
        if job_runner is not None:
            job_runner.condenser = runtime.condenser
        installed[SETUP_EXTENSION] = install_setup(runtime, root=hub_root, audit=audit)
    return installed


def _publish_connection(service_config: Any, admin_token: str, audit: AuditLog) -> None:
    """Tell batonctl and the desktop app where the Hub listens and this run's admin token."""
    try:
        write_connection_file(service_config, admin_token)
    except OSError as exc:
        audit.write("connection_file.failed", level=logging.WARNING, error_type=type(exc).__name__)


def _open_job_store(retention_days: int) -> JobStore:
    """Open the job store and settle work left over from a previous run."""
    job_store = JobStore(retention_days=retention_days)
    job_store.mark_running_interrupted()
    job_store.purge_expired()
    return job_store


def _build_http_app(
    runtime: HubRuntime, job_runner: JobRunner, tokens: tuple[str, str], host: str, port: int,
    shutdown_event: asyncio.Event, extensions: dict[str, Any] | Any = None, flow: FlowWiring | None = None,
):
    ext_map = extensions if isinstance(extensions, dict) else ({ACTIVITY_UI: extensions} if extensions is not None else {})
    server = create_mcp_server(runtime, [job_runner] if flow is None else [job_runner, flow.tools])
    if flow is not None:
        flow.sessions.attach(server)
    ui = ext_map.get(ACTIVITY_UI)
    if ui is not None:
        ui.attach_server(server)
    dashboard_exts = tuple(
        ext.dashboard_extension() for ext in ext_map.values() if hasattr(ext, "dashboard_extension")
    )
    routes = create_dashboard_routes(
        runtime, shutdown_callback=shutdown_event.set,
        extensions=dashboard_exts, job_runner=job_runner,
    )
    token, admin_token = tokens
    middleware = ui.middleware() if ui is not None else ()
    return create_http_app(
        server, token, host=host, port=port, custom_routes=routes,
        middleware=middleware, admin_token=admin_token,
    )


async def _serve_until_stopped(
    app, host: str, port: int, shutdown_event: asyncio.Event, job_store: JobStore,
    close_listeners: Callable[[], None] | None = None,
    drain_seconds: float = HttpSettings().shutdown_drain_seconds,
) -> None:
    server = _create_uvicorn_server(app, host=host, port=port, drain_seconds=drain_seconds)
    shutdown_task = asyncio.create_task(
        _stop_when_requested(server, shutdown_event, close_listeners), name="batonworks-shutdown",
    )
    purge_task = asyncio.create_task(_purge_expired_loop(job_store), name="batonworks-job-purge")
    try:
        await server.serve()
    finally:
        await _cancel(shutdown_task)
        await _cancel(purge_task)


async def _cancel(task: asyncio.Task) -> None:
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


async def _purge_expired_loop(store: JobStore) -> None:
    while True:
        await asyncio.sleep(24 * 60 * 60)
        await asyncio.to_thread(store.purge_expired)


async def _stop_when_requested(
    server: uvicorn.Server, shutdown_event: asyncio.Event, close_listeners: Callable[[], None] | None = None,
) -> None:
    await shutdown_event.wait()
    if close_listeners is not None:
        close_listeners()  # bridge listen streams would otherwise hold the drain open
    server.should_exit = True


def _create_uvicorn_server(
    app, *, host: str, port: int, drain_seconds: float = HttpSettings().shutdown_drain_seconds,
) -> uvicorn.Server:
    return uvicorn.Server(uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
        timeout_graceful_shutdown=drain_seconds,
    ))


def main() -> None:
    # Children find a runtime that preflight installed with winget after this user signed in.
    refresh_windows_path()
    asyncio.run(run_http())


if __name__ == "__main__":
    main()
