"""Rows an earlier version left in the job store: a legacy job and a pending write.

The store no longer creates them; the legacy job tools only read, cancel and settle jobs, and opening a store retires pending
writes. These helpers write the rows the way the old store did, sealed with the store's own protector, so a test still proves
that legacy rows are read and retired.
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from batonworks.flow.store import JobStore

APPROVAL_TTL = timedelta(minutes=10)  # how long an earlier version let a pending write wait


def _seal(store: JobStore, value: Any) -> bytes:
    return store.protector.protect(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _insert_event(store: JobStore, job_id: str, now: str, event: str, agent: str | None, tool: str | None,
                  from_state: str | None, to_state: str) -> None:
    store._connection.execute(
        "INSERT INTO events(job_id,created_at,event,agent,tool,from_state,to_state) VALUES(?,?,?,?,?,?,?)",
        (job_id, now, event, agent, tool, from_state, to_state),
    )


def insert_legacy_job(
    store: JobStore, *, project: str, question: str, env: str | None = None, state: str = "queued",
) -> str:
    """A job row in `state` (`queued` or `awaiting_input`) with its sealed request and its `job.created` event."""
    if state not in {"queued", "awaiting_input"}:
        raise ValueError("A legacy job starts queued or awaiting_input")
    now = store.clock().astimezone(UTC).isoformat()
    job_id = uuid.uuid4().hex
    request = {"project": project, "question": question, "env": env, "issue_key": None, "rcid": None, "since": None, "until": None}
    with store._lock, store._connection:
        store._connection.execute(
            "INSERT INTO jobs(job_id,created_at,updated_at,state,request_blob,expires_at) VALUES(?,?,?,?,?,?)",
            (job_id, now, now, state, _seal(store, request), (datetime.fromisoformat(now) + store.retention).isoformat()),
        )
        _insert_event(store, job_id, now, "job.created", None, None, None, state)
    return job_id


_PENDING_TABLE = """
    CREATE TABLE IF NOT EXISTS pending_calls (
        job_id TEXT PRIMARY KEY REFERENCES jobs(job_id) ON DELETE CASCADE,
        tool_name TEXT NOT NULL,
        agent TEXT,
        arguments_blob BLOB NOT NULL,
        code_hash TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        approved INTEGER NOT NULL DEFAULT 0
    )
"""


def insert_legacy_pending_call(
    store: JobStore, job_id: str, tool_name: str, arguments: dict[str, Any], *, agent: str | None = None,
) -> None:
    """A pending write for a running job, which then waits for approval for `APPROVAL_TTL` (creates the old table)."""
    now = store.clock().astimezone(UTC).isoformat()
    with store._lock, store._connection:
        store._connection.execute(_PENDING_TABLE)
        store._connection.execute(
            "INSERT INTO pending_calls(job_id,tool_name,agent,arguments_blob,code_hash,expires_at) VALUES(?,?,?,?,?,?)",
            (job_id, tool_name, agent, _seal(store, arguments), "", (datetime.fromisoformat(now) + APPROVAL_TTL).isoformat()),
        )
        store._connection.execute("UPDATE jobs SET state='awaiting_approval',updated_at=? WHERE job_id=?", (now, job_id))
        _insert_event(store, job_id, now, "job.awaiting_approval", agent, tool_name, "running", "awaiting_approval")
