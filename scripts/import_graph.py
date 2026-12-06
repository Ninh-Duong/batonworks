"""Who imports whom in this repository's Python files.

Two views share one parser. `imports_of` is the layering view: what one module under `src/batonworks` imports, named
below `batonworks`. `ModuleGraph` is the dependency view that picks the tests a change can affect: every Python file of
`src/`, `scripts/` and `tests/` is a node, and an edge means "imports".
"""
from __future__ import annotations

import ast
import re
from collections import defaultdict, deque
from collections.abc import Iterable
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

HUB_ROOT = Path(__file__).resolve().parents[1]
SRC = HUB_ROOT / "src" / "batonworks"
PACKAGE = "batonworks"
PY_ROOTS = ("src", "scripts", "tests")
TEST_PATTERN = "test*.py"  # the file pattern `unittest discover` uses


def module_name(path: Path, root: Path = SRC) -> str:
    """Dotted name below batonworks: `jobs/runner.py` -> `jobs.runner`, `jobs/__init__.py` -> `jobs`, root -> ``."""
    relative = path.relative_to(root).with_suffix("")
    parts = list(relative.parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _package_parts(path: Path, root: Path = SRC) -> list[str]:
    name = module_name(path, root)
    if path.name == "__init__.py":
        return name.split(".") if name else []
    return name.split(".")[:-1] if "." in name else []


def _resolve(node: ast.ImportFrom, package: list[str]) -> list[str]:
    """Absolute module names (below batonworks) that one `from ... import ...` statement refers to."""
    if node.level == 0:
        base = (node.module or "").removeprefix(PACKAGE + ".").removeprefix(PACKAGE)
        base_parts = [part for part in base.split(".") if part]
    else:
        anchor = package[: len(package) - (node.level - 1)] if node.level - 1 <= len(package) else []
        base_parts = anchor + ([node.module] if node.module else [])
    if node.module is None and node.level:
        return [".".join([*base_parts, alias.name]) for alias in node.names]
    return [".".join(base_parts)]


def imports_of(path: Path, root: Path = SRC) -> list[tuple[str, str | None]]:
    """(target module, private name or None) for every import in `path`, including lazy imports inside functions."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = _package_parts(path, root)
    found: list[tuple[str, str | None]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == PACKAGE or alias.name.startswith(PACKAGE + "."):
                    found.append((alias.name.removeprefix(PACKAGE).lstrip("."), None))
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and not (node.module or "").startswith(PACKAGE):
                continue
            for target in _resolve(node, package):
                for alias in node.names:
                    if alias.name.startswith("_") and not alias.name.startswith("__"):
                        found.append((target, alias.name))
                found.append((target, None))
    return found


# --- the dependency view ----------------------------------------------------------------------------------------------

# A module named in a string that code really uses: a mock target, a dynamic import, or `-m` in an argument list.
# Text that only describes a script (`assertIn("-m batonworks.x", script)`) is not a dependency.
_STRING_USE = re.compile(r"""\b(?:patch(?:\.\w+)?|import_module)\(\s*["'](batonworks(?:\.\w+)+)""")
_MODULE_ARGUMENT = re.compile(r"""["']-m["']\s*,\s*["'](batonworks(?:\.\w+)*)["']""")


def dotted_name(path: Path, repo: Path = HUB_ROOT) -> str:
    """`src/batonworks/hub/server.py` -> `batonworks.hub.server`; a package's `__init__.py` names the package."""
    parts = list(path.relative_to(repo).with_suffix("").parts)
    if parts[0] == "src":
        parts.pop(0)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _python_files(repo: Path) -> list[Path]:
    found: list[Path] = []
    for root in PY_ROOTS:
        found += [path for path in sorted((repo / root).rglob("*.py")) if "__pycache__" not in path.parts]
    return found


def _package_of(path: Path, name: str) -> list[str]:
    parts = name.split(".") if name else []
    return parts if path.name == "__init__.py" else parts[:-1]


def _absolute_base(node: ast.ImportFrom, package: list[str]) -> str | None:
    """The module a `from` statement names, made absolute; None when its dots climb above the top package."""
    if node.level == 0:
        return node.module or ""
    if node.level - 1 > len(package):
        return None
    anchor = package[: len(package) - (node.level - 1)]
    return ".".join([*anchor, *([node.module] if node.module else [])])


def import_candidates(tree: ast.AST, package: list[str]) -> set[str]:
    """Every dotted name that a file's imports may mean: the module and, for `from m import x`, also `m.x`."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and (base := _absolute_base(node, package)) is not None:
            found.add(base)
            found.update(f"{base}.{alias.name}" if base else alias.name for alias in node.names)
    return {name for name in found if name}


def string_references(source: str) -> set[str]:
    """Modules a file uses by name: `patch("batonworks.x.y")`, `import_module("batonworks.x")`, `["-m", "batonworks"]`."""
    found = set(_STRING_USE.findall(source))
    for name in _MODULE_ARGUMENT.findall(source):
        found.add("batonworks.__main__" if name == PACKAGE else name)
    return found


class ModuleGraph:
    """Nodes are dotted module names; `importers[m]` holds the modules that import `m` or one of its submodules.

    Importing `a.b.c` also runs `a/__init__.py` and `a/b/__init__.py`, so an edge goes to every known package on the way.
    The graph over-approximates on purpose (lazy imports, `TYPE_CHECKING` imports and names in strings all count): a
    test selected without need costs seconds, a test left out by mistake costs a bug.
    """

    def __init__(self, repo: Path = HUB_ROOT) -> None:
        self.repo = repo
        self.paths = {dotted_name(path, repo): path for path in _python_files(repo)}
        self.by_path = {path.relative_to(repo).as_posix(): name for name, path in self.paths.items()}
        self.sources = {name: path.read_text(encoding="utf-8") for name, path in self.paths.items()}
        self.importers: dict[str, set[str]] = defaultdict(set)
        for name in self.paths:
            self._read(name)

    def _read(self, name: str) -> None:
        source = self.sources[name]
        try:
            tree = ast.parse(source, filename=name)
        except SyntaxError:
            return  # the test run reports the broken file; it has no edges here
        package = _package_of(self.paths[name], name)
        for target in import_candidates(tree, package) | string_references(source):
            self._link(name, target)

    def _link(self, importer: str, target: str) -> None:
        parts = target.split(".")
        for end in range(len(parts), 0, -1):
            known = ".".join(parts[:end])
            if known in self.paths and known != importer:
                self.importers[known].add(importer)

    def dependents(self, names: Iterable[str]) -> set[str]:
        """The given modules plus every module that imports one of them, directly or through others."""
        seen = {name for name in names if name in self.paths}
        queue = deque(seen)
        while queue:
            for importer in self.importers.get(queue.popleft(), ()):
                if importer not in seen:
                    seen.add(importer)
                    queue.append(importer)
        return seen

    def test_modules(self) -> set[str]:
        """The modules `unittest discover` loads as tests."""
        return {name for name, path in self.paths.items() if name.startswith("tests.") and fnmatch(path.name, TEST_PATTERN)}

    def modules_in(self, folder: str) -> set[str]:
        """The Python modules that sit directly in a repository folder (`src/batonworks/hub`)."""
        return {name for rel, name in self.by_path.items() if PurePosixPath(rel).parent.as_posix() == folder}
