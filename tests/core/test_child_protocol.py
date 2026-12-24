"""Batonworks Child Protocol v1 (spec 016): the vocabularies, the schemas, manifest parsing and the tools check."""
from __future__ import annotations

import copy
import unittest

from mcp.types import Tool

from batonworks.core.access import GROUPS
from batonworks.core.child_protocol import (ENTITIES, ERROR_KINDS, RESERVED_TOOLS, TOOL_KINDS, ManifestError,
                                            check_against_tools, load_schema, parse_manifest, supports_protocol,
                                            undeclared_env_arguments, validate_payload)

MANIFEST = {
    "schema": "batonworks.describe/v1",
    "protocol": "1.0",
    "domain": "tickets",
    "tools": {
        "read_ticket": {
            "kind": "read", "capability": "tickets.read", "entities": {"issue_key": "issue_key"},
            "evidence": ["ticket"], "cache": {"missing_error": "cache_missing", "sync_tool": "sync_ticket"},
            "scope": {"bind": ["issue_key"]},
        },
        "sync_ticket": {"kind": "cache_sync", "writes": "local_cache", "entities": {"issue_key": "issue_key"}},
        "post_comment": {"kind": "write", "writes": "external"},
    },
}


def tool(name: str, read_only: bool | None) -> Tool:
    annotations = None if read_only is None else {"readOnlyHint": read_only}
    return Tool(name=name, inputSchema={"type": "object"}, annotations=annotations)


TOOLS = {
    "read_ticket": tool("read_ticket", True), "sync_ticket": tool("sync_ticket", False),
    "post_comment": tool("post_comment", False), **{name: tool(name, True) for name in RESERVED_TOOLS},
}


class VocabularyTest(unittest.TestCase):
    def test_the_fixed_lists_match_the_schemas(self) -> None:
        describe = load_schema("describe")
        self.assertEqual(set(describe["$defs"]["tool"]["properties"]["kind"]["enum"]), set(TOOL_KINDS))
        self.assertEqual(set(describe["$defs"]["entity"]["enum"]), set(ENTITIES))
        self.assertEqual(describe["$defs"]["access"]["enum"], list(GROUPS))
        self.assertEqual(set(describe["$defs"]["errorKind"]["enum"]), set(ERROR_KINDS))
        self.assertEqual(RESERVED_TOOLS, ("baton_describe", "baton_health", "baton_fetch"))

    def test_protocol_major_one_is_supported(self) -> None:
        for marker, ok in (("1.0", True), ("1.7", True), ("2.0", False), ("1", False), (1.0, False), (None, False)):
            with self.subTest(marker=marker):
                self.assertEqual(supports_protocol(marker), ok)


class ManifestTest(unittest.TestCase):
    def test_a_valid_manifest_parses_into_tool_meanings(self) -> None:
        manifest = parse_manifest(MANIFEST)
        self.assertEqual(manifest.domain, "tickets")
        read = manifest.tools["read_ticket"]
        self.assertEqual((read.kind, read.entities, read.cache_sync_tool), ("read", {"issue_key": "issue_key"}, "sync_ticket"))
        self.assertFalse(read.writes_anything)
        self.assertTrue(manifest.tools["sync_ticket"].writes_anything)
        self.assertEqual(read.as_meta()["kind"], "read")

    def test_bad_manifests_are_rejected_with_a_reason(self) -> None:
        cases = {
            "unknown kind": ("read_ticket", "kind", "fetch"),
            "write without writes": ("post_comment", "writes", None),
            "unknown entity": ("read_ticket", "entities", {"issue_key": "ticket"}),
        }
        for label, (name, key, value) in cases.items():
            with self.subTest(label):
                payload = copy.deepcopy(MANIFEST)
                if value is None:
                    payload["tools"][name].pop(key)
                else:
                    payload["tools"][name][key] = value
                with self.assertRaises(ManifestError) as raised:
                    parse_manifest(payload)
                self.assertEqual(raised.exception.reason, "invalid_manifest")

    def test_a_reserved_tool_name_or_a_bad_protocol_is_rejected(self) -> None:
        reserved = copy.deepcopy(MANIFEST)
        reserved["tools"]["baton_fetch"] = {"kind": "read"}
        newer = {**MANIFEST, "protocol": "2.0"}
        for payload, reason in ((reserved, "invalid_manifest"), (newer, "invalid_manifest"), ("text", "invalid_manifest")):
            with self.subTest(reason=reason), self.assertRaises(ManifestError) as raised:
                parse_manifest(payload)
            self.assertEqual(raised.exception.reason, reason)
            self.assertTrue(raised.exception.detail)


