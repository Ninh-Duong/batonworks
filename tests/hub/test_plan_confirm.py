"""Playbook confirmation: the offer lists the playbooks, and a token is single use, task-bound, and expiring."""
from __future__ import annotations

import unittest

from batonworks.core.client_profiles import ClientProfile
from batonworks.hub.planning import confirm as plan_confirm
from batonworks.hub.planning.playbooks import Playbook
from batonworks.hub.planning.policy import PolicyRefused


def playbook(pb_id: str, when: str) -> Playbook:
    return Playbook(pb_id, when, (), (), None, (), (), "")


PLAYBOOKS = {
    "log-errors": playbook("log-errors", "The user gives an rcid and wants to know why that request failed."),
    "source-search": playbook("source-search", "The user asks to search or count code in a source repository."),
}
TASK = "count the functions in the repository that split on a comma"


class PlanConfirmFakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class ChoicesTest(unittest.TestCase):
    def test_best_match_first_and_no_playbook_last(self) -> None:
        options = plan_confirm.choices(TASK, PLAYBOOKS)
        self.assertEqual(options[0][0], "source-search")
        self.assertEqual(options[-1][0], plan_confirm.NONE_CHOICE)
        self.assertEqual([option for option, _ in options], ["source-search", "log-errors", plan_confirm.NONE_CHOICE])

    def test_ties_keep_a_stable_order(self) -> None:
        options = plan_confirm.choices("zzzz", PLAYBOOKS)
        self.assertEqual([option for option, _ in options[:2]], ["log-errors", "source-search"])


class NeedsConfirmationTest(unittest.TestCase):
    def test_always_asks_for_every_task(self) -> None:
        self.assertTrue(plan_confirm.needs_confirmation("always", TASK, PLAYBOOKS))
        self.assertTrue(plan_confirm.needs_confirmation("always", "rcid abc", PLAYBOOKS))

    def test_off_never_asks(self) -> None:
        self.assertFalse(plan_confirm.needs_confirmation("off", "zzzz", PLAYBOOKS))

    def test_ambiguous_asks_unless_exactly_one_playbook_matches(self) -> None:
        self.assertFalse(plan_confirm.needs_confirmation("ambiguous", "search the repository for functions", PLAYBOOKS))
        self.assertTrue(plan_confirm.needs_confirmation("ambiguous", "zzzz", PLAYBOOKS))
        self.assertTrue(plan_confirm.needs_confirmation("ambiguous", "rcid and the repository code", PLAYBOOKS))


class ConfirmTokensTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = PlanConfirmFakeClock()
        self.tokens = plan_confirm.ConfirmTokens(600, clock=self.clock)
        self.token = self.tokens.issue(TASK, ["source-search", plan_confirm.NONE_CHOICE])

    def test_a_token_redeems_once_for_the_offered_choice(self) -> None:
        self.tokens.redeem(self.token, TASK, "source-search")
        with self.assertRaisesRegex(PolicyRefused, "already used"):
            self.tokens.redeem(self.token, TASK, "source-search")

    def test_no_playbook_is_a_choice_when_offered(self) -> None:
        self.tokens.redeem(self.token, TASK, plan_confirm.NONE_CHOICE)

    def test_a_choice_that_was_not_offered_is_refused(self) -> None:
        with self.assertRaisesRegex(PolicyRefused, "offered choices"):
            self.tokens.redeem(self.token, TASK, "log-errors")

    def test_a_token_for_another_task_is_refused(self) -> None:
        with self.assertRaisesRegex(PolicyRefused, "another task"):
            self.tokens.redeem(self.token, "something else entirely", "source-search")

    def test_surrounding_whitespace_does_not_change_the_task(self) -> None:
        self.tokens.redeem(self.token, f"  {TASK}  ", "source-search")

    def test_an_expired_token_is_refused(self) -> None:
        self.clock.now = 601
        with self.assertRaisesRegex(PolicyRefused, "expired"):
            self.tokens.redeem(self.token, TASK, "source-search")

    def test_an_unknown_or_missing_token_is_refused(self) -> None:
        for bogus in ("nope", None, 42):
            with self.assertRaisesRegex(PolicyRefused, "unknown"):
                self.tokens.redeem(bogus, TASK, "source-search")

    def test_expired_tokens_are_pruned_on_issue(self) -> None:
        self.clock.now = 601
        self.tokens.issue(TASK, ["source-search"])
        self.assertEqual(len(self.tokens._issued), 1)

    def test_execution_only_offer_preserves_profile_key_and_allows_no_playbooks(self) -> None:
        exec_token = self.tokens.issue(TASK, offered=None, profile_key="antigravity")
        offer = self.tokens.redeem(exec_token, TASK)
        self.assertEqual(offer.profile_key, "antigravity")
        self.assertIsNone(offer.playbooks)
        with self.assertRaisesRegex(PolicyRefused, "already used"):
            self.tokens.redeem(exec_token, TASK)


