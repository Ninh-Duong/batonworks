"""The import graph and the choice of tests for a change (scripts/import_graph.py, scripts/select_tests.py).

A small tree built in a temporary folder pins each rule. The real repository pins the promise the tools exist for:
a change to a playbook does not run the slow tests of git, PowerShell and Qt.
"""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import select_tests
from scripts.import_graph import HUB_ROOT, ModuleGraph, dotted_name, string_references

PLAYBOOKS = "src/batonworks/hub/planning/playbooks.py"
TREE = {
    "src/batonworks/__init__.py": "",
    "src/batonworks/__main__.py": "from .hub import server\n",
    "src/batonworks/core/__init__.py": "",
    "src/batonworks/core/config.py": "",
    "src/batonworks/hub/__init__.py": "",
    "src/batonworks/hub/data.json": "{}",
    "src/batonworks/hub/server.py": "from .planning import playbooks\n",
    "src/batonworks/hub/planning/__init__.py": "",
    "src/batonworks/hub/planning/playbooks.py": "from ...core import config\n",
    "src/batonworks/flow/__init__.py": "",
    "src/batonworks/flow/engine.py": "from ..core.config import SETTING\n",
    "scripts/check_docs.py": "",
    "scripts/start.ps1": "",
    "tests/__init__.py": "",
    "tests/helpers/__init__.py": "",
    "tests/helpers/fakes.py": "from batonworks.core import config\n",
    "tests/hub/__init__.py": "",
    "tests/hub/test_server.py": "from batonworks.hub.server import HubRuntime\n",
    "tests/hub/test_playbooks.py": "from batonworks.hub.planning import playbooks\n",
    "tests/flow/__init__.py": "",
    "tests/flow/test_engine.py": "from batonworks.flow import engine\nfrom tests.helpers import fakes\n",
    "tests/app/__init__.py": "",
    "tests/app/test_stdio.py": 'ARGS = ["-m", "batonworks"]\n',
    "tests/app/test_patching.py": 'from unittest.mock import patch\n\npatch("batonworks.flow.engine.SETTING")\n',
    "tests/repo/__init__.py": "",
    "tests/repo/test_module_boundaries.py": "",
    "tests/repo/test_test_hygiene.py": "",
    "tests/repo/test_scripts.py": 'NAME = "start.ps1"\n',
    "tests/repo/test_runs_another.py": 'COMMAND = ["run", "tests/hub/test_server.py"]\n',
}
ALWAYS = {"tests.repo.test_module_boundaries", "tests.repo.test_test_hygiene"}
SLOW_UNRELATED_TO_THE_HUB = (
    "tests.flow.test_ticket_to_pr_e2e", "tests.runners.test_worktree", "tests.runners.test_remote",
    "tests.repo.test_setup_script", "tests.repo.test_bootstrap_scripts", "tests.desktop.test_desktop_window_status",
)


def write_tree(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class TemporaryRepoCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name).resolve()
        write_tree(self.repo, TREE)
        self.graph = ModuleGraph(self.repo)


