"""The Planner's answer is data to validate, not to trust (spec 011 T067, research R14)."""
from __future__ import annotations

import json
import unittest

from batonworks.core.projects import ProjectConfig
from batonworks.flow.planner_contract import (
    OptionalChoice, Question, Workflow, WorkflowInvalid, fill_hints, parse_workflow, supported_window,
)
from tests.helpers.runs import analyze_pipeline

PIPELINES = {"analyze-ticket": analyze_pipeline()}
PROJECTS = {"orders": ProjectConfig("orders", ("dev", "stg", "prod"), "dev"), "billing": ProjectConfig("billing", ("dev",), "dev")}


def answer(**changes) -> str:
    data = {"pipeline": "analyze-ticket", "project": "orders", "env": "dev", "inputs": {"issue_key": "AB-123"},
            "optional_agents": [], "questions": [], "explanation": ""}
    data.update(changes)
    return json.dumps(data)


def parse(text: str, **options) -> Workflow:
    return parse_workflow(text, PIPELINES, PROJECTS, **options)


class ParseWorkflowTest(unittest.TestCase):
    def test_a_valid_answer_becomes_a_workflow(self) -> None:
        workflow = parse(answer(optional_agents=[{"agent": "data", "reason": "The ticket names a table."}],
                                questions=[{"field": "env", "text": "Which environment?"}]))
        self.assertEqual((workflow.pipeline, workflow.project, workflow.env), ("analyze-ticket", "orders", "dev"))
        self.assertEqual(dict(workflow.inputs), {"issue_key": "AB-123"})
        self.assertEqual(workflow.optional_agents, (OptionalChoice("data", "The ticket names a table."),))
        self.assertEqual(workflow.questions, (Question("env", "Which environment?"),))

    def test_a_missing_scope_stays_missing_and_is_never_filled_in(self) -> None:
        workflow = parse(answer(project=None, env=None, inputs={}))
        self.assertEqual((workflow.project, workflow.env, dict(workflow.inputs)), (None, None, {}))

    def test_fences_and_words_around_the_json_are_ignored(self) -> None:
        for wrapped in (f"```json\n{answer()}\n```", f"Here is the plan:\n{answer()}\nHope that helps."):
            with self.subTest(wrapped[:12]):
                self.assertEqual(parse(wrapped).pipeline, "analyze-ticket")

    def test_no_pipeline_needs_an_explanation(self) -> None:
        workflow = parse(answer(pipeline=None, project=None, env=None, inputs={}, explanation="I can run: analyze-ticket."))
        self.assertEqual((workflow.pipeline, workflow.explanation), (None, "I can run: analyze-ticket."))
        with self.assertRaisesRegex(WorkflowInvalid, "explanation"):
            parse(answer(pipeline=None, explanation=""))

    def test_null_input_values_are_dropped(self) -> None:
        self.assertEqual(dict(parse(answer(inputs={"issue_key": "AB-123", "pr_url": None, "rcid": ""})).inputs), {"issue_key": "AB-123"})

    def test_each_defect_is_named_so_the_planner_can_correct_it(self) -> None:
        cases = {
            "not a JSON object": "I think you want to analyze the ticket.",
            "pipeline 'mystery' is not one of: analyze-ticket": answer(pipeline="mystery"),
            "project 'ghost' is not registered": answer(project="ghost"),
            "env 'moon' is not allowed for project 'orders'": answer(env="moon"),
            "env 'prod' is not allowed for project 'billing'": answer(project="billing", env="prod"),
            "unknown input 'colour'": answer(inputs={"colour": "red"}),
            "input 'issue_key' must be text": answer(inputs={"issue_key": 5}),
            "optional agent 'analyst' is not one the pipeline allows": answer(optional_agents=[{"agent": "analyst", "reason": "x"}]),
            "optional agent 'data' needs a reason": answer(optional_agents=[{"agent": "data", "reason": " "}]),
            "optional agent 'data' appears twice": answer(optional_agents=[{"agent": "data", "reason": "a"}, {"agent": "data", "reason": "b"}]),
            "question field 'mood' is not an input": answer(questions=[{"field": "mood", "text": "How?"}]),
            "a question needs its text": answer(questions=[{"field": "env", "text": ""}]),
            "unknown key 'colour'": answer(colour="red"),
            "missing key 'pipeline'": json.dumps({"project": "orders"}),
            "optional_agents must be a list": answer(optional_agents="data"),
        }
        for expected, text in cases.items():
            with self.subTest(expected), self.assertRaisesRegex(WorkflowInvalid, expected):
                parse(text)

    def test_every_problem_is_listed_in_one_message(self) -> None:
        with self.assertRaises(WorkflowInvalid) as raised:
            parse(answer(project="ghost", env="moon"))
        self.assertIn("project 'ghost'", str(raised.exception))

    def test_an_unavailable_agent_is_never_accepted(self) -> None:
        text = answer(optional_agents=[{"agent": "data", "reason": "stored procedure"}])
        self.assertEqual(len(parse(text).optional_agents), 1)
        with self.assertRaisesRegex(WorkflowInvalid, "optional agent 'data' is unavailable"):
            parse(text, unavailable=("data",))

    def test_without_a_project_registry_only_the_shape_is_checked(self) -> None:
        self.assertEqual(parse_workflow(answer(project="anything", env="anywhere"), PIPELINES, None).project, "anything")


