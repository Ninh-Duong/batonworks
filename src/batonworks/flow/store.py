from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, UTC
from pathlib import Path
from typing import Any, Protocol

from ..core.config import PRIVATE_ROOT
from ..core.security.dpapi import default_protector
from .activity_store import ActivityStoreMixin
from .run_store import RUN_SCHEMA, RunStoreMixin


JOB_STATES = {
    "queued", "awaiting_input", "running", "awaiting_approval",
    "completed", "partial", "failed", "interrupted", "cancelled",
}
TERMINAL_STATES = {"completed", "partial", "failed", "interrupted", "cancelled"}
TRANSITIONS = {
    "queued": {"running", "awaiting_input", "cancelled", "failed"},
    "awaiting_input": {"queued", "running", "cancelled", "failed"},
    "running": {"awaiting_input", "awaiting_approval", "completed", "partial", "failed", "interrupted", "cancelled"},
    "awaiting_approval": {"running", "partial", "failed", "cancelled"},
    "completed": set(), "partial": set(), "failed": set(), "interrupted": set(), "cancelled": set(),
}


_SCHEMA = """
    CREATE TABLE IF NOT EXISTS jobs (
        job_id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        state TEXT NOT NULL,
        request_blob BLOB,
        summary_blob BLOB,
        expires_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS events (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
        created_at TEXT NOT NULL,
        event TEXT NOT NULL,
        agent TEXT,
        tool TEXT,
        source_id TEXT,
        duration_ms INTEGER,
        from_state TEXT,
        to_state TEXT
    );
    CREATE TABLE IF NOT EXISTS details (
        job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
        source_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        result_blob BLOB NOT NULL,
        PRIMARY KEY (job_id, source_id)
    );
    CREATE TABLE IF NOT EXISTS pending_calls (
        job_id TEXT PRIMARY KEY REFERENCES jobs(job_id) ON DELETE CASCADE,
        tool_name TEXT NOT NULL,
        agent TEXT,
        arguments_blob BLOB NOT NULL,
        code_hash TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        approved INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS tool_calls (
        call_id INTEGER PRIMARY KEY AUTOINCREMENT,
        server_id TEXT NOT NULL,
        tool TEXT NOT NULL,
        client TEXT NOT NULL,
        agent_role TEXT,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        duration_ms INTEGER,
        state TEXT NOT NULL CHECK (state IN ('running', 'succeeded', 'failed', 'interrupted')),
        error_type TEXT
    );
    CREATE INDEX IF NOT EXISTS jobs_updated_idx ON jobs(updated_at DESC);
    CREATE INDEX IF NOT EXISTS jobs_state_idx ON jobs(state);
    CREATE INDEX IF NOT EXISTS jobs_created_idx ON jobs(created_at);
    CREATE INDEX IF NOT EXISTS jobs_expires_idx ON jobs(expires_at);
    CREATE INDEX IF NOT EXISTS events_job_idx ON events(job_id, event_id);
    CREATE INDEX IF NOT EXISTS details_expiry_idx ON details(expires_at);
    CREATE INDEX IF NOT EXISTS tool_calls_started_idx ON tool_calls(started_at DESC);
    CREATE INDEX IF NOT EXISTS tool_calls_child_idx ON tool_calls(server_id, started_at DESC);
"""

# ponytail: a fixed 60 s, not a setting: it only bounds how long decrypted evidence stays in memory after a client paged it.
_DETAIL_CACHE_SECONDS = 60.0
_APPROVAL_EXPIRED_SUMMARY = (
    "The approval window ended before the pending write was approved; the write was not run "
    "and the investigation did not resume."
)
_APPROVAL_REJECTED_SUMMARY = (
    "The pending write was rejected by the operator; the write was not run."
)


class Protector(Protocol):
    def protect(self, data: bytes) -> bytes: ...
    def unprotect(self, data: bytes) -> bytes: ...