class OfferTextTest(unittest.TestCase):
    def test_the_offer_names_the_token_and_every_choice(self) -> None:
        text = plan_confirm.offer_text("tok123", plan_confirm.choices(TASK, PLAYBOOKS))
        self.assertIn("confirm_token: tok123", text)
        for choice in ("source-search", "log-errors", plan_confirm.NONE_CHOICE):
            self.assertIn(f"- {choice}:", text)


class SessionOfferTextTest(unittest.TestCase):
    def setUp(self) -> None:
        self.multi_profile = ClientProfile(
            key="antigravity",
            match=("antigravity", "agy"),
            modes=("multi_agent", "single_agent"),
            default_mode="multi_agent",
            mechanism="invoke_subagent",
            orchestrate_models=("pro", "inherit", "flash"),
            default_orchestrate_model="pro",
            execute_models=("flash", "flash_lite", "pro", "inherit"),
            default_execute_model="flash",
        )
        self.downgraded_profile = ClientProfile(
            key="antigravity",
            match=("antigravity",),
            modes=("single_agent",),
            default_mode="single_agent",
            mechanism="inline",
            orchestrate_models=("pro", "inherit"),
            default_orchestrate_model="pro",
            execute_models=("flash", "pro"),
            default_execute_model="flash",
        )
        self.default_profile = ClientProfile(
            key="default",
            match=(),
            modes=("single_agent",),
            default_mode="single_agent",
            mechanism="inline",
            orchestrate_models=("inherit",),
            default_orchestrate_model="inherit",
            execute_models=("inherit",),
            default_execute_model="inherit",
        )

    def test_renders_playbook_choices_and_execution_setup(self) -> None:
        text = plan_confirm.session_offer_text(
            "tok123",
            plan_confirm.choices(TASK, PLAYBOOKS),
            self.multi_profile,
            shared_service=True,
        )
        self.assertIn("confirm_token: tok123", text)
        self.assertIn("Playbook choices", text)
        self.assertIn("- source-search:", text)
        self.assertIn("Execution setup for client 'antigravity' (mechanism: invoke_subagent):", text)
        self.assertIn("- execution_mode: multi_agent (recommended), single_agent", text)
        self.assertIn("- orchestrate_model (planning, user confirmation, synthesis): pro (recommended), inherit, flash", text)
        self.assertIn("- execute_model (fast subagent stages when multi_agent): flash (recommended), flash_lite, pro, inherit", text)

    def test_renders_isolated_stdio_note_when_shared_service_is_false(self) -> None:
        text = plan_confirm.session_offer_text(
            "tok123",
            None,
            self.downgraded_profile,
            shared_service=False,
        )
        self.assertNotIn("Playbook choices", text)
        self.assertIn("- execution_mode: single_agent (recommended)", text)
        self.assertNotIn("- execute_model", text)
        self.assertIn("multi_agent requires the shared service; only single_agent is available on isolated stdio.", text)

    def test_renders_tip_when_profile_has_no_choices_and_known_clients_present(self) -> None:
        text = plan_confirm.session_offer_text(
            "tok123",
            plan_confirm.choices(TASK, PLAYBOOKS),
            self.default_profile,
            known_clients=["antigravity", "claude-code"],
        )
        self.assertIn("Tip: if running inside [antigravity, claude-code], pass client='<id>' to confirm its model options.", text)


if __name__ == "__main__":
    unittest.main()
