from __future__ import annotations

import unittest

from batonworks.hub.ext.bitnet.rules import fold, parse_rules
from batonworks.core.extensions import PlanContext

PLAYBOOKS = ("rcid-bug", "service-errors", "jira-ticket-bug", "ticket-review", "pr-review", "source-search", "change-review")


class BitnetRulesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.playbooks = {name: f"when {name}" for name in PLAYBOOKS}
        self.servers = (
            "mcp-server-logs",
            "mcp-sqlserver",
            "mcp-jira-sync",
            "mcp-bitbucket-pr",
            "mcp-source",
        )
        self.envs = ("dev", "stg", "prod")

    def _context(self, task: str, envs: tuple[str, ...] | None = None, playbooks: dict[str, str] | None = None) -> PlanContext:
        return PlanContext(
            task=task,
            playbooks=self.playbooks if playbooks is None else playbooks,
            servers=self.servers,
            envs=envs if envs is not None else self.envs,
        )

    def test_fold_normalizes_text(self) -> None:
        self.assertEqual(fold("Production"), "production")
        self.assertEqual(fold("H\u00f4m nay"), "hom nay")
        self.assertEqual(fold("\u0111\u00e3 xong"), "da xong")

    def test_check_production_resolves_the_env_and_nothing_about_time(self) -> None:
        res = parse_rules(self._context("check production hom nay"))
        self.assertEqual(res.hints.env, "prod")
        self.assertNotIn("env", res.unresolved)

    def test_loi_sql_orders_api_dev_hom_qua_resolves_env_and_servers(self) -> None:
        res = parse_rules(self._context("loi sql orders-api dev hom qua"))
        self.assertEqual(res.hints.env, "dev")
        self.assertIn("mcp-server-logs", res.hints.servers)
        self.assertIn("mcp-sqlserver", res.hints.servers)

    def test_no_time_window_is_ever_inferred_from_words(self) -> None:
        # COMMON-R09: the user gives log times; the hints do not even have a window field
        for task in ("today errors", "last 24h", "yesterday", "hom nay"):
            with self.subTest(task=task):
                res = parse_rules(self._context(task))
                self.assertFalse(hasattr(res.hints, "since") or hasattr(res.hints, "until"))
                self.assertNotIn("window", res.unresolved)

    def test_compare_dev_and_prod_leaves_env_unresolved(self) -> None:
        res = parse_rules(self._context("compare dev and prod"))
        self.assertIsNone(res.hints.env)
        self.assertIn("env", res.unresolved)

    def test_hello_leaves_everything_unresolved(self) -> None:
        res = parse_rules(self._context("hello"))
        self.assertEqual(res.unresolved, frozenset({"playbook", "servers", "env"}))

    def test_accented_input_matches_same_as_unaccented(self) -> None:
        unaccented = parse_rules(self._context("check production hom nay"))
        accented = parse_rules(self._context("check production h\u00f4m nay"))
        self.assertEqual(unaccented, accented)

    def test_env_not_in_context_envs_dropped(self) -> None:
        # Context allows only dev and stg; prod is mentioned
        res = parse_rules(self._context("check production hom nay", envs=("dev", "stg")))
        self.assertIsNone(res.hints.env)
        self.assertIn("env", res.unresolved)

    def test_each_playbook_has_a_rule(self) -> None:
        cases = {
            "check rcid: 12345678-1234-1234-1234-123456789abc": "rcid-bug",
            "ABC-123 crash": "jira-ticket-bug",
            "check /pull-requests/456": "pr-review",
            "what is failing in service orders-api": "service-errors",
            "search the repository for functions that split on a comma": "source-search",
            "review my git changes before I push": "change-review",
        }
        for task, playbook in cases.items():
            with self.subTest(task=task):
                res = parse_rules(self._context(task))
                self.assertEqual(res.hints.playbook, playbook)
                self.assertNotIn("playbook", res.unresolved)

    def test_a_jira_key_with_review_words_is_a_ticket_review_not_a_bug(self) -> None:
        for task in ("review the requirements of ABC-123 before coding", "ABC-123 impact review", "danh gia yeu cau ABC-123 truoc khi code"):
            with self.subTest(task=task):
                self.assertEqual(parse_rules(self._context(task)).hints.playbook, "ticket-review")
        self.assertEqual(parse_rules(self._context("ABC-123 crash")).hints.playbook, "jira-ticket-bug")

    def test_a_playbook_that_is_not_installed_is_never_suggested(self) -> None:
        playbooks = {"rcid-bug": "when rcid-bug"}
        res = parse_rules(self._context("review the requirements of ABC-123 before coding", playbooks=playbooks))
        self.assertIsNone(res.hints.playbook)


if __name__ == "__main__":
    unittest.main()
