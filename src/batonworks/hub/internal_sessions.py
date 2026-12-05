"""The registry of in-process sessions that the hub itself issued (spec 011, research R2).

Only `app` opens one (through `HubRuntime.open_internal_session`). A session that is not in this registry has no
privilege, however its context variable was set: that is how an outside client cannot claim to be the flow.
"""
from __future__ import annotations

from ..core.hub_client import InternalSession, current_internal


class InternalSessions:
    def __init__(self) -> None:
        self._active: set[InternalSession] = set()

    def register(self, run_id: str, agent: str) -> InternalSession:
        session = InternalSession(run_id, agent)
        self._active.add(session)
        return session

    def unregister(self, session: InternalSession) -> None:
        self._active.discard(session)

    def is_active(self, session: InternalSession | None) -> bool:
        return session is not None and session in self._active

    def current(self) -> InternalSession | None:
        """The registered session the running call belongs to, or None."""
        session = current_internal.get()
        return session if self.is_active(session) else None

    def __len__(self) -> int:
        return len(self._active)