class ToolsCheckTest(unittest.TestCase):
    def test_a_manifest_that_matches_the_tools_has_no_problem(self) -> None:
        self.assertEqual(check_against_tools(parse_manifest(MANIFEST), TOOLS), [])

    def test_missing_tools_annotation_mismatches_and_bad_sync_tools_are_named(self) -> None:
        manifest = copy.deepcopy(MANIFEST)
        manifest["tools"]["gone"] = {"kind": "list"}
        manifest["tools"]["read_ticket"]["cache"]["sync_tool"] = "nowhere"
        tools = {**TOOLS, "read_ticket": tool("read_ticket", None)}
        tools.pop("baton_fetch")
        problems = check_against_tools(parse_manifest(manifest), tools)
        self.assertIn("manifest_tool_missing: gone", problems)
        self.assertIn("annotation_mismatch: read_ticket is read but not readOnlyHint", problems)
        self.assertIn("manifest_tool_missing: read_ticket cache.sync_tool nowhere", problems)
        self.assertIn("reserved_tool_missing: baton_fetch", problems)

    def test_a_freshness_probe_may_sync_the_cache_it_checks(self) -> None:
        manifest = copy.deepcopy(MANIFEST)
        manifest["tools"]["read_ticket"]["freshness"] = True
        tools = {**TOOLS, "read_ticket": tool("read_ticket", False)}
        self.assertEqual(check_against_tools(parse_manifest(manifest), tools), [])

    def test_a_writing_tool_marked_read_only_is_a_mismatch(self) -> None:
        tools = {**TOOLS, "sync_ticket": tool("sync_ticket", True)}
        self.assertEqual(check_against_tools(parse_manifest(MANIFEST), tools),
                         ["annotation_mismatch: sync_ticket writes but is readOnlyHint"])


class AccessCheckTest(unittest.TestCase):
    def newer(self, **groups: str) -> dict:
        manifest = copy.deepcopy(MANIFEST)
        manifest["protocol"] = "1.1"
        for name, group in groups.items():
            manifest["tools"][name]["access"] = group
        return manifest

    def test_from_1_1_every_tool_declares_a_group_that_fits(self) -> None:
        good = self.newer(read_ticket="read", sync_ticket="sync", post_comment="execute")
        self.assertEqual(check_against_tools(parse_manifest(good), TOOLS), [])
        self.assertEqual(check_against_tools(parse_manifest(self.newer(read_ticket="data", sync_ticket="sync")), TOOLS),
                         ["access_missing: post_comment"])

    def test_a_group_that_hides_a_write_is_a_mismatch_in_any_version(self) -> None:
        manifest = self.newer(read_ticket="read", sync_ticket="sync", post_comment="read")
        for protocol in ("1.0", "1.1"):
            problems = check_against_tools(parse_manifest({**manifest, "protocol": protocol}), TOOLS)
            self.assertEqual([problem.split(" is ")[0] for problem in problems], ["access_mismatch: post_comment"])

    def test_unsupported_groups_are_read_and_an_unknown_group_is_invalid(self) -> None:
        manifest = {**self.newer(read_ticket="read", sync_ticket="sync", post_comment="execute"), "unsupported": ["export"]}
        self.assertEqual(parse_manifest(manifest).unsupported, ("export",))
        for bad in ({**manifest, "unsupported": ["write"]}, self.newer(read_ticket="everything")):
            with self.assertRaises(ManifestError):
                parse_manifest(bad)

    def test_an_environment_argument_must_be_declared(self) -> None:
        def reads(**properties: object) -> dict:
            schema = {"type": "object", "properties": {name: {"type": "string"} for name in properties}}
            return {**TOOLS, "read_ticket": Tool(name="read_ticket", inputSchema=schema)}
        manifest = copy.deepcopy(MANIFEST)
        self.assertEqual(undeclared_env_arguments(parse_manifest(manifest), reads(env=1, target_env=1, envelope=1)),
                         ["env_undeclared: read_ticket.env", "env_undeclared: read_ticket.target_env"])
        manifest["tools"]["read_ticket"]["entities"] = {"env": "branch"}
        self.assertEqual(undeclared_env_arguments(parse_manifest(manifest), reads(env=1)), [])


class ResultSchemaTest(unittest.TestCase):
    def test_the_envelope_examples_validate(self) -> None:
        ok = {"schema": "batonworks.result/v1", "status": "partial", "data": {"rows": []},
              "evidence": [{"id": "T1", "type": "ticket", "ref": "jira:ABC-1@42"}],
              "page": {"returned": 50, "total": None, "next_cursor": "c2", "ref": "r-1"}, "revision": "42"}
        self.assertEqual(validate_payload("result", ok), [])
        self.assertEqual(validate_payload("health", {"schema": "batonworks.health/v1", "status": "ok",
                                                     "groups": {"jira": "local"}, "upstream": "skipped"}), [])

    def test_an_error_without_its_reason_is_invalid(self) -> None:
        problems = validate_payload("result", {"schema": "batonworks.result/v1", "status": "error"})
        self.assertTrue(problems)
        self.assertTrue(all(isinstance(problem, str) for problem in problems))


if __name__ == "__main__":
    unittest.main()
