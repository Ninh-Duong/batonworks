from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path


class ProjectConfigTest(unittest.TestCase):
    def test_empty_project_example_is_safe_to_copy_before_user_adds_aliases(self) -> None:
        from batonworks.core.config import HUB_ROOT
        from batonworks.core.projects import load_projects

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "projects.json"
            shutil.copy2(HUB_ROOT / "config" / "projects.example.json", path)
            self.assertEqual(load_projects(path=path, private_root=root), {})

    def test_full_project_example_loads_with_logs_and_sql_targets(self) -> None:
        from batonworks.core.config import HUB_ROOT
        from batonworks.core.projects import LogTarget, SqlTarget, load_projects

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "projects.json"
            shutil.copy2(HUB_ROOT / "config" / "projects.full.example.json", path)
            loaded = load_projects(path=path, private_root=root)

        self.assertIn("example-service", loaded)
        project = loaded["example-service"]
        self.assertEqual(project.default_env, "dev")
        self.assertEqual(project.allowed_envs, ("dev", "stg", "prod"))
        self.assertEqual(project.logs["dev"], LogTarget("<SET_BY_USER>", "<SET_BY_USER>", "rcid"))
        self.assertEqual(project.sql["dev"], SqlTarget("<SET_BY_USER>", ("<SET_BY_USER>",)))

    def test_loads_registered_aliases_and_validates_default_environment(self) -> None:
        from batonworks.core.projects import load_projects

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "projects.json"
            path.write_text(json.dumps({
                "version": 1,
                "projects": {"orders": {"default_env": None, "allowed_envs": ["dev", "stg", "prod"]}},
            }), encoding="utf-8")
            projects = load_projects(path=path, private_root=root)

        self.assertEqual(projects["orders"].default_env, None)
        self.assertEqual(projects["orders"].allowed_envs, ("dev", "stg", "prod"))

    def test_rejects_invalid_environment_and_unknown_project_configuration(self) -> None:
        from batonworks.core.projects import ProjectConfigError, load_projects

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "projects.json"
            for payload in (
                {"version": 1, "projects": {"orders": {"default_env": "prod-eu", "allowed_envs": ["prod"]}}},
                {"version": 1, "projects": {"../escape": {"allowed_envs": ["dev"]}}},
            ):
                path.write_text(json.dumps(payload), encoding="utf-8")
                with self.subTest(payload=payload), self.assertRaises(ProjectConfigError):
                    load_projects(path=path, private_root=root)

    def test_log_targets_per_environment(self) -> None:
        from batonworks.core.projects import LogTarget, ProjectConfigError, load_projects

        def load(logs: object):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path = root / "projects.json"
                project = {"allowed_envs": ["dev", "stg"], "logs": logs}
                path.write_text(json.dumps({"version": 1, "projects": {"orders": project}}), encoding="utf-8")
                return load_projects(path=path, private_root=root)["orders"].logs

        self.assertEqual(load({"stg": {"organization": "o", "stream": "s"}}), {"stg": LogTarget("o", "s", "rcid")})
        self.assertEqual(load({"dev": {"organization": "o", "stream": "s", "rcid_field": "trace"}})["dev"].rcid_field, "trace")
        for logs in ([], {"prod": {"organization": "o", "stream": "s"}}, {"dev": "o"}, {"dev": {"organization": "o"}},
                     {"dev": {"organization": "o", "stream": " "}}):
            with self.subTest(logs=logs), self.assertRaises(ProjectConfigError):
                load(logs)

    def test_optional_sql_hints_per_environment(self) -> None:
        from batonworks.core.projects import ProjectConfigError, SqlTarget, load_projects

        def load(sql: object):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path = root / "projects.json"
                project = {"allowed_envs": ["dev", "stg"], "sql": sql}
                path.write_text(json.dumps({"version": 1, "projects": {"orders": project}}), encoding="utf-8")
                return load_projects(path=path, private_root=root)["orders"].sql

        loaded = load({"dev": {"default_database": "DbMain", "databases": ["DbMain", "DbBilling"]}})
        self.assertEqual(loaded, {"dev": SqlTarget("DbMain", ("DbMain", "DbBilling"))})
        for bad_sql in ([], {"prod": {"default_database": "db"}}, {"dev": {"default_database": " "}}, {"dev": {"databases": [""]}}):
            with self.subTest(sql=bad_sql), self.assertRaises(ProjectConfigError):
                load(bad_sql)


class WriteTargetTest(unittest.TestCase):
    """The keys `ticket-to-pr` needs come only from the private project file (spec 011 T099)."""

    def load(self, **keys: object):
        from batonworks.core.projects import load_projects

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "projects.json"
            path.write_text(json.dumps({"version": 1, "projects": {"orders": {"allowed_envs": ["dev"], **keys}}}), encoding="utf-8")
            return load_projects(path=path, private_root=root)["orders"].write

    def test_a_project_without_the_keys_has_no_write_target(self) -> None:
        self.assertIsNone(self.load())

    def test_the_keys_are_read_and_trimmed_with_main_as_the_default_branch(self) -> None:
        from batonworks.core.projects import WriteTarget

        self.assertEqual(self.load(repo=" work/orders ", test_command=" uv run pytest -q ", lint_command="ruff check ."),
                         WriteTarget("work/orders", "main", "uv run pytest -q", "ruff check ."))
        self.assertEqual(self.load(repo="work/orders", base_branch="release/2026.12"), WriteTarget("work/orders", "release/2026.12"))

    def test_a_key_without_a_repo_and_a_bad_value_are_refused(self) -> None:
        from batonworks.core.projects import ProjectConfigError

        bad = [{"test_command": "pytest"}, {"repo": ""}, {"repo": 3}, {"repo": "r", "test_command": " "}, {"repo": "r", "lint_command": ["x"]},
               {"repo": "r", "test_command": "x" * 501}, {"repo": "r", "base_branch": "a..b"}, {"repo": "r", "base_branch": "-rf"},
               {"repo": "r", "base_branch": "x y"}, {"repo": "r", "base_branch": "topic/"}, {"repo": "r", "base_branch": "main.lock"}]
        for keys in bad:
            with self.subTest(keys=keys), self.assertRaises(ProjectConfigError):
                self.load(**keys)

    def test_the_full_example_names_the_keys(self) -> None:
        from batonworks.core.config import HUB_ROOT
        from batonworks.core.projects import load_projects

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copy2(HUB_ROOT / "config" / "projects.full.example.json", root / "projects.json")
            target = load_projects(path=root / "projects.json", private_root=root)["example-service"].write
        self.assertEqual((target.base_branch, bool(target.repo), bool(target.test_command), bool(target.lint_command)), ("main", True, True, True))


if __name__ == "__main__":
    unittest.main()