class HintsTest(unittest.TestCase):
    def test_a_hint_fills_an_input_the_planner_left_out_and_never_replaces_one(self) -> None:
        workflow = Workflow(pipeline="analyze-ticket", inputs={})
        filled = fill_hints(workflow, {"issue_key": "AB-123", "pr_url": "https://bitbucket.org/ws/repo/pull-requests/7"})
        self.assertEqual(dict(filled.inputs), {"issue_key": "AB-123", "pr_url": "https://bitbucket.org/ws/repo/pull-requests/7"})
        kept = fill_hints(Workflow(pipeline="analyze-ticket", inputs={"issue_key": "CD-9"}), {"issue_key": "AB-123"})
        self.assertEqual(dict(kept.inputs), {"issue_key": "CD-9"})

    def test_no_hint_is_applied_when_there_is_no_pipeline(self) -> None:
        workflow = Workflow(pipeline=None, explanation="x")
        self.assertIs(fill_hints(workflow, {"issue_key": "AB-123"}), workflow)


class SupportedWindowTest(unittest.TestCase):
    START, END = "2026-12-04T09:00:00+07:00", "2026-12-04T10:00:00+07:00"

    def planned(self, **window: str) -> Workflow:
        return Workflow("analyze-ticket", "orders", "dev", {"issue_key": "AB-123", **window})

    def test_a_window_with_a_time_zone_and_dates_in_the_request_stays(self) -> None:
        workflow = self.planned(window_start=self.START, window_end=self.END)
        self.assertIs(supported_window(workflow, "500 errors on 2026-12-04 around nine", 168), workflow)

    def test_a_window_the_request_does_not_name_is_dropped_with_both_times_and_nothing_else(self) -> None:
        kept = supported_window(self.planned(window_start=self.START, window_end=self.END), "500 errors yesterday", 168)
        self.assertEqual(dict(kept.inputs), {"issue_key": "AB-123"})
        one_day = supported_window(self.planned(window_start=self.START, window_end="2026-12-05T10:00:00+07:00"), "on 2026-12-04", 168)
        self.assertEqual(dict(one_day.inputs), {"issue_key": "AB-123"})  # each time needs its own date in the request

    def test_a_window_that_is_not_absolute_or_not_real_is_dropped_even_when_the_request_has_its_dates(self) -> None:
        request = "errors on 2026-12-04, again on 2026-12-20"
        for start, end in (("2026-12-04T09:00:00", self.END), (self.END, self.START), ("2026-12-04", self.END),
                           (self.START, "2026-12-20T10:00:00+07:00")):  # no zone, backwards, no time, longer than 168 hours
            with self.subTest(start=start, end=end):
                workflow = supported_window(self.planned(window_start=start, window_end=end), request, 168)
                self.assertEqual(dict(workflow.inputs), {"issue_key": "AB-123"})

    def test_a_workflow_without_a_window_is_returned_as_it_is(self) -> None:
        workflow = self.planned()
        self.assertIs(supported_window(workflow, "nothing about time", 168), workflow)


class WorkflowDataTest(unittest.TestCase):
    def test_a_workflow_survives_its_json_form(self) -> None:
        workflow = Workflow("analyze-ticket", "orders", "dev", {"issue_key": "AB-123"}, (OptionalChoice("pr", "links a PR"),),
                            (Question("env", "Which?"),), "")
        self.assertEqual(Workflow.from_json(workflow.to_json()), workflow)

    def test_values_are_set_and_their_questions_answered(self) -> None:
        workflow = Workflow("analyze-ticket", None, None, {}, (), (Question("project", "Which?"), Question("env", "Env?")))
        updated = workflow.with_values(project="orders", issue_key="AB-123")
        self.assertEqual((updated.project, updated.value("issue_key"), updated.value("project"), updated.value("rcid")),
                         ("orders", "AB-123", "orders", None))
        self.assertEqual([q.field for q in updated.questions], ["env"])


if __name__ == "__main__":
    unittest.main()
