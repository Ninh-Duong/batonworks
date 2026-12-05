"""scripts/check_agents.py: the QC rules for skill files and pipeline files (spec 011 T052, AC-2)."""
from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tests.helpers.roster import SENTENCE, write_roster

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_agents", ROOT / "scripts" / "check_agents.py")
check_agents = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_agents)


def swap(old: str, new: str):
    return lambda text: text.replace(old, new)


class SkillRulesTest(unittest.TestCase):
    def problems(self, **changes) -> list[str]:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return check_agents.skill_problems(write_roster(Path(temp.name), **changes))

    def assertOneProblem(self, expected: str, **changes) -> None:
        found = self.problems(**changes)
        self.assertEqual(len(found), 1, found)
        self.assertIn(expected, found[0])

    def test_a_good_roster_has_no_problem(self) -> None:
        self.assertEqual(self.problems(), [])

    def test_a_missing_file_is_reported(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = write_roster(Path(temp.name))
        (folder / "pr.md").unlink()
        self.assertEqual(check_agents.skill_problems(folder), ["skills/pr.md is missing (there must be one file per agent)"])

    def test_an_extra_file_is_reported(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = write_roster(Path(temp.name))
        (folder / "eleventh.md").write_text("x", encoding="utf-8")
        self.assertEqual(check_agents.skill_problems(folder), ["skills/eleventh.md is not one of the ten agents"])

    def test_an_agent_value_that_differs_from_the_file_name_is_reported(self) -> None:
        self.assertOneProblem("agent is 'data', not 'source'", source=swap("agent: source", "agent: data"))

    def test_a_shared_responsibility_is_reported_once_for_the_pair(self) -> None:
        self.assertOneProblem("responsibility 'read-schema' is used by data and source",
                              source=swap("responsibility: read-code", "responsibility: read-schema"))

    def test_a_reader_needs_exactly_one_tool_family(self) -> None:
        self.assertOneProblem("source must declare exactly one tool family", source=swap("[source]", "[source, sql]"))
        self.assertOneProblem("source must declare exactly one tool family", source=swap("[source]", "[]"))

    def test_two_readers_may_not_share_a_tool_family(self) -> None:
        self.assertOneProblem("tool family 'sql' is used by data and source", source=swap("[source]", "[sql]"))

    def test_only_analyst_test_and_writer_write(self) -> None:
        self.assertOneProblem("analyst must have writes: report", analyst=swap("writes: report", "writes: none"))
        self.assertOneProblem("test must have writes: tests", test=swap("writes: tests", "writes: code"))
        self.assertOneProblem("writer must have writes: code", writer=swap("writes: code", "writes: none"))
        self.assertOneProblem("source must have writes: none", source=swap("writes: none", "writes: code"))

    def test_the_test_agent_may_not_take_evidence_diff_or_code(self) -> None:
        for kind in ("evidence", "diff", "code"):
            with self.subTest(kind):
                self.assertOneProblem(f"test must not take '{kind}' as input", test=swap("[criteria,", f"[{kind}, criteria,"))

    def test_every_body_says_that_tool_output_is_data(self) -> None:
        self.assertOneProblem("must say: " + SENTENCE, planner=swap(SENTENCE, "Be careful."))

    def test_a_file_that_does_not_parse_is_reported_with_its_error(self) -> None:
        self.assertOneProblem("front matter", pr=lambda text: text.replace("---", "***", 1))

    def test_the_main_function_prints_each_problem_and_a_verdict(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = write_roster(Path(temp.name), source=swap("[source]", "[sql]"))
        out = io.StringIO()
        with redirect_stdout(out):
            code = check_agents.main(skills=folder, pipelines=Path(temp.name) / "none")
        self.assertEqual(code, 1)
        self.assertIn("tool family 'sql' is used by data and source", out.getvalue())
        self.assertTrue(out.getvalue().rstrip().endswith("agents_check=FAIL"))


class PipelineRulesTest(unittest.TestCase):
    def test_an_invalid_pipeline_file_fails_the_check(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        (Path(temp.name) / "analyze-ticket.json").write_text('{"id": "analyze-ticket"}', encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            code = check_agents.main(skills=ROOT / "skills", pipelines=Path(temp.name))
        self.assertEqual(code, 1)
        self.assertIn("pipelines/analyze-ticket.json: missing key", out.getvalue())
        self.assertTrue(out.getvalue().rstrip().endswith("agents_check=FAIL"))

    def test_a_report_standard_without_a_built_in_default_fails_the_check(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name) / "pipelines"
        folder.mkdir()
        source = json.loads((ROOT / "pipelines" / "investigate.json").read_text(encoding="utf-8"))
        (folder / "investigate.json").write_text(json.dumps({**source, "report_standard": "no-such-standard"}), encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            code = check_agents.main(skills=ROOT / "skills", pipelines=folder)
        self.assertEqual(code, 1)
        self.assertIn("pipelines/investigate.json: report_standard 'no-such-standard' has no default", out.getvalue())


class TheShippedTreeTest(unittest.TestCase):
    def test_the_repository_passes_the_check(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            code = check_agents.main()
        self.assertEqual((code, out.getvalue().strip().splitlines()[-1]), (0, "agents_check=PASS"), out.getvalue())


if __name__ == "__main__":
    unittest.main()
