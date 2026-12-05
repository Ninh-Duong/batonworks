"""Import-direction rules for src/batonworks: the parts table of spec 011 (FR-003; research.md R12).

The check reads source with `ast`, so it imports nothing. Each violation is recorded as
"importer -> target (reason)", or "importer -> target._name" for a private name, and any violation fails the test.
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "batonworks"
PACKAGE = "batonworks"

PARTS = ("core", "llm", "hub", "agents", "flow", "runners", "ops", "app", "desktop")
# FR-003: the parts a part may import. `app` is the composition root; `desktop` talks to the hub over HTTP only.
ALLOWED: dict[str, frozenset[str]] = {
    "core": frozenset(),
    "llm": frozenset({"core"}),
    "hub": frozenset({"core"}),
    "ops": frozenset({"core"}),
    "runners": frozenset({"core"}),
    "agents": frozenset({"core", "llm"}),
    "flow": frozenset({"core", "llm", "agents", "runners"}),
    "app": frozenset(PARTS),
    "desktop": frozenset(),
}

# Leaf modules import no other batonworks module (they are shared by every part above them).
LEAVES = {"jsonio", "clients", "tool_meta", "progress", "textnorm", "private_templates", "process_tree"}
# Hub modules that serve a request: they must never import an extension.
HUB_RUNTIME = {"server", "http", "instructions", "batch", "tool_pins", "child_lifecycle", "call_observers", "resources"}
EXTENSION_LAYERS = {"activity_ui", "bitnet", "ext"}

def module_name(path: Path) -> str:
    """Dotted name below batonworks: `jobs/runner.py` -> `jobs.runner`, `jobs/__init__.py` -> `jobs`, root -> ``."""
    relative = path.relative_to(SRC).with_suffix("")
    parts = list(relative.parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _package_parts(path: Path) -> list[str]:
    name = module_name(path)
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


def imports_of(path: Path) -> list[tuple[str, str | None]]:
    """(target module, private name or None) for every import in `path`, including lazy imports inside functions."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = _package_parts(path)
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


def part_of(module: str) -> str | None:
    """The part a module belongs to: its first name when that is a part. `__main__` stays at the package root and counts as `app`."""
    if module == "__main__":
        return "app"
    first = module.split(".")[0]
    return first if first in PARTS else None


def _last(module: str) -> str:
    return module.rsplit(".", 1)[-1]


def _hub_layer(module: str) -> str:
    """The first name of a hub module below `hub.`, so the flat layout and the final one compare equal."""
    return module.removeprefix("hub.").split(".")[0]


def _part_violation(importer: str, target: str) -> list[str]:
    source, destination = part_of(importer), part_of(target)
    if source is None or destination is None or source == destination or destination in ALLOWED[source]:
        return []
    return [f"{importer} -> {target} ({source} -> {destination} is not allowed)"]


def _hub_order_violations(importer: str, target: str) -> list[str]:
    """Order inside the hub part: results and planning sit below the server, and the bridge loads only leaves."""
    if part_of(importer) != "hub" or part_of(target) != "hub":
        return []
    head, tail = _hub_layer(importer), _hub_layer(target)
    if _last(importer) == "bridge" and tail == "server":
        return [f"{importer} -> {target} (the stdio bridge must not load the server)"]
    if head == "results" and tail in {"planning", "server"}:
        return [f"{importer} -> {target} (results sit below planning and the server)"]
    if head == "planning" and tail == "server":
        return [f"{importer} -> {target} (planning sits below the server)"]
    return []


def _extension_violation(importer: str, target: str) -> list[str]:
    if _last(importer) in HUB_RUNTIME and part_of(target) == "hub" and _hub_layer(target) in EXTENSION_LAYERS:
        return [f"{importer} -> {target} (the core never depends on an extension)"]
    return []


def violations_for(importer: str, target: str, private: str | None) -> list[str]:
    """Every rule that the edge `importer -> target` breaks."""
    found: list[str] = []
    if target:
        found += _part_violation(importer, target)
        found += _hub_order_violations(importer, target)
        found += _extension_violation(importer, target)
        if _last(importer) in LEAVES and part_of(importer) == "core":
            found.append(f"{importer} -> {target} (a leaf module imports nothing)")
    if private and target and target != importer:
        found.append(f"{importer} -> {target}.{private}")
    return found


def _module_paths() -> list[Path]:
    return [path for path in sorted(SRC.rglob("*.py")) if "__pycache__" not in path.parts]


def collect_violations() -> set[str]:
    found: set[str] = set()
    for path in _module_paths():
        importer = module_name(path)
        for target, private in imports_of(path):
            if target == importer and private is None:
                continue
            found.update(violations_for(importer, target, private))
    return found


class ModuleBoundaryTest(unittest.TestCase):
    def test_no_layering_violation(self) -> None:
        self.assertEqual(sorted(collect_violations()), [], "import-direction violations (spec 011 FR-003)")


class PartsTableTest(unittest.TestCase):
    def test_hub_may_not_import_flow(self) -> None:
        found = violations_for("hub.server", "flow.engine", None)
        self.assertEqual(len(found), 1)
        self.assertIn("hub.server -> flow.engine", found[0])
        self.assertIn("hub -> flow", found[0])

    def test_allowed_edges_have_no_violation(self) -> None:
        for importer, target in (
            ("flow.engine", "agents.roster"),
            ("app.service", "hub.server"),
            ("hub.server", "core.settings"),
            ("agents.readers", "llm.loop"),
            ("hub.planning.policy", "hub.results.cache"),
        ):
            with self.subTest(edge=f"{importer} -> {target}"):
                self.assertEqual(violations_for(importer, target, None), [])

    def test_desktop_imports_nothing_from_other_parts(self) -> None:
        self.assertEqual(len(violations_for("desktop.app", "core.settings", None)), 1)
        self.assertEqual(violations_for("desktop.app", "desktop.theme", None), [])

    def test_hub_order_and_extension_rules(self) -> None:
        self.assertTrue(violations_for("hub.results.cache", "hub.planning.policy", None))
        self.assertTrue(violations_for("hub.planning.policy", "hub.server", None))
        self.assertTrue(violations_for("hub.bridge", "hub.server", None))
        self.assertTrue(violations_for("hub.server", "hub.ext.bitnet", None))
        self.assertEqual(violations_for("app.service", "hub.ext.bitnet", None), [])

    def test_leaf_and_private_name_rules(self) -> None:
        self.assertTrue(violations_for("core.jsonio", "core.settings", None))
        self.assertEqual(violations_for("hub.server", "core.settings", "_secret"), ["hub.server -> core.settings._secret"])

    def test_part_names_resolve_to_parts(self) -> None:
        expected = {
            "core.settings": "core", "hub.planning.policy": "hub", "agents.specialists": "agents",
            "flow.runner": "flow", "desktop.app": "desktop", "__main__": "app", "unknown.module": None, "": None,
        }
        for module, part in expected.items():
            with self.subTest(module=module):
                self.assertEqual(part_of(module), part)


if __name__ == "__main__":
    unittest.main()
