"""Pick the unit-test modules that a change can affect.

A Python file is looked up in the import graph (`scripts/import_graph.py`): a test is affected when it imports the
changed module, directly or through other modules, or names it in text (`patch("batonworks.x.y")`, `-m batonworks`).
Files that code reads without importing them are mapped by `DATA_RULES`; scripts and launchers by the file name that a
test mentions. A file that no rule covers selects every test: a test left out by mistake costs more than a slow run.
"""
from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable
from fnmatch import fnmatch
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from scripts.import_graph import HUB_ROOT, PY_ROOTS, TEST_PATTERN, ModuleGraph

DEFAULT_BRANCH = "master"

# Files that code reads at run time without importing them: the modules (under src/ or scripts/) that read them.
DATA_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("playbooks/", ("batonworks.hub.planning.playbooks", "scripts.check_docs", "scripts.check_rules")),
    ("skills/", ("batonworks.agents.roster", "scripts.check_agents", "scripts.check_docs", "scripts.check_rules")),
    ("pipelines/", ("batonworks.flow.pipelines", "scripts.check_agents")),
    ("kb/", ("batonworks.hub.kb", "batonworks.agents.analyst", "scripts.check_docs", "scripts.check_rules")),
    ("contracts/", ("batonworks.hub.instructions", "scripts.check_docs", "scripts.check_rules")),
    ("rules/", ("batonworks.hub.instructions", "scripts.check_docs", "scripts.check_rules")),
    ("schemas/", ("batonworks.core.child_protocol",)),
    ("templates/", ("scripts.check_child", "scripts.health_check")),
    ("docs/", ("scripts.check_docs", "scripts.check_rules")),
    ("README.md", ("scripts.check_docs",)),
    ("AGENTS.md", ("scripts.check_docs",)),
    ("config/", ("batonworks.core.config", "batonworks.core.private_templates", "batonworks.core.client_profiles",
                 "scripts.check_docs")),
)
# A change to these can alter every test (dependencies, Python version, tool settings).
FULL_RUN_FILES = frozenset({"pyproject.toml", "uv.lock"})
# Nothing in the unit tests reads these: a change selects no test, even when a test names one of the files in a string.
NOT_TESTED = ("specs/", ".specify/", ".claude/")
# No rule covers these, yet a change to them is no reason to run every test (unless a test names the file).
QUIET_FILES = (".github/", "LICENSE", "THIRD-PARTY-NOTICES.md")
# File names too common to say anything when a test mentions them.
GENERIC_NAMES = frozenset({"README.md", "AGENTS.md", "__init__.py", "LICENSE"})
# Cheap architecture checks that run with any Python change.
ALWAYS_WITH_PYTHON = ("tests.repo.test_module_boundaries", "tests.repo.test_test_hygiene")
PY_PREFIXES = tuple(f"{root}/" for root in PY_ROOTS)


class SelectionError(Exception):
    """The changed files could not be listed (no git, no base branch); the caller falls back to every test."""


@dataclass
class Selection:
    """`full` when every test must run; otherwise `tests` maps each selected test module to the file that selected it."""

    full: bool = False
    tests: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


# --- which files changed ----------------------------------------------------------------------------------------------

def _git(repo: Path, *args: str) -> list[str]:
    command = ["git", "-c", "core.quotepath=off", *args]
    try:
        done = subprocess.run(command, cwd=repo, capture_output=True, text=True, encoding="utf-8", check=False)
    except OSError as exc:
        raise SelectionError(f"git could not start ({type(exc).__name__})") from exc
    if done.returncode:
        raise SelectionError(f"git {args[0]} failed")
    return [line for line in done.stdout.splitlines() if line]


def _base(repo: Path) -> str:
    """The commit to compare with: HEAD on the default branch, the merge base with it on any other branch."""
    if _git(repo, "rev-parse", "--abbrev-ref", "HEAD")[0] == DEFAULT_BRANCH:
        return "HEAD"
    for ref in (DEFAULT_BRANCH, f"origin/{DEFAULT_BRANCH}"):
        try:
            return _git(repo, "merge-base", "HEAD", ref)[0]
        except SelectionError:
            continue
    raise SelectionError(f"there is no merge base with {DEFAULT_BRANCH}")


