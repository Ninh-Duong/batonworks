from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, UTC
from pathlib import Path
from typing import Any, Protocol

from ..core.config import PRIVATE_ROOT
from ..core.security.dpapi import default_protector
from .activity_store import ActivityStoreMixin
from .run_store import RUN_SCHEMA, RunStoreMixin


TERMINAL_STATES = {"completed", "partial", "failed", "interrupted", "cancelled"}

# The `jobs`, `events` and `details` tables hold only what versions before the flow engine wrote. Nothing reads or writes
# them any more; they keep their schema so a store opens unchanged, and `purge_expired` empties them (spec 018).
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



class Protector(Protocol):
    def protect(self, data: bytes) -> bytes: ...
    def unprotect(self, data: bytes) -> bytes: ...


class JobStore(ActivityStoreMixin, RunStoreMixin):
    """SQLite store of runs, their evidence and the activity log, with DPAPI-protected blobs."""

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
        # Calls are now written once they finish; settle rows an older version left running.
        self._connection.execute(
            "UPDATE tool_calls SET state='interrupted', finished_at=started_at WHERE state='running'"
        )
        self._connection.commit()

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def purge_expired(self) -> int:
        now = self._timestamp()
        tool_call_cutoff = (datetime.fromisoformat(now) - self.retention).isoformat()
        with self._lock, self._connection:
            cursor = self._connection.execute("DELETE FROM jobs WHERE expires_at<=?", (now,))
            self._connection.execute("DELETE FROM tool_calls WHERE started_at<?", (tool_call_cutoff,))
            self._purge_runs(now)
            return cursor.rowcount

    def _timestamp(self) -> str:
        return self.clock().astimezone(UTC).isoformat()

    def _expiry(self, timestamp: str) -> str:
        return (datetime.fromisoformat(timestamp) + self.retention).isoformat()

    def _seal(self, value: Any) -> bytes:
        return self.protector.protect(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

