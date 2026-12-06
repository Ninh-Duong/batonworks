"""The Test agent: writes test files from the acceptance criteria and the public signatures, and from nothing else (spec 011 FR-013).

Isolation is by what the function can receive: a `TestTask` holds the criteria, the signatures and a framework hint, so no
implementation body, finding or Writer code can reach the model. Its only tools are the knowledge base tools. A call to a child
tool goes to the hub, whose plan for this agent names no child: the hub refuses it and records the denial with the run and the
agent. Any other call is refused here. The model is told the tool is not offered. The answer is checked here: at most 20
files, each a relative path inside the worktree and a NEW test file (a test folder or a test-file name, never a
configuration or support file such as conftest.py, package.json or a workflow), because only the Writer changes source files
(FR-012). An invalid answer is sent back once; a second one raises TestAgentFailed.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import PurePosixPath
from typing import Any

from ..core.hub_client import HubClient
from ..core.settings import FlowSettings, JobSettings
from ..core.tool_meta import is_read_only_tool
from ..llm.harness import Exchange
from ..llm.loop import LoopError, json_object, minimize_model_content, run_model_loop, validate_tool_call
from ..llm.providers import ModelProvider, ModelToolCall
from .planner import KB_PREFIX
from .roster import CHILD_FAMILIES, AgentSpec

MAX_FILES = 20
MAX_TOTAL_CHARS = 200_000
SUMMARY_CHARS = 2000
_NOT_OFFERED = "Error: This tool is not offered to you; use only the tools you were given."
OUTPUT_TOKENS = 8192  # whole test files do not fit the default answer budget of a reader
# A test file: a folder that IS one of these names (not `latest` or `inspector`), or a file name with a test pattern.
_TEST_FOLDERS = frozenset({"test", "tests", "__tests__", "spec", "specs"})
_TEST_FILE_PATTERNS = (
    "test_*.py", "*_test.py", "*.test.*", "*.spec.*", "*Test.java", "*Tests.java", "*Tests.cs", "*Test.cs",
    "*_test.go", "*.Tests.ps1",
)
# Never written, even in a test folder: they configure or run the project, so a test run would execute them.
_SUPPORT_NAMES = frozenset({
    "conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml", "package.json", ".gitignore",
    ".gitattributes", "makefile",
})
_SUPPORT_PATTERNS = ("jest.config.*", "vitest.config.*", "karma.conf.*", "*.csproj", "*.sln")
_SUPPORT_EXTENSIONS = frozenset({".yml", ".yaml", ".json", ".toml", ".ini", ".cfg", ".sh", ".cmd", ".bat", ".ps1"})
# Windows device names (also with an extension): the Worktree refuses them, so the model is told here and can correct it.
_DEVICE_NAME = re.compile(r"(?:con|prn|aux|nul|(?:com|lpt)[1-9¹²³])", re.IGNORECASE)


@dataclass(frozen=True)
class TestTask:
    """The whole input of the agent (FR-013). `signatures` are public names and parameters, never bodies."""
    __test__ = False  # not a test class, whatever collects by name

    criteria: str
    signatures: Sequence[str]
    framework: str = ""  # a hint such as "pytest" or "xunit"; may be empty


@dataclass(frozen=True)
class TestFiles:
    """The structured answer: relative posix path -> content. The worktree runner writes and locks the files."""
    __test__ = False

    files: dict[str, str]
    summary: str


class TestAgentFailed(Exception):
    """The agent gave no valid test files twice; the message is safe to show. The engine retries the agent once."""
    __test__ = False


class _InvalidAnswer(Exception):
    """The model's answer breaks a rule; the message names the rule and goes back to the model."""


def build_test_request(task: TestTask) -> str:
    """The user message of the agent before redaction: the criteria, the signatures and the framework hint, nothing else."""
    return json.dumps({"criteria": task.criteria, "signatures": list(task.signatures), "framework": task.framework}, ensure_ascii=False)