class ModuleGraphTest(TemporaryRepoCase):
    def test_a_file_is_named_by_its_dotted_module(self) -> None:
        names = {
            "src/batonworks/hub/server.py": "batonworks.hub.server",
            "src/batonworks/hub/planning/__init__.py": "batonworks.hub.planning",
            "scripts/check_docs.py": "scripts.check_docs",
            "tests/hub/test_server.py": "tests.hub.test_server",
        }
        for relative, expected in names.items():
            with self.subTest(file=relative):
                self.assertEqual(dotted_name(self.repo / relative, self.repo), expected)

    def test_relative_and_absolute_imports_become_edges(self) -> None:
        self.assertIn("batonworks.hub.server", self.graph.importers["batonworks.hub.planning.playbooks"])
        self.assertIn("batonworks.hub.planning.playbooks", self.graph.importers["batonworks.core.config"])
        self.assertIn("tests.helpers.fakes", self.graph.importers["batonworks.core.config"])

    def test_importing_a_module_also_depends_on_the_packages_above_it(self) -> None:
        self.assertIn("tests.hub.test_server", self.graph.importers["batonworks.hub"])

    def test_dependents_follow_imports_through_other_modules(self) -> None:
        found = self.graph.dependents(["batonworks.core.config"])
        self.assertTrue({"batonworks.hub.server", "batonworks.__main__", "tests.hub.test_server", "tests.flow.test_engine"} <= found)

    def test_a_module_run_with_dash_m_is_a_dependency_of_the_test_that_runs_it(self) -> None:
        self.assertIn("tests.app.test_stdio", self.graph.dependents(["batonworks.hub.planning.playbooks"]))

    def test_a_mock_target_in_a_string_is_a_dependency(self) -> None:
        self.assertIn("tests.app.test_patching", self.graph.importers["batonworks.flow.engine"])

    def test_test_modules_follow_the_discovery_pattern(self) -> None:
        self.assertEqual(self.graph.test_modules(), {
            "tests.hub.test_server", "tests.hub.test_playbooks", "tests.flow.test_engine", "tests.app.test_stdio",
            "tests.app.test_patching", "tests.repo.test_module_boundaries", "tests.repo.test_test_hygiene",
            "tests.repo.test_scripts", "tests.repo.test_runs_another",
        })

    def test_a_file_that_does_not_parse_has_no_edges_and_breaks_nothing(self) -> None:
        write_tree(self.repo, {"src/batonworks/broken.py": "def (:\n"})
        graph = ModuleGraph(self.repo)
        self.assertIn("batonworks.broken", graph.paths)
        self.assertEqual(graph.dependents(["batonworks.broken"]), {"batonworks.broken"})

    def test_only_strings_that_code_really_uses_count_as_references(self) -> None:
        cases = {
            'patch("batonworks.a.b.Thing")': {"batonworks.a.b.Thing"},
            'mock.patch.dict("batonworks.a.b")': {"batonworks.a.b"},
            'importlib.import_module("batonworks.x")': {"batonworks.x"},
            'args=["-m", "batonworks"]': {"batonworks.__main__"},
            'args=["-m", "batonworks.hub.bridge"]': {"batonworks.hub.bridge"},
            'self.assertIn("-m batonworks.ops.preflight", script)': set(),
            'code = "import batonworks.app.service"': set(),
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(string_references(source), expected)


class SelectionTest(TemporaryRepoCase):
    def chosen(self, *changed: str) -> select_tests.Selection:
        return select_tests.select(changed, self.graph)

    def test_a_python_change_selects_the_tests_that_import_it_however_far(self) -> None:
        selection = self.chosen(PLAYBOOKS)
        self.assertFalse(selection.full)
        self.assertEqual(set(selection.tests), {
            "tests.hub.test_playbooks", "tests.hub.test_server", "tests.app.test_stdio", *ALWAYS,
        })
        self.assertEqual(selection.tests["tests.hub.test_server"], PLAYBOOKS)

    def test_the_architecture_tests_run_with_python_changes_only(self) -> None:
        self.assertTrue(ALWAYS <= set(self.chosen("tests/flow/test_engine.py").tests))
        self.assertFalse(ALWAYS & set(self.chosen("playbooks/log-errors.md").tests))

    def test_a_changed_test_file_selects_itself(self) -> None:
        self.assertEqual(set(self.chosen("tests/flow/test_engine.py").tests) - ALWAYS, {"tests.flow.test_engine"})

    def test_a_helper_selects_the_tests_that_import_it(self) -> None:
        self.assertEqual(set(self.chosen("tests/helpers/fakes.py").tests) - ALWAYS, {"tests.flow.test_engine"})

    def test_a_data_file_selects_the_tests_of_the_code_that_reads_it(self) -> None:
        selection = self.chosen("playbooks/log-errors.md")
        self.assertFalse(selection.full)
        self.assertEqual(set(selection.tests), {"tests.hub.test_playbooks", "tests.hub.test_server", "tests.app.test_stdio"})

    def test_a_data_file_inside_src_selects_what_depends_on_its_folder(self) -> None:
        selection = self.chosen("src/batonworks/hub/data.json")
        self.assertTrue({"tests.hub.test_server", "tests.hub.test_playbooks"} <= set(selection.tests))
        self.assertFalse(selection.full)

    def test_a_test_that_merely_names_another_test_file_does_not_depend_on_it(self) -> None:
        # The reverse once made a test that runs the runner on a test file select itself, and so on without end.
        selection = self.chosen("tests/hub/test_server.py")
        self.assertEqual(set(selection.tests) - ALWAYS, {"tests.hub.test_server"})

    def test_a_script_or_launcher_selects_the_tests_that_name_it(self) -> None:
        self.assertEqual(set(self.chosen("scripts/start.ps1").tests), {"tests.repo.test_scripts"})

    def test_a_file_that_no_rule_covers_selects_every_test(self) -> None:
        for path in ("pyproject.toml", "uv.lock", "some/unknown.bin", "src/batonworks/gone.py", "tests/flow/test_gone.py"):
            with self.subTest(path=path):
                selection = self.chosen(path)
                self.assertTrue(selection.full)
                self.assertIn(path, selection.notes[0])

    def test_files_that_no_test_reads_select_nothing(self) -> None:
        selection = self.chosen("specs/001-x/spec.md", ".github/workflows/qc.yml", "LICENSE")
        self.assertEqual((selection.full, selection.tests, selection.notes), (False, {}, []))

    def test_a_spec_is_not_read_by_a_test_that_merely_names_it(self) -> None:
        write_tree(self.repo, {"tests/repo/test_names_a_spec.py": 'PATH = "specs/001-x/spec.md"\n'})
        selection = select_tests.select(["specs/001-x/spec.md"], ModuleGraph(self.repo))
        self.assertEqual((selection.full, selection.tests, selection.notes), (False, {}, []))

    def test_a_workflow_file_selects_the_test_that_names_it_and_nothing_else(self) -> None:
        write_tree(self.repo, {"tests/repo/test_reads_a_workflow.py": 'PATH = ".github/workflows/qc.yml"\n'})
        selection = select_tests.select([".github/workflows/qc.yml"], ModuleGraph(self.repo))
        self.assertEqual((selection.full, set(selection.tests)), (False, {"tests.repo.test_reads_a_workflow"}))

    def test_a_new_module_that_no_test_imports_is_reported(self) -> None:
        write_tree(self.repo, {"src/batonworks/core/lonely.py": ""})
        selection = select_tests.select(["src/batonworks/core/lonely.py"], ModuleGraph(self.repo))
        self.assertEqual(selection.notes, ["src/batonworks/core/lonely.py: no test depends on it"])
        self.assertEqual(set(selection.tests), ALWAYS)

    def test_the_first_changed_file_gets_the_credit_for_a_test(self) -> None:
        selection = self.chosen("tests/helpers/fakes.py", PLAYBOOKS, "src/batonworks/core/config.py")
        self.assertEqual(selection.tests["tests.flow.test_engine"], "tests/helpers/fakes.py")


class ChangedFilesTest(unittest.TestCase):
    def fake_git(self, branch: str = "feature", refs: tuple[str, ...] = ("master", "origin/master")):
        calls: list[tuple[str, ...]] = []

        def git(_repo: Path, *args: str) -> list[str]:
            calls.append(args)
            if args[0] == "rev-parse":
                return [branch]
            if args[0] == "merge-base":
                if args[-1] not in refs:
                    raise select_tests.SelectionError("git merge-base failed")
                return [f"base-of-{args[-1]}"]
            return {"diff": ["b.py", "a.py"], "ls-files": ["c.md", "a.py"]}[args[0]]

        return git, calls

    def test_a_branch_is_compared_with_where_it_left_master_and_untracked_files_are_added(self) -> None:
        git, calls = self.fake_git()
        with patch.object(select_tests, "_git", git):
            self.assertEqual(select_tests.changed_files(), ["a.py", "b.py", "c.md"])
        self.assertIn(("diff", "--name-only", "--no-renames", "base-of-master"), calls)

    def test_master_is_compared_with_its_own_head(self) -> None:
        git, calls = self.fake_git(branch="master")
        with patch.object(select_tests, "_git", git):
            select_tests.changed_files()
        self.assertIn(("diff", "--name-only", "--no-renames", "HEAD"), calls)

    def test_a_clone_with_only_the_remote_master_still_has_a_base(self) -> None:
        git, calls = self.fake_git(refs=("origin/master",))
        with patch.object(select_tests, "_git", git):
            select_tests.changed_files()
        self.assertIn(("diff", "--name-only", "--no-renames", "base-of-origin/master"), calls)

    def test_a_given_commit_skips_the_search_for_a_base(self) -> None:
        git, calls = self.fake_git()
        with patch.object(select_tests, "_git", git):
            select_tests.changed_files(since="v1.2")
        self.assertEqual([call[0] for call in calls], ["diff", "ls-files"])
        self.assertEqual(calls[0][-1], "v1.2")

    def test_a_branch_with_no_base_is_an_error_the_caller_can_answer_with_a_full_run(self) -> None:
        git, _ = self.fake_git(refs=())
        with patch.object(select_tests, "_git", git), self.assertRaises(select_tests.SelectionError):
            select_tests.changed_files()

    def test_git_that_fails_is_a_selection_error(self) -> None:
        failed = subprocess.CompletedProcess([], 128, "", "fatal: not a git repository")
        with patch.object(select_tests.subprocess, "run", return_value=failed), self.assertRaises(select_tests.SelectionError):
            select_tests.changed_files(since="HEAD")

    def test_git_that_cannot_start_is_a_selection_error(self) -> None:
        with patch.object(select_tests.subprocess, "run", side_effect=OSError("no git")), self.assertRaises(select_tests.SelectionError):
            select_tests.changed_files(since="HEAD")


class FilesUnderTest(TemporaryRepoCase):
    def test_folders_expand_to_their_files_and_a_missing_file_still_counts(self) -> None:
        found = select_tests.files_under(
            [self.repo / "tests" / "hub", self.repo / "scripts" / "start.ps1", self.repo / "src" / "batonworks" / "gone.py"],
            self.repo,
        )
        self.assertEqual(found, [
            "scripts/start.ps1", "src/batonworks/gone.py", "tests/hub/__init__.py",
            "tests/hub/test_playbooks.py", "tests/hub/test_server.py",
        ])

    def test_a_path_outside_the_repository_is_refused(self) -> None:
        with self.assertRaises(select_tests.SelectionError):
            select_tests.files_under([Path(tempfile.gettempdir())], self.repo)


class RealRepositoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.graph = ModuleGraph()

    def test_every_rule_names_a_folder_or_file_and_modules_that_exist(self) -> None:
        for prefix, modules in select_tests.DATA_RULES:
            with self.subTest(prefix=prefix):
                self.assertTrue((HUB_ROOT / prefix).exists(), f"{prefix} is not in the repository")
                self.assertEqual([name for name in modules if name not in self.graph.paths], [])
        self.assertEqual([name for name in select_tests.ALWAYS_WITH_PYTHON if name not in self.graph.paths], [])

    def test_a_playbook_change_does_not_run_the_slow_tests_of_git_powershell_and_qt(self) -> None:
        for changed in (PLAYBOOKS, "playbooks/log-errors.md"):
            with self.subTest(changed=changed):
                selection = select_tests.select([changed], self.graph)
                self.assertFalse(selection.full)
                self.assertTrue({"tests.hub.test_playbooks", "tests.hub.test_policy"} <= set(selection.tests))
                self.assertEqual([name for name in SLOW_UNRELATED_TO_THE_HUB if name in selection.tests], [])

    def test_a_change_to_the_hub_server_reaches_the_test_that_starts_the_hub_with_dash_m(self) -> None:
        selection = select_tests.select(["src/batonworks/hub/server.py"], self.graph)
        self.assertIn("tests.app.test_stdio", selection.tests)

    def test_a_git_helper_selects_the_git_tests(self) -> None:
        selection = select_tests.select(["tests/helpers/git.py"], self.graph)
        self.assertTrue({"tests.runners.test_worktree", "tests.runners.test_remote"} <= set(selection.tests))

    def test_a_docs_change_runs_the_docs_check(self) -> None:
        selection = select_tests.select(["docs/settings.md"], self.graph)
        self.assertIn("tests.repo.test_check_docs", selection.tests)


if __name__ == "__main__":
    unittest.main()
