"""Playbooks: parsing their frontmatter, merging includes, and the repository's own playbooks."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from batonworks.core.config import HUB_ROOT, ConfigError
from batonworks.hub.planning.playbooks import load_playbooks, parse_playbook

BASIC = """---
id: basic
when: The user gives a thing.
servers: [child-a]
tools: [a__read,
        a__list]
max_limit: 40
needs: [logs]
---
## Steps
1. Read it.
"""


def write(directory: Path, name: str, text: str) -> None:
    (directory / f"{name}.md").write_text(text, encoding="utf-8")


class ParsePlaybookTest(unittest.TestCase):
    def test_frontmatter_and_body(self) -> None:
        playbook = parse_playbook(BASIC, "basic")
        self.assertEqual(playbook.tools, ("a__read", "a__list"))  # continued on an indented line
        self.assertEqual((playbook.servers, playbook.max_limit, playbook.needs), (("child-a",), 40, ("logs",)))
        self.assertTrue(playbook.body.startswith("## Steps"))

    def test_invalid_playbooks_name_the_problem(self) -> None:
        cases = {
            "no frontmatter": "## Steps",
            "id differs": BASIC.replace("id: basic", "id: other"),
            "no when": BASIC.replace("when: The user gives a thing.\n", ""),
            "not a list": BASIC.replace("servers: [child-a]", "servers: child-a"),
            "no tools": BASIC.replace("tools: [a__read,\n        a__list]", "tools: []"),
            "bad limit": BASIC.replace("max_limit: 40", "max_limit: many"),
            "unknown need": BASIC.replace("needs: [logs]", "needs: [jira]"),
            "line without colon": BASIC.replace("max_limit: 40", "max_limit 40"),
        }
        for label, text in cases.items():
            with self.subTest(label), self.assertRaises(ConfigError):
                parse_playbook(text, "basic")


class LoadPlaybooksTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_includes_add_servers_tools_needs_and_steps(self) -> None:
        write(self.root, "basic", BASIC)
        write(self.root, "outer", BASIC.replace("id: basic", "id: outer").replace("needs: [logs]", "includes: [basic]")
              .replace("servers: [child-a]", "servers: [child-b]").replace("max_limit: 40", "max_limit: 90"))
        write(self.root, "README", "# not a playbook")
        outer = load_playbooks(self.root)["outer"]
        self.assertEqual(outer.servers, ("child-b", "child-a"))
        self.assertEqual((outer.needs, outer.max_limit), (("logs",), 40))
        self.assertIn("# Included: basic", outer.body)
        self.assertEqual(set(load_playbooks(self.root)), {"basic", "outer"})

    def test_unknown_or_nested_includes_are_refused(self) -> None:
        write(self.root, "outer", BASIC.replace("id: basic", "id: outer").replace("needs: [logs]", "includes: [missing]"))
        with self.assertRaises(ConfigError):
            load_playbooks(self.root)

    def test_a_grant_needs_a_known_input_and_the_playbooks_own_tools(self) -> None:
        tool = parse_playbook(BASIC, "basic").tools[0]
        granted = parse_playbook(BASIC.replace("max_limit: 40", f"max_limit: 40\ngranted_by: pr_url\ngranted_writes: [{tool}]"), "basic")
        self.assertEqual((granted.granted_by, granted.granted_writes), ("pr_url", (tool,)))
        for bad in (f"granted_writes: [{tool}]", "granted_by: pr_url", f"granted_by: nope\ngranted_writes: [{tool}]",
                    "granted_by: pr_url\ngranted_writes: [other__tool]"):
            with self.subTest(bad), self.assertRaises(ConfigError):
                parse_playbook(BASIC.replace("max_limit: 40", f"max_limit: 40\n{bad}"), "basic")

    def test_a_missing_directory_has_no_playbooks(self) -> None:
        self.assertEqual(load_playbooks(self.root / "none"), {})

    def test_shared_standard_appended_once_with_includes(self) -> None:
        write(self.root, "basic", BASIC)
        write(self.root, "outer", BASIC.replace("id: basic", "id: outer").replace("needs: [logs]", "includes: [basic]"))
        (self.root / "shared").mkdir()
        write(self.root / "shared", "playbook-standard", "## Evidence\nCite receipts.\n")
        playbooks = load_playbooks(self.root)
        self.assertEqual(set(playbooks), {"basic", "outer"})  # the shared folder is not a playbook
        for playbook in playbooks.values():
            with self.subTest(playbook.id):
                self.assertEqual(playbook.body.count("# Playbook standard"), 1)
                self.assertTrue(playbook.body.endswith("## Evidence\nCite receipts."))

    def test_missing_standard_appends_nothing(self) -> None:
        write(self.root, "basic", BASIC)
        self.assertNotIn("# Playbook standard", load_playbooks(self.root)["basic"].body)


class RepositoryPlaybooksTest(unittest.TestCase):
    def test_the_shipped_playbooks_load_and_name_only_allowlisted_tools(self) -> None:
        playbooks = load_playbooks()
        self.assertEqual(set(playbooks), {"rcid-bug", "jira-ticket-bug", "service-errors", "pr-review", "source-search", "ticket-review", "change-review"})
        example = json.loads((HUB_ROOT / "config" / "hub.example.json").read_text(encoding="utf-8"))
        allowlisted = {tool["exposeAs"]: tool["server"] for feature in example["features"].values()
                       for tool in feature["tools"]}
        for playbook in playbooks.values():
            with self.subTest(playbook.id):
                self.assertLessEqual(set(playbook.tools), set(allowlisted))
                self.assertLessEqual({allowlisted[tool] for tool in playbook.tools}, set(playbook.servers))

    def test_shipped_playbooks_follow_the_standard(self) -> None:
        required = ["## Goal", "## Steps and tool inputs", "## Answer and stop conditions", "## Never", "## Workflow definition"]
        for path in sorted((HUB_ROOT / "playbooks").glob("*.md")):
            if path.name.lower() == "readme.md":
                continue
            with self.subTest(path.stem):
                headings = h2_headings(path.read_text(encoding="utf-8"))
                self.assertEqual([h for h in headings if h in required], required)
                self.assertEqual(headings[0], "## Goal")
                self.assertEqual(headings[-1], "## Workflow definition")
                answer = section(path.read_text(encoding="utf-8"), "## Answer and stop conditions")
                self.assertRegex(answer, ANSWER_SHAPE)

    def test_the_shared_standard_is_appended_to_every_shipped_playbook(self) -> None:
        standard = (HUB_ROOT / "playbooks" / "shared" / "playbook-standard.md").read_text(encoding="utf-8")
        self.assertNotIn("```workflow", standard)
        for playbook in load_playbooks().values():
            with self.subTest(playbook.id):
                self.assertEqual(playbook.body.count("# Playbook standard"), 1)

    def test_the_shared_standard_points_to_the_report_standard_instead_of_defining_shapes(self) -> None:
        standard = (HUB_ROOT / "playbooks" / "shared" / "playbook-standard.md").read_text(encoding="utf-8")
        for name in ("investigation", "pr-review"):
            self.assertIn(f"kb/standards/{name}.md", standard)
            self.assertTrue((HUB_ROOT / "kb" / "standards" / f"{name}.md").is_file())
        self.assertIn("**Blocking** and **Advice**", standard)
        self.assertNotRegex(standard, r"\b(Major|Minor|Nit)\b|Conventional Comments|nitpick")

    def test_the_ticket_review_report_standard_defines_its_sections_and_verdicts(self) -> None:
        standard = (HUB_ROOT / "playbooks" / "shared" / "playbook-standard.md").read_text(encoding="utf-8")
        self.assertIn("kb/standards/ticket-review.md", standard)
        report = (HUB_ROOT / "kb" / "standards" / "ticket-review.md").read_text(encoding="utf-8")
        self.assertEqual(h2_headings(report), [
            "## Verdict", "## Requirement trace", "## Blocking questions", "## Scope and what must not change",
            "## Candidate changes and impact", "## Cross-ticket risks", "## Test and regression matrix", "## Limitations",
        ])
        for text in ("**Ready**", "**Needs confirmation**", "**Insufficient**", "**Short form.**", "`env: branch@commit`", "at most 10 rows",
                     "not with the live database"):
            self.assertIn(text, report)

    def test_every_shipped_playbook_cites_rules_by_id(self) -> None:
        for playbook in load_playbooks().values():
            with self.subTest(playbook.id):
                self.assertRegex(playbook.body, r"\((?:[A-Z]+-R\d{2},? ?)+\)")


ANSWER_SHAPE = r"Use the \*\*(Investigation|Review|Requirements)\*\* answer of the playbook standard"


def h2_headings(text: str) -> list[str]:
    """The `## ` headings outside fenced code blocks, in order."""
    headings, fenced = [], False
    for line in text.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and line.startswith("## "):
            headings.append(line.strip())
    return headings


def section(text: str, heading: str) -> str:
    """The text between `heading` and the next `## ` heading."""
    after = text.split(f"\n{heading}\n", 1)[1]
    return after.split("\n## ", 1)[0]


if __name__ == "__main__":
    unittest.main()
