"""Shared test fakes (desktop). Test modules import them from here instead of from each other."""
from __future__ import annotations

from __future__ import annotations
import json
from pathlib import Path


TOKEN = "t" * 48


class FakeOpener:
    """Answers by URL path; a value that is an exception is raised instead."""

    def __init__(self, answers: dict[str, object]) -> None:
        self.answers = answers
        self.requests: list[tuple[str, str, str | None, float]] = []

    def __call__(self, request, timeout: float):
        path = request.full_url.split("8765", 1)[1]
        self.requests.append((request.get_method(), path, request.get_header("Authorization"), timeout))
        answer = self.answers[path]
        if isinstance(answer, Exception):
            raise answer
        return DesktopFakeResponse(answer)


def event(sequence=1, stream_id="hub-one", **values):
    return dict(stream_id=stream_id, sequence=sequence, at="2026-11-12T03:00:00+00:00",
                operation="plan", state="started", source="bitnet", **values)


def snapshot(sequence=1, stream_id="hub-one", events=None):
    return dict(stream_id=stream_id, sequence=sequence, events=events if events is not None else [event(sequence, stream_id)])


def write(path: Path, value: object) -> Path:
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


class DesktopFakeResponse:
    def __init__(self, value: object) -> None:
        self.body = json.dumps(value).encode("utf-8")

    def __enter__(self) -> DesktopFakeResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


class FakeKey:
    def __enter__(self) -> FakeKey:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class FakeRegistry:
    """winreg stand-in for one HKCU key (the Run key, the user Environment)."""

    HKEY_CURRENT_USER, REG_SZ = "HKCU", 1

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def OpenKey(self, _root: str, _key: str) -> FakeKey:  # noqa: N802 - winreg API
        return FakeKey()

    CreateKey = OpenKey

    def QueryValueEx(self, _key: FakeKey, name: str) -> tuple[str, int]:  # noqa: N802
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, _key: FakeKey, name: str, _reserved: int, _kind: int, value: str) -> None:  # noqa: N802
        self.values[name] = value

    def DeleteValue(self, _key: FakeKey, name: str) -> None:  # noqa: N802
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]