def changed_files(since: str | None = None, repo: Path = HUB_ROOT) -> list[str]:
    """Repository-relative paths changed since `since` (default: the branch point), plus untracked files."""
    base = since or _base(repo)
    tracked = _git(repo, "diff", "--name-only", "--no-renames", base)
    untracked = _git(repo, "ls-files", "--others", "--exclude-standard")
    return sorted({*tracked, *untracked})


def files_under(paths: Iterable[Path], repo: Path = HUB_ROOT) -> list[str]:
    """Repository-relative paths of the given files, with each folder replaced by the files below it."""
    found: set[str] = set()
    for path in paths:
        absolute = path.resolve()
        if not absolute.is_relative_to(repo):
            raise SelectionError(f"{path.name} is outside the repository")
        if absolute.is_dir():
            items = [item for item in absolute.rglob("*") if item.is_file() and "__pycache__" not in item.parts]
        else:
            items = [absolute]  # a file that is gone still counts as a change
        found.update(item.relative_to(repo).as_posix() for item in items)
    return sorted(found)


# --- which tests a file affects ----------------------------------------------------------------------------------------

def _sibling_modules(path: str, graph: ModuleGraph) -> list[str]:
    """For a data file inside src/ or tests/: the modules of the nearest folder above it that has any."""
    folder = PurePosixPath(path).parent
    while folder.as_posix() != ".":
        names = graph.modules_in(folder.as_posix())
        if names:
            return sorted(names)
        folder = folder.parent
    return []


def _nodes_for(path: str, graph: ModuleGraph) -> list[str] | None:
    """The modules whose change `path` stands for; None when the file is a Python file the graph does not know."""
    if module := graph.by_path.get(path):
        return [module]
    if path.endswith(".py") and path.startswith(PY_PREFIXES):
        return None  # deleted or renamed: whoever imported it is not visible any more
    for prefix, modules in DATA_RULES:
        if path == prefix or path.startswith(prefix):
            return list(modules)
    if path.startswith(("src/", "tests/")):
        return _sibling_modules(path, graph)
    return []


def _mentioning(path: str, graph: ModuleGraph) -> set[str]:
    """Test modules whose source names the file (a script run by path, a launcher, a fixture).

    A test module is run on its own; another test that names its path (to run it, for example) does not depend on it.
    """
    name = PurePosixPath(path).name
    if path.startswith("src/") or name in GENERIC_NAMES or fnmatch(name, TEST_PATTERN):
        return set()
    pattern = re.compile(rf"(?<![\w-]){re.escape(name)}(?!\w)")
    return {module for module in graph.test_modules() if pattern.search(graph.sources[module])}


def _untested(path: str) -> bool:
    return path.startswith(NOT_TESTED + QUIET_FILES)


def tests_for(path: str, graph: ModuleGraph) -> set[str] | None:
    """The test modules a change to `path` can affect; None when only a full run is safe."""
    if path in FULL_RUN_FILES:
        return None
    if path.startswith(NOT_TESTED):
        return set()
    nodes = _nodes_for(path, graph)
    if nodes is None:
        return None
    found = (graph.dependents(nodes) & graph.test_modules()) | _mentioning(path, graph)
    if not found and not nodes and not _untested(path):
        return None
    return found


def select(changed: Iterable[str], graph: ModuleGraph | None = None) -> Selection:
    """The tests to run for these changed files (repository-relative, forward slashes)."""
    graph = graph or ModuleGraph()
    files = list(changed)
    result = Selection()
    for path in files:
        tests = tests_for(path, graph)
        if tests is None:
            result.full = True
            result.notes.append(f"{path}: no rule covers this file, so every test runs")
            continue
        if not tests and not _untested(path):
            result.notes.append(f"{path}: no test depends on it")
        for module in sorted(tests):
            result.tests.setdefault(module, path)
    if any(path.endswith(".py") and path.startswith(PY_PREFIXES) for path in files):
        for module in ALWAYS_WITH_PYTHON:
            if module in graph.paths:
                result.tests.setdefault(module, "architecture rules run with any Python change")
    return result