class JobStore(ActivityStoreMixin, RunStoreMixin):
    """SQLite metadata with DPAPI-protected request, summary and tool-result blobs."""

    def __init__(
        self,
        path: str | Path = PRIVATE_ROOT / "jobs.sqlite3",
        *,
        protector: Protector | None = None,
        clock=lambda: datetime.now(UTC),
        retention_days: int = 30,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.protector = protector or default_protector(self.path.parent / "job_store.key")
        self.clock = clock
        self.retention = timedelta(days=retention_days)
        self._lock = threading.RLock()
        # The last decrypted detail blob: (job_id, source_id), its sealed bytes, its text. Paging a long result
        # would otherwise decrypt all of it again for every page. The plaintext stays only `_DETAIL_CACHE_SECONDS`
        # (a timer drops it), and a purge, an approval expiry or `close` drops it at once.
        self._detail_cache: tuple[tuple[str, str], bytes, str] | None = None
        self._detail_timer: threading.Timer | None = None
        self._connection = sqlite3.connect(self.path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        # WAL with NORMAL stays consistent after a crash; only the last commits can be lost on power failure.
        self._connection.execute("PRAGMA synchronous=NORMAL")
        self._connection.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    @property
    def encryption_available(self) -> bool:
        """False when the protector cannot encrypt on this platform (DPAPI off Windows); jobs are then refused."""
        return getattr(self.protector, "available", True) is not False

    def _migrate(self) -> None:
        self._connection.executescript(_SCHEMA)
        self._connection.executescript(RUN_SCHEMA)
        event_columns = {row["name"] for row in self._connection.execute("PRAGMA table_info(events)")}
        if "source_id" not in event_columns:
            self._connection.execute("ALTER TABLE events ADD COLUMN source_id TEXT")
        pending_columns = {row["name"] for row in self._connection.execute("PRAGMA table_info(pending_calls)")}
        if "agent" not in pending_columns:
            self._connection.execute("ALTER TABLE pending_calls ADD COLUMN agent TEXT")
        # Calls are now written once they finish; settle rows an older version left running.
        self._connection.execute(
            "UPDATE tool_calls SET state='interrupted', finished_at=started_at WHERE state='running'"
        )
        self._connection.commit()

    def close(self) -> None:
        with self._lock:
            self._set_detail_cache(None)
            self._connection.close()

    def create_job(
        self,
        *,
        project: str,
        question: str,
        env: str | None = None,
        issue_key: str | None = None,
        rcid: str | None = None,
        state: str = "queued",
        since: str | None = None,
        until: str | None = None,
    ) -> str:
        if state not in {"queued", "awaiting_input"}:
            raise ValueError("A new job must start queued or awaiting_input")
        now = self._timestamp()
        job_id = uuid.uuid4().hex
        request = {
            "project": project, "question": question, "env": env,
            "issue_key": issue_key, "rcid": rcid, "since": since, "until": until,
        }
        with self._lock, self._connection:
            self._connection.execute(
                "INSERT INTO jobs(job_id,created_at,updated_at,state,request_blob,expires_at) VALUES(?,?,?,?,?,?)",
                (job_id, now, now, state, self._seal(request), self._expiry(now)),
            )
            self._insert_event(job_id, "job.created", None, None, None, None, state)
        return job_id

    def get_request(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute("SELECT request_blob FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["request_blob"] is None:
                raise KeyError("Job request details have expired")
            return json.loads(self.protector.unprotect(row["request_blob"]).decode("utf-8"))

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute(
                "SELECT job_id,created_at,updated_at,state,summary_blob FROM jobs WHERE job_id=?", (job_id,)
            ).fetchone()
            if row is None:
                raise KeyError(job_id)
            return self._job_row(row)

    def list_jobs(self, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("Job list page must use limit 1..500 and non-negative offset")
        with self._lock:
            rows = self._connection.execute(
                "SELECT job_id,created_at,updated_at,state,summary_blob FROM jobs ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
            return [self._job_row(row) for row in rows]

    def list_job_ids_by_state(self, state: str) -> list[str]:
        if state not in JOB_STATES:
            raise ValueError("Unknown job state")
        with self._lock:
            rows = self._connection.execute(
                "SELECT job_id FROM jobs WHERE state=? ORDER BY created_at", (state,),
            ).fetchall()
            return [row["job_id"] for row in rows]

    def count_jobs_by_state(self, state: str) -> int:
        if state not in JOB_STATES:
            raise ValueError("Unknown job state")
        with self._lock:
            return self._connection.execute("SELECT COUNT(*) FROM jobs WHERE state=?", (state,)).fetchone()[0]

    def save_summary(self, job_id: str, summary: str) -> None:
        now = self._timestamp()
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "UPDATE jobs SET summary_blob=?,updated_at=? WHERE job_id=?",
                (self.protector.protect(summary.encode("utf-8")), now, job_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(job_id)

    def update_request(self, job_id: str, **changes: Any) -> None:
        request = self.get_request(job_id)
        request.update(changes)
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "UPDATE jobs SET request_blob=?,updated_at=? WHERE job_id=?",
                (self._seal(request), self._timestamp(), job_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(job_id)

    def save_encrypted_result(self, job_id: str, source_id: str, result: Any) -> None:
        now = self._timestamp()
        body = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with self._lock, self._connection:
            if self._connection.execute("SELECT 1 FROM jobs WHERE job_id=?", (job_id,)).fetchone() is None:
                raise KeyError(job_id)
            self._connection.execute(
                "INSERT OR REPLACE INTO details(job_id,source_id,created_at,expires_at,result_blob) VALUES(?,?,?,?,?)",
                (job_id, source_id, now, self._expiry(now), self.protector.protect(body)),
            )

    def get_detail_page(self, job_id: str, source_id: str, *, offset: int, limit: int) -> dict[str, Any]:
        if offset < 0 or not 1 <= limit <= 10000:
            raise ValueError("Detail page must use a non-negative offset and limit 1..10000")
        with self._lock:
            row = self._connection.execute(
                "SELECT result_blob FROM details WHERE job_id=? AND source_id=? AND expires_at>?",
                (job_id, source_id, self._timestamp()),
            ).fetchone()
            if row is None:
                raise KeyError(source_id)
            text = self._detail_text((job_id, source_id), row["result_blob"])
            end = min(len(text), offset + limit)
            return {
                "source_id": source_id, "offset": offset, "limit": limit,
                "content": text[offset:end], "next_offset": end if end < len(text) else None,
            }

    def _detail_text(self, key: tuple[str, str], blob: bytes) -> str:
        """The decrypted text of a detail blob; the last one is kept, and a replaced blob is never served stale."""
        cached = self._detail_cache
        if cached is not None and cached[0] == key and cached[1] == blob:
            return cached[2]
        text = self.protector.unprotect(blob).decode("utf-8")
        self._set_detail_cache((key, blob, text))
        return text

    def _set_detail_cache(self, entry: tuple[tuple[str, str], bytes, str] | None) -> None:
        """Keep `entry` for `_DETAIL_CACHE_SECONDS`, or drop the cache when it is None."""
        if self._detail_timer is not None:
            self._detail_timer.cancel()
            self._detail_timer = None
        self._detail_cache = entry
        if entry is not None:
            self._detail_timer = threading.Timer(_DETAIL_CACHE_SECONDS, self._expire_detail_cache, (entry,))
            self._detail_timer.daemon = True
            self._detail_timer.start()

    def _expire_detail_cache(self, entry: tuple[tuple[str, str], bytes, str]) -> None:
        with self._lock:
            if self._detail_cache is entry:
                self._set_detail_cache(None)

    def append_event(
        self,
        job_id: str,
        event: str,
        *,
        agent: str | None = None,
        tool: str | None = None,
        source_id: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        with self._lock, self._connection:
            if self._connection.execute("SELECT 1 FROM jobs WHERE job_id=?", (job_id,)).fetchone() is None:
                raise KeyError(job_id)
            self._insert_event(job_id, event, agent, tool, duration_ms, None, None, source_id)

    def list_evidence_refs(self, job_id: str, *, agent: str | None = None) -> list[dict[str, Any]]:
        """Every evidence (source) ID recorded for the job, optionally for one agent, in first-seen order."""
        where, params = "job_id=? AND source_id IS NOT NULL", [job_id]
        if agent is not None:
            where, params = f"{where} AND agent=?", [job_id, agent]
        with self._lock:
            rows = self._connection.execute(
                f"SELECT source_id,tool,agent,MIN(event_id) AS first_event FROM events WHERE {where} "
                "GROUP BY source_id ORDER BY first_event",
                params,
            ).fetchall()
            return [{"source_id": row["source_id"], "tool": row["tool"], "agent": row["agent"]} for row in rows]

    def list_events(self, job_id: str, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("Event page must use limit 1..500 and non-negative offset")
        with self._lock:
            rows = self._connection.execute(
                "SELECT created_at,event,agent,tool,source_id,duration_ms,from_state,to_state FROM events "
                "WHERE job_id=? ORDER BY event_id LIMIT ? OFFSET ?",
                (job_id, limit, offset),
            ).fetchall()
            return [dict(row) for row in rows]

    def transition_job(
        self,
        job_id: str,
        state: str,
        *,
        event: str,
        agent: str | None = None,
        tool: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        if state not in JOB_STATES:
            raise ValueError("Unknown job state")
        now = self._timestamp()
        with self._lock, self._connection:
            row = self._connection.execute("SELECT state FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            previous = row["state"]
            if state not in TRANSITIONS[previous]:
                raise ValueError(f"Invalid job state transition: {previous} -> {state}")
            self._connection.execute("UPDATE jobs SET state=?,updated_at=? WHERE job_id=?", (state, now, job_id))
            self._insert_event(job_id, event, agent, tool, duration_ms, previous, state)
            if state in TERMINAL_STATES:
                self._connection.execute("DELETE FROM pending_calls WHERE job_id=?", (job_id,))

    def create_pending_call(
        self,
        job_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        ttl: timedelta = timedelta(minutes=10),
        agent: str | None = None,
    ) -> None:
        now = self._timestamp()
        expires_at = (datetime.fromisoformat(now) + ttl).isoformat()
        if ttl <= timedelta(0):
            raise ValueError("Approval lifetime must be positive")
        with self._lock, self._connection:
            row = self._connection.execute("SELECT state FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["state"] != "running":
                raise ValueError("An approval call can be created only for a running job")
            self._connection.execute(
                "INSERT INTO pending_calls(job_id,tool_name,agent,arguments_blob,code_hash,expires_at) VALUES(?,?,?,?,?,?)",
                # ponytail: the code_hash column is kept (written empty) to avoid a schema migration.
                (job_id, tool_name, agent, self._seal(arguments), "", expires_at),
            )
            self._connection.execute(
                "UPDATE jobs SET state='awaiting_approval',updated_at=? WHERE job_id=?", (now, job_id)
            )
            self._insert_event(job_id, "job.awaiting_approval", agent, tool_name, None, "running", "awaiting_approval")

    def get_pending_call(self, job_id: str, *, include_arguments: bool = False) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT tool_name,agent,expires_at,arguments_blob FROM pending_calls WHERE job_id=?", (job_id,)
            ).fetchone()
            if row is None:
                return None
            result: dict[str, Any] = {
                "tool_name": row["tool_name"], "agent": row["agent"], "expires_at": row["expires_at"],
            }
            if include_arguments:
                result["arguments"] = json.loads(self.protector.unprotect(row["arguments_blob"]).decode("utf-8"))
            return result

    def list_pending_calls(self) -> list[dict[str, Any]]:
        """Return unapproved pending writes with parameter names only (never raw values)."""
        now = self._timestamp()
        with self._lock:
            rows = self._connection.execute(
                "SELECT p.job_id,p.tool_name,p.agent,p.expires_at,p.arguments_blob "
                "FROM pending_calls p JOIN jobs j ON j.job_id=p.job_id "
                "WHERE j.state='awaiting_approval' AND p.approved=0 AND p.expires_at>? "
                "ORDER BY p.expires_at",
                (now,),
            ).fetchall()
            items: list[dict[str, Any]] = []
            for row in rows:
                keys: list[str] = []
                try:
                    args = json.loads(self.protector.unprotect(row["arguments_blob"]).decode("utf-8"))
                    if isinstance(args, dict):
                        keys = sorted(str(key) for key in args)
                except (OSError, ValueError):
                    keys = []
                items.append({
                    "job_id": row["job_id"], "tool_name": row["tool_name"],
                    "agent": row["agent"], "expires_at": row["expires_at"], "argument_keys": keys,
                })
            return items

    def approve_pending_call(self, job_id: str) -> bool:
        """Approve a pending write (admin channel only); False when it is missing, expired, or already approved."""
        now = self._timestamp()
        with self._lock, self._connection:
            row = self._connection.execute(
                "SELECT expires_at,approved,tool_name FROM pending_calls WHERE job_id=?", (job_id,)
            ).fetchone()
            if row is None or row["approved"] or row["expires_at"] <= now:
                return False
            job = self._connection.execute("SELECT state FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if job is None or job["state"] != "awaiting_approval":
                return False
            self._connection.execute("UPDATE pending_calls SET approved=1 WHERE job_id=?", (job_id,))
            self._connection.execute(
                "UPDATE jobs SET state='running',updated_at=? WHERE job_id=?", (now, job_id)
            )
            self._insert_event(job_id, "job.approved", None, row["tool_name"], None, "awaiting_approval", "running")
            return True

    def expire_pending_call(self, job_id: str) -> bool:
        """Drop a pending write nobody approved and let the job continue; False when it was approved or is gone."""
        with self._lock, self._connection:
            row = self._connection.execute(
                "SELECT agent,tool_name,approved FROM pending_calls WHERE job_id=?", (job_id,)
            ).fetchone()
            if row is None or row["approved"]:
                return False
            self._connection.execute("DELETE FROM pending_calls WHERE job_id=?", (job_id,))
            job = self._connection.execute("SELECT state FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if job is not None and job["state"] == "awaiting_approval":
                self._connection.execute(
                    "UPDATE jobs SET state='running',updated_at=? WHERE job_id=?", (self._timestamp(), job_id)
                )
                self._insert_event(
                    job_id, "approval.expired", row["agent"], row["tool_name"], None, "awaiting_approval", "running",
                )
            return True

    def reject_pending_call(self, job_id: str) -> bool:
        """Reject a pending write from the admin channel and settle the job to partial."""
        now = self._timestamp()
        with self._lock, self._connection:
            row = self._connection.execute(
                "SELECT tool_name,agent,approved FROM pending_calls WHERE job_id=?", (job_id,)
            ).fetchone()
            job = self._connection.execute("SELECT state,summary_blob FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None or row["approved"] or job is None or job["state"] != "awaiting_approval":
                return False
            summary = job["summary_blob"] or self.protector.protect(_APPROVAL_REJECTED_SUMMARY.encode("utf-8"))
            self._connection.execute("DELETE FROM pending_calls WHERE job_id=?", (job_id,))
            self._connection.execute(
                "UPDATE jobs SET state='partial',summary_blob=?,updated_at=? WHERE job_id=?",
                (summary, now, job_id),
            )
            self._insert_event(
                job_id, "approval.rejected", row["agent"], row["tool_name"], None, "awaiting_approval", "partial",
            )
            return True

    def consume_approved_call(self, job_id: str) -> tuple[str, dict[str, Any]]:
        with self._lock, self._connection:
            row = self._connection.execute(
                "SELECT tool_name,arguments_blob,approved FROM pending_calls WHERE job_id=?", (job_id,)
            ).fetchone()
            if row is None or not row["approved"]:
                raise KeyError("No approved pending call")
            self._connection.execute("DELETE FROM pending_calls WHERE job_id=?", (job_id,))
            args = json.loads(self.protector.unprotect(row["arguments_blob"]).decode("utf-8"))
            return row["tool_name"], args

    def mark_running_interrupted(self) -> int:
        now = self._timestamp()
        with self._lock, self._connection:
            rows = self._connection.execute("SELECT job_id FROM jobs WHERE state='running'").fetchall()
            for row in rows:
                self._connection.execute(
                    "UPDATE jobs SET state='interrupted',updated_at=? WHERE job_id=?", (now, row["job_id"])
                )
                self._insert_event(row["job_id"], "job.interrupted", None, None, None, "running", "interrupted")
            return len(rows)

    def expire_awaiting_approval(self, window: timedelta, *, job_id: str | None = None) -> list[str]:
        """Settle jobs still awaiting approval after `window` from creation.

        Each becomes `partial` with event `approval.expired`; its pending call is deleted and a
        summary is written when it has none. Returns the settled job IDs.
        """
        now = self._timestamp()
        cutoff = datetime.fromisoformat(now) - window
        with self._lock, self._connection:
            rows = self._connection.execute(
                "SELECT job_id,created_at,summary_blob FROM jobs WHERE state='awaiting_approval'"
            ).fetchall()
            expired = [
                row for row in rows
                if job_id in (None, row["job_id"]) and datetime.fromisoformat(row["created_at"]) <= cutoff
            ]
            for row in expired:
                self._expire_approval_row(row, now)
            if expired:
                self._set_detail_cache(None)
            return [row["job_id"] for row in expired]

    def _expire_approval_row(self, row: sqlite3.Row, now: str) -> None:
        summary = row["summary_blob"] or self.protector.protect(_APPROVAL_EXPIRED_SUMMARY.encode("utf-8"))
        self._connection.execute(
            "UPDATE jobs SET state='partial',summary_blob=?,updated_at=? WHERE job_id=?", (summary, now, row["job_id"]),
        )
        self._connection.execute("DELETE FROM pending_calls WHERE job_id=?", (row["job_id"],))
        self._insert_event(row["job_id"], "approval.expired", None, None, None, "awaiting_approval", "partial")

    def purge_expired(self) -> int:
        now = self._timestamp()
        tool_call_cutoff = (datetime.fromisoformat(now) - self.retention).isoformat()
        with self._lock, self._connection:
            cursor = self._connection.execute("DELETE FROM jobs WHERE expires_at<=?", (now,))
            self._connection.execute("DELETE FROM tool_calls WHERE started_at<?", (tool_call_cutoff,))
            self._purge_runs(now)
            self._set_detail_cache(None)
            return cursor.rowcount


    def _insert_event(
        self, job_id: str, event: str, agent: str | None, tool: str | None,
        duration_ms: int | None, from_state: str | None, to_state: str | None,
        source_id: str | None = None,
    ) -> None:
        self._connection.execute(
            "INSERT INTO events(job_id,created_at,event,agent,tool,duration_ms,from_state,to_state,source_id) VALUES(?,?,?,?,?,?,?,?,?)",
            (job_id, self._timestamp(), event, agent, tool, duration_ms, from_state, to_state, source_id),
        )

    def _job_row(self, row: sqlite3.Row) -> dict[str, Any]:
        """One job's metadata; a summary that cannot be decrypted is reported as unavailable, not raised."""
        summary, unavailable = None, False
        if row["summary_blob"]:
            try:
                summary = self.protector.unprotect(row["summary_blob"]).decode("utf-8")
            except (OSError, ValueError):  # DPAPI failure, foreign blob, or invalid UTF-8
                unavailable = True
        return {
            "job_id": row["job_id"], "created_at": row["created_at"], "updated_at": row["updated_at"],
            "state": row["state"], "summary": summary, "summary_unavailable": unavailable,
        }

    def _timestamp(self) -> str:
        return self.clock().astimezone(UTC).isoformat()

    def _expiry(self, timestamp: str) -> str:
        return (datetime.fromisoformat(timestamp) + self.retention).isoformat()

    def _seal(self, value: Any) -> bytes:
        return self.protector.protect(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

