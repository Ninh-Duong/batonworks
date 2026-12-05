"""The controller of the two approval gates of a `ticket-to-pr` run (spec 011, FR-047).

A gate is decided only through the admin routes (batonworks Status or the `baton` CLI), never through an MCP tool. The
controller turns the run store's rules into plain refusals (`GateError`), lets a decision count only for the digest the
user was shown and only while the gate is pending, and tells the engine exactly once what was decided. A gate nobody
decided within `wait` is settled as expired and the engine hears that too.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any, Protocol

from .common import store_call
from .run_store import GATE_CHANNELS
from .store import JobStore

logger = logging.getLogger(__name__)

SUMMARY_CHARS = 200
DEFAULT_PAGE = 4000
MAX_PAGE = 10000
ACTIONS = ("approve", "reject")


class GateError(Exception):
    """A refusal the admin routes show as it is: a plain sentence (never the subject) and an HTTP status."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class GateEngine(Protocol):
    """What the controller needs from the flow engine."""

    async def gate_decided(self, run_id: str, gate: str, approved: bool) -> None: ...

    async def gate_expired(self, run_id: str, gate: str) -> None: ...

    async def remove_worktree(self, run_id: str) -> dict[str, Any]: ...


class GateController:
    def __init__(self, store: JobStore, engine: GateEngine, *, wait: timedelta) -> None:
        self.store, self.engine, self.wait = store, engine, wait

    async def pending(self) -> list[dict[str, Any]]:
        """The gates waiting for a decision, oldest first, each with a one-line summary of what is to be approved."""
        return await store_call(self._pending)

    async def subject(self, run_id: str, gate: str, *, offset: int = 0, limit: int = DEFAULT_PAGE) -> dict[str, Any]:
        """One page (in characters) of what the gate asks the user to approve, with the digest a decision must name."""
        if offset < 0 or not 1 <= limit <= MAX_PAGE:
            raise GateError(f"A page needs an offset from 0 and a limit from 1 to {MAX_PAGE}.", 400)
        row = await self._gate(run_id, gate)
        text = row["subject"] or ""
        end = min(len(text), offset + limit)
        return {"gate": gate, "digest": row["subject_digest"], "state": row["state"], "subject": text[offset:end],
                "next_offset": end if end < len(text) else None}

    async def decide(self, run_id: str, gate: str, action: str, digest: str, *, channel: str) -> dict[str, str]:
        """Approve or reject a pending gate for the digest that was shown, then tell the engine once."""
        if action not in ACTIONS:
            raise GateError("The action is approve or reject.", 400)
        if channel not in GATE_CHANNELS:
            raise GateError(f"A gate is decided only through its channel: {' or '.join(GATE_CHANNELS)}.", 400)
        if not isinstance(digest, str) or not digest:
            raise GateError("A decision names the digest of the subject that was shown.", 400)
        try:
            run = await store_call(self.store.get_run, run_id)
        except KeyError:
            raise _no_gate() from None
        if run["state"] != "awaiting_gate":  # a cancelled or finished run keeps its old gate row: it is not something to decide
            raise GateError("The run is not waiting at a gate.", 409)
        try:
            state = await store_call(self.store.decide_gate, run_id, gate, action, digest, channel=channel)
        except KeyError:
            raise _no_gate() from None
        except ValueError:
            raise await self._refusal(run_id, gate) from None
        try:
            await self.engine.gate_decided(run_id, gate, state == "approved")
        except Exception as problem:  # the decision is stored: say so, and never leave the caller thinking the run went on
            logger.warning("The engine failed on a decided gate (%s)", type(problem).__name__)
            raise GateError("The decision was recorded but the run could not go on. Cancel the run, or ask what to do next.", 500) from None
        return {"state": state}

    async def expire(self) -> list[tuple[str, str]]:
        """Settle every gate pending for longer than `wait` and tell the engine; returns their (run_id, gate)."""
        expired = await store_call(self.store.expire_gates, self.wait)
        for run_id, gate in expired:
            try:
                await self.engine.gate_expired(run_id, gate)
            except Exception as problem:  # the gate is settled already: the other runs must still hear
                logger.warning("The engine failed on an expired gate (%s)", type(problem).__name__)
        return expired

    async def remove_worktree(self, run_id: str) -> dict[str, Any]:
        try:
            return await self.engine.remove_worktree(run_id)
        except KeyError:
            raise GateError("There is no such run.", 404) from None
        except ValueError as problem:  # the run is still working, or has no worktree
            raise GateError(str(problem), 409) from None

    def _pending(self) -> list[dict[str, Any]]:
        found = []
        for gate in self.store.list_pending_gates():
            try:
                run = self.store.get_run(gate["run_id"])
                subject = self.store.get_gate(gate["run_id"], gate["gate"])["subject"] or ""
            except KeyError:
                continue  # the run was purged between the reads
            if run["state"] == "awaiting_gate":  # the gate of a cancelled run is not something to approve
                found.append({"run_id": gate["run_id"], "pipeline": run["pipeline"], "gate": gate["gate"],
                              "digest": gate["subject_digest"], "summary": " ".join(subject.split())[:SUMMARY_CHARS]})
        return found

    async def _gate(self, run_id: str, gate: str) -> dict[str, Any]:
        try:
            return await store_call(self.store.get_gate, run_id, gate)
        except KeyError:
            raise _no_gate() from None

    async def _refusal(self, run_id: str, gate: str) -> GateError:
        """Why the store refused: the gate is not pending any more (409), or the digest is not its subject's (400)."""
        state = (await self._gate(run_id, gate))["state"]
        if state != "pending":
            return GateError(f"The {gate} gate was already {state}.", 409)
        return GateError("The digest is not the one of the pending subject: read the gate again to get the current one.", 400)


def _no_gate() -> GateError:
    return GateError("There is no such gate on this run.", 404)


async def expire_loop(
    controller: GateController, every_seconds: float = 60.0,
    *, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Settle the gates nobody decided, now and then every `every_seconds`, until cancelled. A failed round is logged."""
    while True:
        try:
            await controller.expire()
        except Exception as problem:  # never end the loop: a gate would then wait for ever
            logger.warning("Settling expired gates failed (%s)", type(problem).__name__)
        await sleep(every_seconds)