async def run_test_agent(
    spec: AgentSpec, provider: ModelProvider, hub: HubClient, task: TestTask, *,
    max_rounds: int = FlowSettings().max_rounds_per_agent, output_tokens: int = OUTPUT_TOKENS,
    result_chars: int = JobSettings().tool_result_chars, redactor: Callable[[str], str] | None = None,
) -> TestFiles:
    """Ask for test files; return the checked answer, or raise TestAgentFailed when two answers in a row are invalid."""
    await hub.plan("Write the tests", families=[], steps=["read the knowledge base for testing standards"])
    tools = [tool for tool in await hub.list_tools() if tool.name.startswith(KB_PREFIX) and is_read_only_tool(tool)]
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": spec.prompt},
        {"role": "user", "content": minimize_model_content(build_test_request(task), limit=20 * result_chars, redactor=redactor)},
    ]

    async def handle(call: ModelToolCall) -> tuple[Exchange, None]:
        if all(tool.name != call.name for tool in tools):
            # Off the allowlist (FR-011). A child tool goes to the hub: its plan for this agent names no child, so the hub refuses the
            # call in every policy mode (an agent of a run is always enforced) and audits the denial with the run and the agent. A hub
            # or flow tool is never sent (the hub serves it without a plan). The model only ever sees a refusal.
            if call.name.partition("__")[0] in CHILD_FAMILIES:
                await hub.call(call.name, call.arguments)
            return Exchange(call.call_id, "", _NOT_OFFERED), None
        try:
            validate_tool_call(call, tools)
        except LoopError as error:
            return Exchange(call.call_id, "", f"Error: {error}."), None
        result = await hub.call(call.name, call.arguments)
        return Exchange(call.call_id, "", minimize_model_content(result, limit=result_chars, redactor=redactor)), None

    problem = ""
    for _ in range(2):
        outcome = await run_model_loop(provider, messages, tools, handle, max_rounds=max_rounds, output_tokens=output_tokens)
        try:
            return _checked(outcome.text)
        except _InvalidAnswer as invalid:
            problem = str(invalid)
            messages = [*messages, {"role": "assistant", "content": outcome.text or "(no answer)"},
                        {"role": "user", "content": f"Your answer was not valid: {problem}. "
                                                    'Answer again with one JSON object {"files": [{"path": "...", "content": "..."}], "summary": "..."}.'}]
    raise TestAgentFailed(f"The Test agent gave no valid test files: {problem}")


def _checked(text: str) -> TestFiles:
    answer = json_object(text)
    items = answer.get("files") if answer else None
    if not isinstance(items, list) or not items:
        raise _InvalidAnswer("the answer is not one JSON object with a non-empty files list")
    if len(items) > MAX_FILES:
        raise _InvalidAnswer(f"there are {len(items)} files and at most {MAX_FILES} are allowed")
    files: dict[str, str] = {}
    seen: set[str] = set()
    for item in items:
        path, content = (item.get("path"), item.get("content")) if isinstance(item, dict) else (None, None)
        if not isinstance(path, str) or not isinstance(content, str) or not content.strip():
            raise _InvalidAnswer("every file needs a path and a content, both non-empty strings")
        problem = _path_problem(path)
        if problem:
            raise _InvalidAnswer(f"the path {path[:80]!r} {problem}")
        if path.casefold() in seen:  # two names that differ only in case are one file on Windows
            raise _InvalidAnswer(f"the path {path[:80]!r} appears twice")
        seen.add(path.casefold())
        files[path] = content
    total = sum(len(content) for content in files.values())
    if total > MAX_TOTAL_CHARS:
        raise _InvalidAnswer(f"the files hold {total} characters and at most {MAX_TOTAL_CHARS} are allowed")
    summary = answer.get("summary")
    return TestFiles(files, summary.strip()[:SUMMARY_CHARS] if isinstance(summary, str) else "")


def _path_problem(path: str) -> str | None:
    """Why `path` is not a test file inside the worktree, or None when it is."""
    if "\\" in path:
        return "must use '/' as the separator"
    if ":" in path or any(ord(char) < 32 for char in path):
        return "must not hold a drive letter, a ':' or a control character"
    if path.startswith("/"):
        return "must be relative, not absolute"
    segments = path.split("/")
    if "" in segments:
        return "has an empty segment"
    names = [segment.rstrip(" .") for segment in segments]  # Windows ignores trailing dots and spaces
    if "" in names:
        return "has a '.' or '..' segment"
    if any(name.lower() == ".git" for name in names):
        return "points into .git"
    if any(_DEVICE_NAME.fullmatch(name.split(".")[0].rstrip()) for name in names):
        return "uses a reserved Windows device name (con, prn, aux, nul, com1 to com9, lpt1 to lpt9)"
    if _is_support_file(names):
        return "is a configuration or support file: only new test files may be written, never conftest.py, ini, json, yaml, toml or script files, or anything in a folder whose name starts with '.'"
    if not _is_test_file(names):
        return ("is not a test file: a folder must be named test, tests, __tests__, spec or specs, or the file name must follow a test "
                "pattern such as test_*.py, *_test.go, *.spec.ts or *Tests.cs (only the Writer changes source files)")
    return None


def _is_support_file(names: Sequence[str]) -> bool:
    """A hidden segment, a configuration file name, or a script, data or configuration extension (not `*.Tests.ps1`)."""
    name = names[-1]
    return (
        any(segment.lstrip().startswith(".") for segment in names)
        or name.lower() in _SUPPORT_NAMES
        or any(fnmatchcase(name.lower(), pattern) for pattern in _SUPPORT_PATTERNS)
        or (PurePosixPath(name).suffix.lower() in _SUPPORT_EXTENSIONS and not fnmatchcase(name, "*.Tests.ps1"))
    )


def _is_test_file(names: Sequence[str]) -> bool:
    """A folder segment that is exactly a test folder name, or a file name that matches a test-file pattern."""
    return any(folder.lower() in _TEST_FOLDERS for folder in names[:-1]) or any(
        fnmatchcase(names[-1], pattern) for pattern in _TEST_FILE_PATTERNS
    )
