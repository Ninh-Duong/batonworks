"""Pipeline files: parsing, validation and the order of steps (spec 011 T059, contracts/files.md)."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from batonworks.core.settings import FlowSettings
from batonworks.flow.pipelines import PipelineError, load_pipelines, parse_pipeline, pipelines_problems

# The analyze-ticket example of contracts/files.md.
GOOD = {
    "id": "analyze-ticket",
    "writes": False,
    "steps": [
        {"id": "plan", "agent": "planner", "input": ["request", "kb"]},
        {"id": "ticket", "agent": "ticket", "parallel_group": "read", "needs": ["plan"], "input": ["task"]},
        {"id": "source", "agent": "source", "parallel_group": "read", "needs": ["plan"], "input": ["task"]},
        {"id": "analyze", "agent": "analyst", "needs": ["ticket", "source"], "input": ["evidence", "kb"]},
    ],
    "optional_agents": [
        {"agent": "data", "when": "the ticket names a table, column, view or stored procedure", "requires": ["env"]},
        {"agent": "runtime", "when": "the ticket names an error, request ID or service failure",
         "requires": ["env", "window_start", "window_end"]},
        {"agent": "pr", "when": "the ticket links a pull request"},
    ],
    "gates": [],
    "description": "Read a Jira ticket and compare it with the code.",
    "requires": ["issue_key", "project"],
    "budget": {"max_seconds": 600, "max_calls": 30, "max_rounds_per_agent": 8, "review_rounds": 0},
    "final_choices": ["implement", "investigate-more", "write-tests", "stop"],
}


def _write_steps() -> list[dict]:
    return [
        {"id": "plan", "agent": "planner", "input": ["request", "kb"]},
        {"id": "ticket", "agent": "ticket", "parallel_group": "read", "needs": ["plan"], "input": ["task"]},
        {"id": "analyze", "agent": "analyst", "needs": ["ticket"], "input": ["evidence", "kb"]},
        {"id": "worktree", "runner": "worktree", "needs": ["analyze"], "input": ["plan"]},
        {"id": "tests", "agent": "test", "needs": ["worktree"], "input": ["criteria", "signatures", "kb"]},
        {"id": "write", "agent": "writer", "needs": ["tests"], "input": ["plan", "tests"]},
        {"id": "checks", "runner": "checks", "needs": ["write"], "input": ["tests"]},
        {"id": "review", "agent": "code-reviewer", "needs": ["checks"], "input": ["diff", "plan", "test-results"]},
        {"id": "push", "runner": "remote", "needs": ["review"], "input": ["diff"]},
    ]


WRITE_STEPS = _write_steps()


def changed(**changes):
    data = copy.deepcopy(GOOD)
    data.update(changes)
    return data


def without(key: str):
    data = copy.deepcopy(GOOD)
    del data[key]
    return data


def step(**fields):
    data = {"id": "extra", "agent": "ticket", "needs": ["plan"], "input": ["task"], **fields}
    return {key: value for key, value in data.items() if value is not None}


class ParsePipelineTest(unittest.TestCase):
    def test_the_contract_example_is_valid_and_keeps_its_fields(self) -> None:
        pipeline = parse_pipeline(GOOD)
        self.assertEqual((pipeline.id, pipeline.writes, pipeline.gates), ("analyze-ticket", False, ()))
        self.assertEqual([s.id for s in pipeline.steps], ["plan", "ticket", "source", "analyze"])
        self.assertEqual(pipeline.steps[1].needs, ("plan",))
        self.assertEqual((pipeline.steps[1].agent, pipeline.steps[1].runner, pipeline.steps[1].parallel_group), ("ticket", None, "read"))
        self.assertEqual([(o.agent, o.when[:10]) for o in pipeline.optional_agents][0], ("data", "the ticket"))
        self.assertEqual((pipeline.budget.max_seconds, pipeline.budget.max_calls, pipeline.budget.review_rounds), (600, 30, 0))
        self.assertEqual(pipeline.final_choices, ("implement", "investigate-more", "write-tests", "stop"))

    def test_steps_run_in_dependency_order_and_a_parallel_group_runs_together(self) -> None:
        waves = parse_pipeline(GOOD).waves()
        self.assertEqual([[s.id for s in wave] for wave in waves], [["plan"], ["ticket", "source"], ["analyze"]])

    def test_ready_steps_outside_a_group_run_one_at_a_time_in_file_order(self) -> None:
        data = changed(steps=[GOOD["steps"][0], step(id="a"), step(id="b", agent="source"),
                              {"id": "analyze", "agent": "analyst", "needs": ["a", "b"], "input": ["evidence"]}])
        self.assertEqual([[s.id for s in wave] for wave in parse_pipeline(data).waves()], [["plan"], ["a"], ["b"], ["analyze"]])

    def test_a_write_pipeline_has_both_gates_and_a_writer(self) -> None:
        data = {
            "id": "ticket-to-pr", "writes": True, "gates": ["plan", "diff"],
            "steps": WRITE_STEPS,
            "optional_agents": [],
            "budget": {"max_seconds": 900, "max_calls": 30, "max_rounds_per_agent": 8, "review_rounds": 2},
            "final_choices": ["investigate-more", "stop"],
        }
        pipeline = parse_pipeline(data)
        self.assertEqual((pipeline.writes, pipeline.gates), (True, ("plan", "diff")))
        self.assertEqual(pipeline.steps[6].runner, "checks")

    def test_a_write_pipeline_needs_every_part_of_the_write_phase_once_and_in_order(self) -> None:
        def write(steps: list[dict]) -> dict:
            return {"id": "ticket-to-pr", "writes": True, "gates": ["plan", "diff"], "steps": steps, "optional_agents": [],
                    "budget": {"max_seconds": 900, "max_calls": 30, "max_rounds_per_agent": 8, "review_rounds": 2}, "final_choices": ["stop"]}

        for kind in ("analyze", "worktree", "tests", "write", "checks", "review", "push"):
            kept = [dict(item) for item in WRITE_STEPS if item["id"] != kind]  # the needs that pointed at it are refused too
            with self.subTest(missing=kind), self.assertRaisesRegex(PipelineError, "needs exactly one step for"):
                parse_pipeline(write(kept))
        twice = [*WRITE_STEPS, {"id": "again", "runner": "worktree", "needs": ["push"], "input": ["plan"]}]
        with self.assertRaisesRegex(PipelineError, "exactly one step for the worktree runner"):
            parse_pipeline(write(twice))
        swapped = [*WRITE_STEPS[:5], WRITE_STEPS[6], WRITE_STEPS[5], *WRITE_STEPS[7:]]
        swapped[5] = {**swapped[5], "needs": ["worktree"]}
        swapped[6] = {**swapped[6], "needs": ["write"]}
        with self.assertRaisesRegex(PipelineError, "must be in this order"):
            parse_pipeline(write(swapped))

    def test_each_defect_is_refused_with_a_message_that_names_it(self) -> None:
        cases = {
            "id must be one of": changed(id="mystery"),
            "writes must be true or false": changed(writes="no"),
            "only ticket-to-pr writes": changed(writes=True, gates=["plan", "diff"]),
            "ticket-to-pr must write": changed(id="ticket-to-pr"),
            "at least one step": changed(steps=[]),
            "needs a text id": changed(steps=[{**GOOD["steps"][0], "id": ""}, *GOOD["steps"][1:]]),
            "step 'plan' appears twice": changed(steps=[*GOOD["steps"], {**GOOD["steps"][0]}]),
            "has both an agent and a runner": changed(steps=[*GOOD["steps"], step(agent="ticket", runner="checks")]),
            "has neither an agent nor a runner": changed(steps=[*GOOD["steps"], step(agent=None)]),
            "unknown agent 'wizard'": changed(steps=[*GOOD["steps"], step(agent="wizard")]),
            "unknown runner 'rocket'": changed(steps=[*GOOD["steps"], step(agent=None, runner="rocket")]),
            "needs 'ghost', which is not a step": changed(steps=[*GOOD["steps"], step(needs=["ghost"])]),
            "needs itself": changed(steps=[*GOOD["steps"], step(id="loop", needs=["loop"])]),
            "cycle": changed(steps=[GOOD["steps"][0], step(id="a", needs=["b"]), step(id="b", needs=["a"])]),
            "unknown input 'gossip'": changed(steps=[*GOOD["steps"], step(input=["gossip"])]),
            "the first step must be the planner": changed(steps=[GOOD["steps"][1], GOOD["steps"][0], *GOOD["steps"][2:]]),
            "parallel group 'g1' mixes steps with different needs": changed(steps=[
                GOOD["steps"][0], step(id="a", parallel_group="g1"), step(id="b", needs=["a"], parallel_group="g1")]),
            "optional agent 'analyst' must be a reader": changed(optional_agents=[{"agent": "analyst", "when": "x"}]),
            "optional agent 'data' needs a reason": changed(optional_agents=[{"agent": "data", "when": ""}]),
            "optional agent 'source' is already a step": changed(optional_agents=[{"agent": "source", "when": "x"}]),
            "optional agent 'data' appears twice": changed(optional_agents=[{"agent": "data", "when": "x"}, {"agent": "data", "when": "y"}]),
            "gates must be empty": changed(gates=["plan"]),
            "gates must be plan and diff": {**changed(id="ticket-to-pr", writes=True, gates=["plan"]),
                                            "steps": [GOOD["steps"][0], {"id": "w", "agent": "writer", "needs": ["plan"], "input": ["plan"]}]},
            "budget is missing max_calls": changed(budget={"max_seconds": 60, "max_rounds_per_agent": 3, "review_rounds": 0}),
            "budget.max_seconds must be a positive number": changed(budget={**GOOD["budget"], "max_seconds": 0}),
            "budget.max_calls must be a whole number": changed(budget={**GOOD["budget"], "max_calls": 2.5}),
            "budget.review_rounds must be a whole number of 0 or more": changed(budget={**GOOD["budget"], "review_rounds": -1}),
            "budget.max_calls is above the setting": changed(budget={**GOOD["budget"], "max_calls": 31}),
            "budget.max_seconds is above the setting": changed(budget={**GOOD["budget"], "max_seconds": 901}),
            "budget.review_rounds is above the setting": changed(budget={**GOOD["budget"], "review_rounds": 3}),
            "final_choices must include stop": changed(final_choices=["implement"]),
            "final_choices needs": changed(final_choices=[]),
            "choice 'stop' appears twice": changed(final_choices=["stop", "stop"]),
            "choice 'Stop it' is not an id": changed(final_choices=["Stop it", "stop"]),
            "unknown key 'colour'": changed(colour="red"),
            "missing key 'budget'": without("budget"),
            "must not take 'evidence'": changed(steps=[*GOOD["steps"], step(agent="test", input=["evidence"])]),
            "a pipeline that does not write cannot have the 'writer' agent": changed(steps=[*GOOD["steps"], step(agent="writer")]),
            "a pipeline that does not write cannot have the 'remote' runner": changed(steps=[*GOOD["steps"], step(agent=None, runner="remote")]),
        }
        for expected, data in cases.items():
            with self.subTest(expected), self.assertRaisesRegex(PipelineError, expected):
                parse_pipeline(data, source="pipelines/analyze-ticket.json")

    def test_a_ceiling_follows_the_settings(self) -> None:
        data = changed(budget={**GOOD["budget"], "max_calls": 50})
        parse_pipeline(data, FlowSettings(max_calls=60))
        with self.assertRaisesRegex(PipelineError, "above the setting"):
            parse_pipeline(data, FlowSettings(max_calls=40))

    def test_the_message_names_the_file_and_lists_every_problem(self) -> None:
        with self.assertRaises(PipelineError) as raised:
            parse_pipeline(changed(id="mystery", final_choices=[]), source="pipelines/x.json")
        message = str(raised.exception)
        self.assertTrue(message.startswith("pipelines/x.json: "))
        self.assertIn("id must be one of", message)
        self.assertIn("final_choices", message)


class OptionalAgentsTest(unittest.TestCase):
    def test_a_chosen_optional_reader_runs_with_the_group_and_the_analyst_waits_for_it(self) -> None:
        pipeline = parse_pipeline(GOOD).with_optional(["data"])
        self.assertEqual([[s.id for s in wave] for wave in pipeline.waves()], [["plan"], ["ticket", "source", "data"], ["analyze"]])
        data = pipeline.steps[-1]
        self.assertEqual((data.id, data.agent, data.parallel_group, data.needs, data.input), ("data", "data", "read", ("plan",), ("task",)))
        self.assertEqual(pipeline.steps[3].needs, ("ticket", "source", "data"))

    def test_an_agent_the_pipeline_does_not_list_is_ignored_and_nothing_changes_without_one(self) -> None:
        pipeline = parse_pipeline(GOOD)
        self.assertIs(pipeline.with_optional([]), pipeline)
        self.assertEqual(pipeline.with_optional(["writer", "analyst"]).steps, pipeline.steps)

    def test_adding_the_same_agent_twice_adds_one_step(self) -> None:
        pipeline = parse_pipeline(GOOD).with_optional(["data", "data", "runtime"])
        self.assertEqual([s.id for s in pipeline.steps].count("data"), 1)
        self.assertEqual(pipeline.steps[3].needs, ("ticket", "source", "data", "runtime"))

    def test_the_inputs_a_pipeline_needs_grow_with_the_optional_agents(self) -> None:
        pipeline = parse_pipeline(GOOD)
        self.assertEqual(pipeline.required_inputs([]), ("issue_key", "project"))
        self.assertEqual(pipeline.required_inputs(["data"]), ("issue_key", "project", "env"))
        self.assertEqual(pipeline.required_inputs(["runtime", "data"]), ("issue_key", "project", "env", "window_start", "window_end"))
        self.assertEqual(pipeline.description, "Read a Jira ticket and compare it with the code.")

    def test_requires_must_name_known_inputs(self) -> None:
        with self.assertRaisesRegex(PipelineError, "requires must be a list of"):
            parse_pipeline(changed(requires=["colour"]))
        with self.assertRaisesRegex(PipelineError, "optional agent 'data' requires must be a list of"):
            parse_pipeline(changed(optional_agents=[{"agent": "data", "when": "x", "requires": ["mood"]}]))
        with self.assertRaisesRegex(PipelineError, "description must be text"):
            parse_pipeline(changed(description=5))


class FolderTest(unittest.TestCase):
    def folder(self, **files) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        for name, data in files.items():
            (folder / f"{name}.json").write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return folder

    def test_load_pipelines_returns_each_file_by_id(self) -> None:
        pipelines = load_pipelines(self.folder(**{"analyze-ticket": GOOD}))
        self.assertEqual(list(pipelines), ["analyze-ticket"])

    def test_the_file_name_must_match_the_id(self) -> None:
        problems = pipelines_problems(self.folder(**{"investigate": GOOD}))
        self.assertEqual(len(problems), 1)
        self.assertIn("pipelines/investigate.json: the file name must be the id 'analyze-ticket'", problems[0])

    def test_a_file_that_is_not_json_or_not_an_object_is_a_problem(self) -> None:
        problems = pipelines_problems(self.folder(**{"analyze-ticket": "{not json", "investigate": "[1]"}))
        self.assertEqual(len(problems), 2)
        self.assertTrue(any("not valid JSON" in p for p in problems))
        self.assertTrue(any("must be a JSON object" in p for p in problems))

    def test_a_good_folder_has_no_problem_and_load_refuses_a_bad_one(self) -> None:
        self.assertEqual(pipelines_problems(self.folder(**{"analyze-ticket": GOOD})), [])
        with self.assertRaises(PipelineError):
            load_pipelines(self.folder(**{"analyze-ticket": changed(final_choices=[])}))

    def test_a_missing_folder_has_no_pipelines(self) -> None:
        self.assertEqual(load_pipelines(Path(tempfile.gettempdir()) / "no-such-pipelines-folder"), {})


class ShippedFilesTest(unittest.TestCase):
    def test_every_shipped_pipeline_is_valid(self) -> None:
        from batonworks.core.config import PIPELINES_ROOT

        self.assertEqual(pipelines_problems(PIPELINES_ROOT), [])
        pipelines = load_pipelines(PIPELINES_ROOT)
        self.assertIn("analyze-ticket", pipelines)
        analyze = pipelines["analyze-ticket"]
        self.assertEqual((analyze.writes, analyze.gates), (False, ()))
        self.assertEqual(analyze.final_choices, ("implement", "investigate-more", "write-tests", "stop"))
        self.assertEqual({o.agent for o in analyze.optional_agents}, {"data", "runtime", "pr"})


class ReportStandardAndFollowUpsTest(unittest.TestCase):
    def test_they_default_to_the_ticket_standard_and_no_follow_up(self) -> None:
        pipeline = parse_pipeline(GOOD)
        self.assertEqual((pipeline.report_standard, pipeline.follow_ups), ("ticket-analysis", 0))

    def test_a_pipeline_may_name_its_standard_and_allow_follow_ups(self) -> None:
        pipeline = parse_pipeline(changed(report_standard="pr-review", follow_ups=2))
        self.assertEqual((pipeline.report_standard, pipeline.follow_ups), ("pr-review", 2))

    def test_a_standard_name_must_be_a_plain_file_name(self) -> None:
        for bad in ("../secret", "Report", "a/b", "", 3):
            with self.subTest(bad=bad), self.assertRaisesRegex(PipelineError, "report_standard"):
                parse_pipeline(changed(report_standard=bad))

    def test_follow_ups_stay_below_the_rounds_of_an_agent(self) -> None:
        parse_pipeline(changed(follow_ups=7))  # max_rounds_per_agent is 8
        for bad in (8, -1, True, 1.5, "1"):
            with self.subTest(bad=bad), self.assertRaisesRegex(PipelineError, "follow_ups"):
                parse_pipeline(changed(follow_ups=bad))


class ShippedStandardsTest(unittest.TestCase):
    """Each shipped pipeline names a report standard, and the kb file equals the built-in default."""

    def test_every_standard_a_pipeline_names_exists_in_the_kb_and_as_a_default_with_the_same_text(self) -> None:
        from batonworks.core.config import KB_ROOT, PIPELINES_ROOT
        from batonworks.flow.team import DEFAULTS

        for pipeline in load_pipelines(PIPELINES_ROOT).values():
            with self.subTest(pipeline=pipeline.id):
                kb_file = KB_ROOT / "standards" / f"{pipeline.report_standard}.md"
                default = DEFAULTS / f"{pipeline.report_standard}.md"
                self.assertEqual(kb_file.read_text(encoding="utf-8"), default.read_text(encoding="utf-8"))

    def test_every_built_in_default_equals_its_kb_standard(self) -> None:
        from batonworks.core.config import KB_ROOT
        from batonworks.flow.team import DEFAULTS

        for default in sorted(DEFAULTS.glob("*.md")):
            with self.subTest(standard=default.name):
                kb_file = KB_ROOT / "standards" / default.name
                self.assertEqual(kb_file.read_text(encoding="utf-8"), default.read_text(encoding="utf-8"))

    def test_the_review_standard_defines_the_two_severity_levels_the_code_reviewer_uses(self) -> None:
        from batonworks.agents.code_reviewer import SEVERITIES
        from batonworks.flow.team import DEFAULTS

        text = (DEFAULTS / "pr-review.md").read_text(encoding="utf-8")
        self.assertEqual(SEVERITIES, ("blocking", "advice"))
        for level in SEVERITIES:
            self.assertIn(f"**{level.capitalize()}**", text)
        self.assertNotRegex(text, r"\b(Major|Minor|Nit)\b")

    def test_the_four_pipelines_are_shipped_with_their_choices_and_budgets(self) -> None:
        from batonworks.core.config import PIPELINES_ROOT

        pipelines = load_pipelines(PIPELINES_ROOT)
        self.assertEqual(sorted(pipelines), ["analyze-ticket", "investigate", "review-pr", "ticket-to-pr"])
        investigate, review = pipelines["investigate"], pipelines["review-pr"]
        self.assertEqual((investigate.requires, investigate.follow_ups, investigate.report_standard), (("project", "env"), 2, "investigation"))
        self.assertEqual((investigate.budget.max_seconds, investigate.budget.max_calls, investigate.budget.max_rounds_per_agent), (900, 30, 8))
        self.assertEqual({o.agent for o in investigate.optional_agents}, {"ticket", "pr", "data"})
        self.assertEqual((review.requires, review.follow_ups, review.report_standard), (("pr_url", "project"), 1, "pr-review"))
        self.assertEqual([s.agent for s in review.steps], ["planner", "pr", "code-reviewer", "analyst"])
        for pipeline in (investigate, review):
            self.assertEqual((pipeline.writes, pipeline.gates, "stop" in pipeline.final_choices), (False, (), True))
        write = pipelines["ticket-to-pr"]
        self.assertEqual((write.writes, write.gates, write.requires, write.report_standard), (True, ("plan", "diff"), ("issue_key", "project"), "implementation-plan"))
        self.assertEqual((write.budget.review_rounds, write.final_choices), (2, ("stop",)))
        self.assertEqual([s.agent or s.runner for s in write.steps],
                         ["planner", "ticket", "source", "analyst", "worktree", "test", "writer", "checks", "code-reviewer", "remote"])


if __name__ == "__main__":
    unittest.main()
