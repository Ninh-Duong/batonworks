"""The tables of pipeline runs, added to the encrypted job store (spec 011, research R8, data-model.md).

`RunStoreMixin` gives `JobStore` the run accessors. They are plain synchronous methods like the job ones: the engine
calls them with `asyncio.to_thread`, so the event loop never waits for SQLite. Everything that can hold ticket, code or
log content (the request, workflow, report, question, step input and output, evidence, gate subject) is sealed with the
store's protector. Runs expire with the job retention setting.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import Any

RUN_STATES = ("planning", "running", "awaiting_input", "awaiting_gate", "awaiting_choice", "done", "cancelled")
RUN_TRANSITIONS = {
    "planning": {"running", "awaiting_input", "awaiting_gate", "awaiting_choice", "cancelled"},
    "running": {"awaiting_input", "awaiting_gate", "awaiting_choice", "cancelled"},
    "awaiting_input": {"planning", "running", "awaiting_input", "awaiting_choice", "cancelled"},
    "awaiting_gate": {"running", "awaiting_choice", "cancelled"},
    "awaiting_choice": {"done", "cancelled"},
    "done": set(), "cancelled": set(),
}
STEP_STATES = ("queued", "running", "ok", "failed", "refused", "skipped")
GATES = ("plan", "diff")
GATE_CHANNELS = ("status-app", "cli")  # never an MCP tool: an AI client cannot approve (FR-047)

RUN_SCHEMA = """
    CREATE TABLE IF NOT EXISTS runs (
        run_id TEXT PRIMARY KEY,
        pipeline TEXT NOT NULL,
        job_id TEXT,
        state TEXT NOT NULL,
        request BLOB NOT NULL,
        workflow BLOB,
        project TEXT,
        env TEXT,
        report BLOB,
        question BLOB,
        choices TEXT NOT NULL DEFAULT '[]',
        partial INTEGER NOT NULL DEFAULT 0,
        failed INTEGER NOT NULL DEFAULT 0,
        worktree TEXT,
        pr_link TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS run_steps (
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        step_id TEXT NOT NULL,
        round INTEGER NOT NULL DEFAULT 1,
        agent TEXT NOT NULL,
        state TEXT NOT NULL,
        input_digest TEXT,
        input BLOB,
        output BLOB,
        calls INTEGER NOT NULL DEFAULT 0,
        duration_ms INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (run_id, step_id, round)
    );
    CREATE TABLE IF NOT EXISTS run_evidence (
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        source_id TEXT NOT NULL,
        seq INTEGER NOT NULL,
        agent TEXT NOT NULL,
        tool TEXT NOT NULL,
        summary BLOB NOT NULL,
        result_id TEXT,
        PRIMARY KEY (run_id, source_id)
    );
    CREATE TABLE IF NOT EXISTS run_gates (
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        gate TEXT NOT NULL,
        state TEXT NOT NULL,
        subject_digest TEXT NOT NULL,
        subject BLOB NOT NULL,
        created_at TEXT NOT NULL,
        decided_at TEXT,
        channel TEXT,
        PRIMARY KEY (run_id, gate)
    );
    CREATE INDEX IF NOT EXISTS runs_created_idx ON runs(created_at DESC);
    CREATE INDEX IF NOT EXISTS runs_state_idx ON runs(state);
    CREATE INDEX IF NOT EXISTS runs_expires_idx ON runs(expires_at);
"""


class RunStoreMixin:
    """Methods of `JobStore`: the run accessors. Relies on its connection, lock, clock and protector."""

    def create_run(
        self, pipeline: str, request: str, *, project: str | None = None, env: str | None = None,
        job_id: str | None = None,
    ) -> str:
        now = self._timestamp()
        run_id = f"run_{uuid.uuid4().hex}"
        with self._lock, self._connection:
            self._connection.execute(
                "INSERT INTO runs(run_id,pipeline,job_id,state,request,project,env,created_at,updated_at,expires_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (run_id, pipeline, job_id, "planning", self._seal_text(request), project, env, now, now, self._expiry(now)),
            )
        return run_id

    def get_run(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return self._run_row(row, full=True)

    def list_runs(self, *, state: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if state is not None and state not in RUN_STATES:
            raise ValueError("Unknown run state")
        where, params = ("WHERE state=?", [state]) if state is not None else ("", [])
        with self._lock:
            rows = self._connection.execute(
                f"SELECT * FROM runs {where} ORDER BY created_at DESC, rowid DESC LIMIT ?", (*params, limit),
            ).fetchall()
        return [self._run_row(row, full=False) for row in rows]

    def set_run_state(
        self, run_id: str, state: str, *, choices: list[str] | None = None, partial: bool | None = None,
        failed: bool | None = None, question: dict[str, Any] | None = None,
    ) -> str:
        """Move a run along the state machine and return the state it left. `awaiting_choice` needs the choices to offer."""
        if state not in RUN_STATES:
            raise ValueError("Unknown run state")
        if state == "awaiting_choice" and not choices:
            raise ValueError("awaiting_choice needs the choices to offer")
        with self._lock, self._connection:
            row = self._connection.execute("SELECT state FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            if state not in RUN_TRANSITIONS[row["state"]]:
                raise ValueError(f"A run cannot go from {row['state']} to {state}")
            self._connection.execute(
                "UPDATE runs SET state=?, updated_at=?, choices=COALESCE(?,choices), partial=COALESCE(?,partial), "
                "failed=COALESCE(?,failed), question=? WHERE run_id=?",
                (state, self._timestamp(), json.dumps(choices) if choices is not None else None,
                 None if partial is None else int(partial), None if failed is None else int(failed),
                 self._seal(question) if question is not None else None, run_id),
            )
        return row["state"]

    def set_run_pipeline(self, run_id: str, pipeline: str) -> None:
        """Record the pipeline the Planner chose (a run starts before it is known)."""
        with self._lock, self._connection:
            cursor = self._connection.execute("UPDATE runs SET pipeline=?, updated_at=? WHERE run_id=?",
                                              (pipeline, self._timestamp(), run_id))
            if cursor.rowcount == 0:
                raise KeyError(run_id)

    def save_run_workflow(self, run_id: str, workflow: dict[str, Any]) -> None:
        """Save the Planner's workflow, and its project and environment on the run (they may be answered later)."""
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "UPDATE runs SET workflow=?, project=?, env=?, updated_at=? WHERE run_id=?",
                (self._seal(workflow), workflow.get("project"), workflow.get("env"), self._timestamp(), run_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(run_id)

    def save_run_report(self, run_id: str, report: str) -> None:
        self._update_run(run_id, "report", self._seal_text(report))

    def set_run_worktree(self, run_id: str, path: str | None) -> None:
        """The worktree of a write run, relative to the batonworks folder; None once it is removed."""
        self._update_run(run_id, "worktree", path)

    def set_run_pr_link(self, run_id: str, url: str) -> None:
        """The prefilled pull request link after the branch was pushed."""
        self._update_run(run_id, "pr_link", url)

    def save_step(
        self, run_id: str, step_id: str, *, agent: str, state: str, input_text: str | None = None, output: Any = None,
        round: int = 1, calls: int = 0, duration_ms: int = 0,
    ) -> None:
        if state not in STEP_STATES:
            raise ValueError("Unknown step state")
        digest = hashlib.sha256(input_text.encode("utf-8")).hexdigest() if input_text is not None else None
        with self._lock, self._connection:
            self._connection.execute(
                "INSERT OR REPLACE INTO run_steps(run_id,step_id,round,agent,state,input_digest,input,output,calls,duration_ms) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (run_id, step_id, round, agent, state, digest,
                 self._seal_text(input_text) if input_text is not None else None,
                 self._seal(output) if output is not None else None, calls, duration_ms),
            )

    def list_steps(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM run_steps WHERE run_id=? ORDER BY rowid", (run_id,),
            ).fetchall()
        return [{
            **{key: row[key] for key in ("step_id", "round", "agent", "state", "input_digest", "calls", "duration_ms")},
            "input": self._open_text(row["input"]), "output": self._open(row["output"]),
        } for row in rows]

    def save_evidence(
        self, run_id: str, source_id: str, *, agent: str, tool: str, summary: str, result_id: str | None = None,
    ) -> None:
        with self._lock, self._connection:
            seq = self._connection.execute(
                "SELECT COALESCE(MAX(seq),0)+1 FROM run_evidence WHERE run_id=?", (run_id,),
            ).fetchone()[0]
            self._connection.execute(
                "INSERT OR REPLACE INTO run_evidence(run_id,source_id,seq,agent,tool,summary,result_id) VALUES(?,?,?,?,?,?,?)",
                (run_id, source_id, seq, agent, tool, self._seal_text(summary), result_id),
            )

    def list_evidence(self, run_id: str) -> list[dict[str, Any]]:
        """The evidence of a run in the order it was collected; no content (page it with `get_evidence_page`)."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT source_id,agent,tool,result_id FROM run_evidence WHERE run_id=? ORDER BY seq", (run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_evidence_texts(self, run_id: str, agent: str) -> list[dict[str, str]]:
        """The evidence one reader collected, in order, with its text: what an agent that reads a diff is given."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT source_id,tool,summary FROM run_evidence WHERE run_id=? AND agent=? ORDER BY seq", (run_id, agent),
            ).fetchall()
        return [{"source_id": row["source_id"], "tool": row["tool"], "text": self._open_text(row["summary"]) or ""} for row in rows]

    def get_evidence_page(self, run_id: str, source_id: str, *, offset: int, limit: int) -> dict[str, Any]:
        if offset < 0 or not 1 <= limit <= 10000:
            raise ValueError("Evidence page must use a non-negative offset and limit 1..10000")
        with self._lock:
            row = self._connection.execute(
                "SELECT summary FROM run_evidence WHERE run_id=? AND source_id=?", (run_id, source_id),
            ).fetchone()
        if row is None:
            raise KeyError(source_id)
        text = self._open_text(row["summary"]) or ""
        end = min(len(text), offset + limit)
        return {"source_id": source_id, "offset": offset, "limit": limit, "content": text[offset:end],
                "next_offset": end if end < len(text) else None}

    # --- gates ----------------------------------------------------------------------------------------------

    def create_gate(self, run_id: str, gate: str, subject: str) -> str:
        """Open (or reopen with a new subject) a gate and return the digest of what the user is shown."""
        if gate not in GATES:
            raise ValueError("A gate is plan or diff")
        digest = hashlib.sha256(subject.encode("utf-8")).hexdigest()
        with self._lock, self._connection:
            self._connection.execute(
                "INSERT OR REPLACE INTO run_gates(run_id,gate,state,subject_digest,subject,created_at) VALUES(?,?,?,?,?,?)",
                (run_id, gate, "pending", digest, self._seal_text(subject), self._timestamp()),
            )
        return digest

    def get_gate(self, run_id: str, gate: str) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute("SELECT * FROM run_gates WHERE run_id=? AND gate=?", (run_id, gate)).fetchone()
        if row is None:
            raise KeyError(gate)
        return self._gate_row(row, with_subject=True)

    def list_pending_gates(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM run_gates WHERE state='pending' ORDER BY created_at, rowid",
            ).fetchall()
        return [self._gate_row(row, with_subject=False) for row in rows]

    def decide_gate(self, run_id: str, gate: str, action: str, digest: str, *, channel: str) -> str:
        """Approve or reject a pending gate; valid only for the digest that was shown, and only from the Status app or CLI."""
        if action not in ("approve", "reject"):
            raise ValueError("The action is approve or reject")
        if channel not in GATE_CHANNELS:
            raise ValueError(f"A gate is decided only through its channel: {' or '.join(GATE_CHANNELS)}")
        with self._lock, self._connection:
            row = self._connection.execute("SELECT * FROM run_gates WHERE run_id=? AND gate=?", (run_id, gate)).fetchone()
            if row is None:
                raise KeyError(gate)
            if row["state"] != "pending":
                raise ValueError(f"The {gate} gate was already {row['state']}")
            if row["subject_digest"] != digest:
                raise ValueError("The digest is not the one of the pending subject: ask for the current one")
            state = "approved" if action == "approve" else "rejected"
            self._connection.execute(
                "UPDATE run_gates SET state=?, decided_at=?, channel=? WHERE run_id=? AND gate=?",
                (state, self._timestamp(), channel, run_id, gate),
            )
        return state

    def expire_gates(self, window: timedelta) -> list[tuple[str, str]]:
        """Mark every pending gate older than `window` expired; returns their (run_id, gate)."""
        cutoff = (datetime.fromisoformat(self._timestamp()) - window).isoformat()
        with self._lock, self._connection:
            rows = self._connection.execute(
                "SELECT run_id,gate FROM run_gates WHERE state='pending' AND created_at<=?", (cutoff,),
            ).fetchall()
            self._connection.execute(
                "UPDATE run_gates SET state='expired', decided_at=? WHERE state='pending' AND created_at<=?",
                (self._timestamp(), cutoff),
            )
        return [(row["run_id"], row["gate"]) for row in rows]

    # --- helpers --------------------------------------------------------------------------------------------

    def _purge_runs(self, now: str) -> int:
        return self._connection.execute("DELETE FROM runs WHERE expires_at<=?", (now,)).rowcount

    def _update_run(self, run_id: str, column: str, value: bytes | str | None) -> None:
        with self._lock, self._connection:
            cursor = self._connection.execute(
                f"UPDATE runs SET {column}=?, updated_at=? WHERE run_id=?", (value, self._timestamp(), run_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(run_id)

    def _run_row(self, row: sqlite3.Row, *, full: bool) -> dict[str, Any]:
        run = {
            "run_id": row["run_id"], "pipeline": row["pipeline"], "job_id": row["job_id"], "state": row["state"],
            "project": row["project"], "env": row["env"], "choices": json.loads(row["choices"]),
            "partial": bool(row["partial"]), "failed": bool(row["failed"]), "worktree": row["worktree"],
            "pr_link": row["pr_link"], "created_at": row["created_at"], "updated_at": row["updated_at"],
        }
        if full:
            run.update(request=self._open_text(row["request"]), workflow=self._open(row["workflow"]),
                       report=self._open_text(row["report"]), question=self._open(row["question"]))
        return run

    def _gate_row(self, row: sqlite3.Row, *, with_subject: bool) -> dict[str, Any]:
        gate = {key: row[key] for key in ("run_id", "gate", "state", "subject_digest", "created_at", "decided_at", "channel")}
        if with_subject:
            gate["subject"] = self._open_text(row["subject"])
        return gate

    def _seal_text(self, text: str) -> bytes:
        return self.protector.protect(text.encode("utf-8"))

    def _open_text(self, blob: bytes | None) -> str | None:
        return None if blob is None else self.protector.unprotect(blob).decode("utf-8")

    def _open(self, blob: bytes | None) -> Any:
        text = self._open_text(blob)
        return None if text is None else json.loads(text)
