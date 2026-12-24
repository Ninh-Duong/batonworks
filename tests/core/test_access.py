"""Access groups and the user's switches for them (spec 021)."""
from __future__ import annotations

import unittest

from batonworks.core.access import ENVS, GROUPS, Access, ToolAccess, derived_group, group_fits, parse_access, tool_access

ALL, NONE = frozenset(ENVS), frozenset()
DATA_TOOL = ToolAccess("data", "read", ("env",))
DATA_OFF_IN_PROD = Access({"data": {"prod": False}})


class GroupTests(unittest.TestCase):
    def test_the_group_follows_kind_and_writes(self) -> None:
        cases = (("read", None, "read"), ("check", None, "read"), ("search", "local_cache", "read"),
                 ("cache_sync", "local_files", "sync"), ("write", "local_cache", "sync"), ("write", "local_files", "export"),
                 ("write", "external", "execute"), ("cache_sync", "external", "execute"), ("read", "external", "execute"))
        for kind, writes, group in cases:
            with self.subTest(kind=kind, writes=writes):
                self.assertEqual(derived_group(kind, writes), group)
                fitting = {"read", "schema", "data"} if group == "read" else {group}
                self.assertEqual({name for name in GROUPS if group_fits(name, kind, writes)}, fitting)


class AccessTests(unittest.TestCase):
    def test_the_defaults_are_on_except_execute(self) -> None:
        self.assertEqual({group: Access().on(group) for group in GROUPS}, {**dict.fromkeys(GROUPS, ALL), "execute": NONE})

    def test_schema_and_data_follow_read_until_they_are_set(self) -> None:
        access = Access({"read": {"prod": False}, "data": {"dev": False}})
        self.assertEqual(access.on("schema"), {"dev", "stg"})
        self.assertEqual(access.on("data"), {"stg"})
        self.assertEqual(Access({"read": False, "schema": True}).on("schema"), ALL)

    def test_a_click_changes_one_environment_or_the_whole_group(self) -> None:
        one = Access().with_value("data", "prod", False)
        self.assertEqual(one.stored, {"data": {"prod": False}})
        self.assertEqual(one.with_value("data", "prod", True).on("data"), ALL)
        self.assertEqual(Access({"read": False}).with_value("read", "dev", True).on("read"), {"dev"})
        self.assertEqual(one.with_value("data", None, False).stored, {"data": False})

    def test_a_malformed_value_is_refused(self) -> None:
        for value in (None, [], "on", {"write": True}, {"read": "false"}, {"read": 0}, {"read": None},
                      {"read": {"qa": True}}, {"read": {"dev": 1}}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_access(value)
        self.assertEqual(parse_access({"read": False, "data": {"prod": True}}).on("data"), {"prod"})


class RefusalTests(unittest.TestCase):
    def test_only_the_environment_that_is_off_is_refused(self) -> None:
        for env, refused in (("dev", False), ("STG", False), ("prod", True), (" PROD ", True)):
            with self.subTest(env=env):
                self.assertEqual(DATA_TOOL.refusal("sql", DATA_OFF_IN_PROD, {"env": env}) is not None, refused)
        message = DATA_TOOL.refusal("sql", DATA_OFF_IN_PROD, {"env": "prod"}).message
        for part in ("No access", "Read data", "sql", "PROD", "batonworks Status", "Do not retry"):
            self.assertIn(part, message)
        self.assertNotIn("DEV", message)

    def test_a_missing_or_unknown_environment_is_refused_only_while_something_is_off(self) -> None:
        for arguments in ({}, {"env": None}, {"env": "production"}, {"env": ["dev"]}):
            with self.subTest(arguments=arguments):
                self.assertIn("must name its environment", DATA_TOOL.refusal("sql", DATA_OFF_IN_PROD, arguments).message)
                self.assertIsNone(DATA_TOOL.refusal("sql", Access(), arguments))

    def test_every_environment_argument_must_be_on(self) -> None:
        compare = ToolAccess("data", "read", ("env", "other_env"))
        self.assertIsNone(compare.refusal("sql", DATA_OFF_IN_PROD, {"env": "dev", "other_env": "stg"}))
        self.assertIsNotNone(compare.refusal("sql", DATA_OFF_IN_PROD, {"env": "dev", "other_env": "prod"}))

    def test_without_an_environment_argument_only_a_list_or_a_check_still_runs(self) -> None:
        for kind, refused in (("list", False), ("check", False), ("read", True), ("search", True)):
            with self.subTest(kind=kind):
                tool = ToolAccess("read", kind)
                self.assertEqual(tool.refusal("logs", Access({"read": {"prod": False}}), {}) is not None, refused)
                self.assertIsNotNone(tool.refusal("logs", Access({"read": False}), {}))

    def test_a_plan_sees_what_is_off_in_its_environment(self) -> None:
        self.assertTrue(DATA_TOOL.is_off(DATA_OFF_IN_PROD, "prod"))
        self.assertFalse(DATA_TOOL.is_off(DATA_OFF_IN_PROD, "dev"))
        self.assertFalse(DATA_TOOL.is_off(DATA_OFF_IN_PROD, None))
        self.assertTrue(DATA_TOOL.is_off(Access({"data": False}), None))


class ToolAccessTests(unittest.TestCase):
    def test_the_declared_group_and_environment_arguments_are_used(self) -> None:
        meaning = {"kind": "read", "access": "data", "entities": {"env": "env", "database": "database"}}
        self.assertEqual(tool_access(meaning, True, True), DATA_TOOL)

    def test_an_undeclared_env_argument_counts_and_a_git_branch_does_not(self) -> None:
        self.assertEqual(tool_access({"kind": "list"}, True, True), ToolAccess("read", "list", ("env",)))
        branch = {"kind": "read", "capability": "code.read", "entities": {"env": "branch"}}
        self.assertEqual(tool_access(branch, True, True), ToolAccess("read", "read"))
        not_code = {**branch, "capability": "logs.read"}
        self.assertEqual(tool_access(not_code, True, True).env_arguments, ("env",))

    def test_an_outside_server_without_a_manifest_can_only_read(self) -> None:
        self.assertEqual(tool_access(None, True, False), ToolAccess("read", "read"))
        writer = tool_access(None, False, True)
        self.assertEqual(writer.group, "execute")
        self.assertIsNotNone(writer.refusal("outside", Access(), {"env": "dev"}))


if __name__ == "__main__":
    unittest.main()
