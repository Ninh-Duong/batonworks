"""Helper shared by the flow modules: the off-loop store call."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any


async def store_call[T](function: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """Run one store (SQLite/DPAPI) operation off the event loop."""
    return await asyncio.to_thread(function, *args, **kwargs)
