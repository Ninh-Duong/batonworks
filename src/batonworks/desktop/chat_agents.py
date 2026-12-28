"""The AI agents the Chat page can use: their command-line programs, signed-in profiles, models, efforts, and limits. No Qt.

The app starts each agent's own program, which signs in by itself. The app never opens a sign-in file (accounts.discover
only checks that one exists).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from . import accounts
from .system import kill_tree

CLAUDE, CODEX, ANTIGRAVITY = "claude", "codex", "antigravity"
QUERY_TIMEOUT_SECONDS = 30
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_EXTENSIONS = {
    CLAUDE: ("anthropic.claude-code-*", "resources/native-binary/claude.exe"),
    CODEX: ("openai.chatgpt-*", "bin/*/codex.exe"),
}
_COMMANDS = {CLAUDE: "claude", CODEX: "codex", ANTIGRAVITY: "agy"}
# An API key in the environment would be used, and billed, instead of the sign-in the user chose.
_DROPPED = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY", "GEMINI_API_KEY", "CLAUDECODE")
_EFFORTS = ("low", "medium", "high", "xhigh", "max")
_WINDOW_MINUTES = {"five_hour": 300, "seven_day": 10080, "5h": 300, "weekly": 10080}

Run = Callable[..., Any]


@dataclass(frozen=True)
class ChatAgent:
    """One choice of the agent list: an agent signed in with one profile."""

    id: str
    title: str
    program: Path
    profile: str = accounts.DEFAULT
    folder: Path | None = None  # the profile's folder; None for an agent without profiles

    @property
    def key(self) -> str:
        return f"{self.id}:{self.profile}"

    def environment(self, base: Mapping[str, str] = os.environ) -> dict[str, str]:
        """The user's environment with this profile chosen and no API key."""
        env = {name: value for name, value in base.items() if name.upper() not in _DROPPED}
        account = next((agent for agent in accounts.AGENTS if agent.id == self.id), None)
        if account is not None:
            env.pop(account.env_var, None)
            if self.profile != accounts.DEFAULT:
                env[account.env_var] = str(self.folder)
        return env


@dataclass(frozen=True)
class Model:
    id: str
    title: str
    efforts: tuple[str, ...] = ()
    effort_in_id: bool = False  # Antigravity: each effort is a model ID of its own

    def id_for(self, effort: str) -> str:
        return f"{self.id}-{effort}" if self.effort_in_id else self.id


@dataclass(frozen=True)
class Limit:
    """How much of one limit of the account is used, as the agent reports it."""

    minutes: int | None  # the length of its window
    used: float  # 0 to 1
    resets_at: float | None = None  # seconds since the epoch


# Programs and profiles


def _version(path: Path) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", path.name))


def find_program(agent_id: str, home: Path, which: Callable[[str], str | None] = shutil.which) -> Path | None:
    """The program of the newest VS Code extension (the user keeps that one current), else the one on PATH."""
    pattern, inside = _EXTENSIONS.get(agent_id, ("", ""))
    if pattern:
        for folder in sorted((home / ".vscode" / "extensions").glob(pattern), key=_version, reverse=True):
            found = next(iter(sorted(folder.glob(inside))), None)
            if found is not None:
                return found
    path = which(_COMMANDS[agent_id])
    # A .cmd shim would pass our JSON arguments through cmd.exe, which changes the quotes.
    return Path(path) if path and (os.name != "nt" or path.lower().endswith(".exe")) else None


def available(home: Path | None = None, which: Callable[[str], str | None] = shutil.which) -> tuple[ChatAgent, ...]:
    """Every installed agent, once per signed-in profile."""
    home = home or Path.home()
    found: list[ChatAgent] = []
    for account in accounts.AGENTS:
        program = find_program(account.id, home, which)
        if program is not None:
            found += [ChatAgent(account.id, account.title, program, profile.name, profile.path)
                      for profile in accounts.discover(account, home)]
    program = find_program(ANTIGRAVITY, home, which)
    if program is not None:
        found.append(ChatAgent(ANTIGRAVITY, "Antigravity", program))
    return tuple(found)


# Models


def _output(agent: ChatAgent, arguments: list[str], run: Run) -> str:
    """What a query of the agent's program prints. Raises OSError when it fails."""
    try:
        result = run([str(agent.program), *arguments], stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                     errors="replace", env=agent.environment(), timeout=QUERY_TIMEOUT_SECONDS, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"{agent.title} did not answer in time") from exc
    if result.returncode != 0:
        raise OSError(f"{agent.title} ended with code {result.returncode}")
    return result.stdout


