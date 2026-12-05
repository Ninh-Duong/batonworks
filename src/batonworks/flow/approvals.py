"""Approvals for pending writes: the admin decision, the approved call, and the expiry (spec 011 Phase D).

The agents of a run only read, so nothing makes a new pending write any more. The ones that are already waiting (made by an
earlier version) can still be approved or rejected from batonworks Status, and an approved one runs once, exactly as it
was stored. A pending write that nobody decides settles when the job window since its creation has passed.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Protocol

from mcp.types import CallToolResult

from .common import store_call


class ApprovalError(RuntimeError):
    """The approved operation no longer matches what was stored."""


class WriteExecutor(Protocol):
    """Runs one approved write. `app` supplies it, so that `flow` holds no child access and does not know the hub runtime."""

    async def __call__(self, name: str, arguments: dict[str, Any], *, request_id: str, agent_role: str | None) -> CallToolResult: ...


class ApprovalMixin:
    """Methods of `CompatJobs`. Relies on `store`, `execute_write`, `_job_window`, `_tasks` and `_timers`."""

    execute_write: WriteExecutor

    async def list_pending_approvals(self) -> list[dict[str, Any]]:
        """List unapproved pending writes (admin channel only; never exposes raw values)."""
        return await store_call(self.store.list_pending_calls)

    async def resolve_pending_approval(self, job_id: str, *, approve: bool) -> dict[str, Any]:
        """Approve or reject a pending write from the admin-authenticated local channel."""
        action = "approve" if approve else "reject"
        if approve:
            return {"job_id": job_id, "action": action, "applied": await self._approve_pending_call(job_id)}
        return {"job_id": job_id, "action": action, "applied": await store_call(self.store.reject_pending_call, job_id)}

    async def _approve_pending_call(self, job_id: str) -> bool:
        pending = await store_call(self._approve_in_store, job_id)
        if pending is None:
            return False
        self._tasks[job_id] = asyncio.create_task(self._run_approved_write(job_id, pending), name=f"batonworks-approved-write-{job_id}")
        return True

    def _approve_in_store(self, job_id: str) -> dict[str, Any] | None:
        """Approve the pending call; return it, or None when it is missing or its window has passed."""
        pending = self.store.get_pending_call(job_id, include_arguments=True)
        if pending is None:
            return None
        if self.store.expire_awaiting_approval(self._job_window, job_id=job_id):
            return None
        return pending if self.store.approve_pending_call(job_id) else None

    async def _run_approved_write(self, job_id: str, expected: dict[str, Any]) -> None:
        try:
            tool_name, arguments = await store_call(self.store.consume_approved_call, job_id)
            if tool_name != expected["tool_name"] or arguments != expected["arguments"]:
                raise ApprovalError("Approved operation no longer matches its stored request")
            result = await self.execute_write(tool_name, arguments, request_id=f"job:{job_id}", agent_role=expected.get("agent"))
            await store_call(self._finish_approved_write, job_id, expected.get("agent"), tool_name, result)
        except asyncio.CancelledError:
            # The store write runs on a worker thread; shield keeps it going if the task is cancelled again.
            await asyncio.shield(store_call(self._settle_interrupted, job_id))
            raise
        except Exception as exc:
            await store_call(self._fail_approved_write, job_id, expected, exc)
        finally:
            self._tasks.pop(job_id, None)

    def _finish_approved_write(self, job_id: str, agent: str | None, tool_name: str, result: CallToolResult) -> None:
        source_id = "approved-write"
        self.store.append_event(
            job_id, "tool.call.failed" if result.is_error else "tool.call.succeeded",
            agent=agent, tool=tool_name, source_id=source_id,
        )
        self.store.save_encrypted_result(job_id, source_id, result.model_dump(mode="json"))
        outcome = "The approved write returned an error." if result.is_error else "The approved write completed."
        self.store.save_summary(job_id, f"{outcome} The investigation did not resume after the Hub restarted.")
        if self.store.get_job(job_id)["state"] == "running":
            self.store.transition_job(job_id, "partial", event="job.partial")

    def _fail_approved_write(self, job_id: str, expected: dict[str, Any], exc: Exception) -> None:
        self.store.append_event(job_id, "approved_write.failed", agent=expected.get("agent"), tool=expected.get("tool_name"))
        if self.store.get_job(job_id)["state"] == "running":
            self.store.save_summary(job_id, f"{type(exc).__name__}: approved write could not be completed.")
            self.store.transition_job(job_id, "partial", event="job.partial")

    def _settle_interrupted(self, job_id: str) -> None:
        """Mark a running job interrupted after its task was cancelled (shutdown)."""
        try:
            if self.store.get_job(job_id)["state"] == "running":
                self.store.transition_job(job_id, "interrupted", event="job.interrupted")
        except (KeyError, ValueError):
            pass

    def watch_pending_approvals(self) -> int:
        """At service start, settle expired approvals and time out the younger ones.

        Returns how many still wait.
        """
        self.store.expire_awaiting_approval(self._job_window)
        waiting = self.store.list_job_ids_by_state("awaiting_approval")
        now = self.store.clock()
        for job_id in waiting:
            created = datetime.fromisoformat(self.store.get_job(job_id)["created_at"])
            delay = max(0.0, (created + self._job_window - now).total_seconds()) + _EXPIRY_MARGIN_SECONDS
            timer = asyncio.create_task(self._expire_approval_later(job_id, delay), name=f"batonworks-approval-{job_id}")
            self._timers.add(timer)
            timer.add_done_callback(self._timers.discard)
        return len(waiting)

    async def _expire_approval_later(self, job_id: str, delay: float) -> None:
        await asyncio.sleep(delay)
        await store_call(self.store.expire_awaiting_approval, self._job_window, job_id=job_id)


_EXPIRY_MARGIN_SECONDS = 0.25
