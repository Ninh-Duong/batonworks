"""The conversations of the Chat page: one file each, encrypted for the Windows user (DPAPI). No Qt.

An answer can hold real data from a database or a log, so nothing is ever written in plain text: when Windows cannot
encrypt, a conversation lives only as long as the app.
"""
from __future__ import annotations

import json
import os
import secrets
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import win32
from .chat_runner import Usage
from .constants import APP_DATA_DIR

SUFFIX = ".chat"
TITLE_CHARS = 60


def data_folder() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "state") / APP_DATA_DIR


@dataclass
class Message:
    role: str  # `user` or `agent`
    text: str = ""
    tools: list[str] = field(default_factory=list)
    note: str = ""  # tokens, or why the answer ended early


@dataclass
class Conversation:
    agent: str  # ChatAgent.key: the agent and profile that hold the session
    model: str = ""
    effort: str = ""
    session_id: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    updated: float = 0.0
    messages: list[Message] = field(default_factory=list)
    id: str = field(default_factory=lambda: secrets.token_hex(8))

    @property
    def title(self) -> str:
        first = " ".join(self.messages[0].text.split()) if self.messages else ""
        return first if len(first) <= TITLE_CHARS else first[:TITLE_CHARS - 1] + "…"

    @property
    def used(self) -> Usage:
        return Usage(self.input_tokens, self.output_tokens)


class ChatStore:
    def __init__(self, folder: Path, protect: Callable[[bytes], bytes] = win32.protect_data,
                 unprotect: Callable[[bytes], bytes] = win32.unprotect_data) -> None:
        self.folder, self._protect, self._unprotect = folder, protect, unprotect

    def save(self, conversation: Conversation) -> None:
        """Write atomically. Raises OSError when it cannot be encrypted or written."""
        data = self._protect(json.dumps(asdict(conversation)).encode("utf-8"))
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self._path(conversation.id)
        temp = path.with_name(path.name + ".tmp")
        temp.write_bytes(data)
        os.replace(temp, path)

    def load_all(self) -> list[Conversation]:
        """Newest first; a file that cannot be read (another user's, damaged) is left alone and not listed."""
        found = [conversation for path in self.folder.glob(f"*{SUFFIX}") if (conversation := self._load(path)) is not None]
        return sorted(found, key=lambda conversation: conversation.updated, reverse=True)

    def delete(self, conversation_id: str) -> None:
        self._path(conversation_id).unlink(missing_ok=True)

    def clear(self) -> None:
        for path in self.folder.glob(f"*{SUFFIX}"):
            path.unlink(missing_ok=True)

    def _path(self, conversation_id: str) -> Path:
        return self.folder / f"{conversation_id}{SUFFIX}"

    def _load(self, path: Path) -> Conversation | None:
        try:
            value = json.loads(self._unprotect(path.read_bytes()))
            messages = [Message(**message) for message in value.pop("messages")]
            return Conversation(**value, messages=messages)
        except (OSError, ValueError, TypeError, KeyError):
            return None