def read_models(agent: ChatAgent, run: Run = subprocess.run) -> tuple[Model, ...]:
    """The models of an agent. Raises OSError or ValueError when the agent cannot say."""
    if agent.id == CLAUDE:  # its aliases always name the latest model of each family
        return tuple(Model(name, name.capitalize(), _EFFORTS) for name in ("sonnet", "haiku", "opus", "fable"))
    if agent.id == CODEX:
        return codex_models(_output(agent, ["debug", "models"], run))
    return antigravity_models(_output(agent, ["models"], run))


def codex_models(text: str) -> tuple[Model, ...]:
    listed = [item for item in json.loads(text)["models"] if item.get("visibility") == "list"]
    listed.sort(key=lambda item: item.get("priority") or 0)
    return tuple(Model(item["slug"], item.get("display_name") or item["slug"],
                       tuple(level["effort"] for level in item.get("supported_reasoning_levels") or ())) for item in listed)


def antigravity_models(text: str) -> tuple[Model, ...]:
    """`gemini-x-high<TAB>Gemini X (High)` lines: one model per base ID, with its efforts from low to max."""
    efforts: dict[tuple[str, str], list[str]] = {}
    for line in text.splitlines():
        model_id, tab, title = line.partition("\t")
        if not tab:
            continue
        base, _, last = model_id.rpartition("-")
        if last in _EFFORTS:
            efforts.setdefault((base, re.sub(r"\s*\([^)]*\)$", "", title.strip())), []).append(last)
        else:
            efforts.setdefault((model_id, title.strip()), [])
    return tuple(Model(base, title, tuple(sorted(found, key=_EFFORTS.index)), bool(found))
                 for (base, title), found in efforts.items())


def other_servers(agent: ChatAgent, run: Run = subprocess.run) -> tuple[str, ...]:
    """The user's own MCP servers, which a chat must not use. Only Antigravity adds them to those it is given."""
    if agent.id != ANTIGRAVITY:
        return ()
    lines = [line.split() for line in _output(agent, ["mcp", "list"], run).splitlines()]
    return tuple(words[0] for words in lines if len(words) > 2 and words[0] != "NAME")


# Limits


def claude_limits(info: Mapping[str, Any]) -> tuple[Limit, ...]:
    """From the `rate_limit_event` a turn sends; Claude Code reports its limits in no other headless way."""
    windows = info.get("unifiedWindows")
    return tuple(Limit(_WINDOW_MINUTES.get(name), float(window["utilization"]), window.get("resetsAt"))
                 for name, window in windows.items() if isinstance(window, dict) and "utilization" in window
                 ) if isinstance(windows, dict) else ()


def codex_limits(answer: Mapping[str, Any]) -> tuple[Limit, ...]:
    limits = answer["result"]["rateLimits"]
    windows = [limits.get(name) for name in ("primary", "secondary")]
    return tuple(Limit(window.get("windowDurationMins"), window["usedPercent"] / 100, window.get("resetsAt"))
                 for window in windows if window)


def antigravity_limits(text: str, model_title: str) -> tuple[Limit, ...]:
    """The limits of the group the model belongs to."""
    groups = json.loads(text)["command"]["data"]["groups"]
    group = next((item for item in groups if model_title in item.get("description", "")), None)
    return tuple(Limit(_WINDOW_MINUTES.get(bucket.get("window")), 1 - bucket["remaining_fraction"], _epoch(bucket.get("reset_time")))
                 for bucket in group["buckets"]) if group else ()


def _epoch(value: str | None) -> float | None:
    return datetime.fromisoformat(value).timestamp() if value else None


def read_limits(agent: ChatAgent, model_title: str, run: Run = subprocess.run,
                start: Callable[..., Any] = subprocess.Popen) -> tuple[Limit, ...]:
    """The account's limits, without spending any; empty for Claude Code, which reports them only with an answer."""
    if agent.id == CLAUDE:
        return ()
    if agent.id == CODEX:
        return codex_limits(_ask_app_server(agent, "account/rateLimits/read", start))
    return antigravity_limits(_output(agent, ["usage", "--json"], run), model_title)


def _ask_app_server(agent: ChatAgent, method: str, start: Callable[..., Any]) -> dict[str, Any]:
    """One request to `codex app-server`, a JSON-RPC server on stdin and stdout."""
    server = start([str(agent.program), "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                   stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace", env=agent.environment(), creationflags=NO_WINDOW,
                   start_new_session=True)
    timer = threading.Timer(QUERY_TIMEOUT_SECONDS, kill_tree, (server,))
    timer.start()
    with server as process:
        try:
            return _exchange(process, method)
        finally:
            timer.cancel()
            kill_tree(process)


def _exchange(process: Any, method: str) -> dict[str, Any]:
    for message in ({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "batonworks", "version": "1"}}},
                    {"method": "initialized"}, {"id": 2, "method": method}):
        process.stdin.write(json.dumps(message) + "\n")
    process.stdin.flush()
    for line in process.stdout:
        answer = json.loads(line)
        if answer.get("id") == 2:
            return answer
    raise OSError("The app server gave no answer")
