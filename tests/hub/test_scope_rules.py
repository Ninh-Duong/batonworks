"""Scope checks driven by a tool's declared `scope` (spec 016, P4, T041): no tool name decides a rule."""
from __future__ import annotations

import unittest

from batonworks.hub.planning.workflow_scope import WorkflowError, check_scope

CONTEXT = {"project": "orders", "env": "dev", "organization": "org", "stream": "app", "field": "rid", "rcid": "r-1",
           "service": "api", "issue_key": "EX-1", "since": "2026-11-22T00:00:00+00:00", "until": "2026-11-22T01:00:00+00:00"}
WINDOW = {"from": "2026-11-22T00:00:00Z", "to": "2026-11-22T01:00:00Z"}
LOG_READ = {"entities": {"env": "env", "organization": "organization", "stream": "stream", "service": "service"},
            "scope": {"bind": ["env", "organization", "stream", "service"], "window": {"from": "from", "to": "to"},
                      "limit": "limit", "enum": {"level": ["Error", "Warning"]}}}
LOG_ARGS = {"env": "dev", "organization": "org", "stream": "app", "service": "api", "level": "Error", "limit": 10, **WINDOW}
SOURCE_READ = {"entities": {"project": "project", "path": "file_path"}, "scope": {"bind": ["project"], "path_gate": "path"}}
SEARCH = {"entities": {"project": "project", "glob": "glob"},
          "scope": {"bind": ["project"], "nonempty": ["query"], "bind_if_planned": ["glob"]}}
TICKET = {"entities": {"issue_key": "issue_key"}, "scope": {"bind": ["issue_key"]}}


def run(meaning, arguments, context=CONTEXT, paths=frozenset(), projects=None, issues=None, max_limit=50):
    check_scope(meaning, arguments, context, max_limit, set(paths), projects, issues)


class ScopeRulesTest(unittest.TestCase):
    def refused(self, text, *args, **kwargs) -> None:
        with self.assertRaises(WorkflowError) as caught:
            run(*args, **kwargs)
        self.assertIn(text, str(caught.exception))

    def test_bind_requires_the_plans_value(self) -> None:
        run(TICKET, {"issue_key": "EX-1"})
        self.refused("Supply the bound issue_key", TICKET, {})
        self.refused("Pass exactly the plan's issue_key", TICKET, {"issue_key": "EX-2"})

    def test_a_plan_provided_set_replaces_the_bound_project_or_ticket(self) -> None:
        run(SOURCE_READ, {"project": "billing", "path": "a.py"}, paths={"a.py"}, projects={"orders", "billing"})
        self.refused("confirmed source project", SOURCE_READ, {"project": "other", "path": "a.py"}, paths={"a.py"}, projects={"orders"})
        run(TICKET, {"issue_key": "EX-9"}, issues={"EX-9"})
        self.refused("confirmed related tickets", TICKET, {"issue_key": "EX-1"}, issues={"EX-9"})

    def test_window_must_equal_the_plans_absolute_window(self) -> None:
        run(LOG_READ, LOG_ARGS)
        self.refused("absolute from/to window", LOG_READ, {**LOG_ARGS, "to": "2026-11-22T02:00:00Z"})
        self.refused("absolute timestamps", LOG_READ, {**LOG_ARGS, "from": "yesterday"})

    def test_limit_is_explicit_and_bounded(self) -> None:
        for limit in (None, 0, 51, True, "5"):
            with self.subTest(limit=limit):
                self.refused("explicit limit between 1 and 50", LOG_READ, {**LOG_ARGS, "limit": limit})

    def test_enum_keeps_an_argument_to_its_declared_values(self) -> None:
        run(LOG_READ, {**LOG_ARGS, "level": "Warning"})
        self.refused("Pass level as one of: Error, Warning", LOG_READ, {**LOG_ARGS, "level": "Info"})

    def test_nonempty_and_bind_if_planned(self) -> None:
        run(SEARCH, {"project": "orders", "query": "refund"})
        self.refused("Provide a non-empty query", SEARCH, {"project": "orders", "query": "  "})
        run(SEARCH, {"project": "orders", "query": "refund", "glob": "*.cs"}, context={**CONTEXT, "glob": "*.cs"})
        self.refused("Supply the bound glob", SEARCH, {"project": "orders", "query": "refund"}, context={**CONTEXT, "glob": "*.cs"})

    def test_path_gate_allows_only_discovered_bound_or_changed_paths(self) -> None:
        run(SOURCE_READ, {"project": "orders", "path": "found.py"}, paths={"found.py"})
        run(SOURCE_READ, {"project": "orders", "path": "bound.py"}, context={**CONTEXT, "path": "bound.py"})
        run(SOURCE_READ, {"project": "orders", "path": "b.py"}, context={**CONTEXT, "changed_paths": "a.py,b.py"})
        self.refused("searched, caller-discovered, or bound", SOURCE_READ, {"project": "orders", "path": "other.py"})
        self.refused("searched, caller-discovered, or bound", SOURCE_READ, {"project": "orders", "path": "../x.py"}, paths={"../x.py"})

    def test_a_tool_without_scope_only_keeps_named_plan_values_and_refuses_a_forced_sync(self) -> None:
        run({}, {"anything": 1})
        self.refused("Pass exactly the plan's env", {}, {"env": "prod"})
        self.refused("Forced refresh", {}, {"force": True})


if __name__ == "__main__":
    unittest.main()
