"""The `kb` and `flow` settings sections, and the old `jobs.*` keys as aliases (spec 011 T048)."""
from __future__ import annotations

import unittest

from batonworks.core.config import ConfigError
from batonworks.core.settings import FlowSettings, KbSettings, Settings, parse_settings


class KbAndFlowSettingsTest(unittest.TestCase):
    def test_defaults_are_no_looser_than_todays_job_limits(self) -> None:
        flow, jobs = Settings().flow, Settings().jobs
        self.assertEqual((flow.max_seconds, flow.max_calls, flow.max_rounds_per_agent),
                         (jobs.max_job_seconds, jobs.max_child_calls, jobs.specialist_max_rounds))
        self.assertEqual((flow.review_rounds, flow.gate_wait_minutes), (2, 30.0))
        self.assertEqual((Settings().kb.max_file_bytes, Settings().kb.search_limit, Settings().kb.read_lines),
                         (262144, 10, 200))

    def test_camel_case_keys_set_each_value(self) -> None:
        settings = parse_settings({
            "kb": {"maxFileBytes": 1024, "searchLimit": 5, "readLines": 50},
            "flow": {"maxSeconds": 120, "maxCalls": 9, "maxRoundsPerAgent": 3, "reviewRounds": 0, "gateWaitMinutes": 1.5},
        })
        self.assertEqual(settings.kb, KbSettings(max_file_bytes=1024, search_limit=5, read_lines=50))
        self.assertEqual(settings.flow, FlowSettings(120, 9, 3, 0, 1.5))

    def test_old_job_keys_are_aliases_of_the_flow_keys(self) -> None:
        settings = parse_settings({"jobs": {"maxJobSeconds": 300, "maxChildCalls": 12, "specialistMaxRounds": 4}})
        self.assertEqual((settings.flow.max_seconds, settings.flow.max_calls, settings.flow.max_rounds_per_agent),
                         (300, 12, 4))
        self.assertEqual(settings.jobs.max_job_seconds, 300)  # the old section keeps its own value

    def test_a_flow_key_wins_over_its_job_alias(self) -> None:
        settings = parse_settings({"jobs": {"maxChildCalls": 12}, "flow": {"maxCalls": 20}})
        self.assertEqual(settings.flow.max_calls, 20)

    def test_a_job_key_with_no_alias_changes_no_flow_value(self) -> None:
        self.assertEqual(parse_settings({"jobs": {"maxActive": 5}}).flow, FlowSettings())

    def test_bad_values_name_the_key(self) -> None:
        cases = {
            r"settings\.flow\.reviewRounds must be at least 0": {"flow": {"reviewRounds": -1}},
            r"settings\.flow\.maxCalls must be a whole number": {"flow": {"maxCalls": 2.5}},
            r"settings\.flow\.gateWaitMinutes must be positive": {"flow": {"gateWaitMinutes": 0}},
            r"settings\.kb\.maxFileBytes must be positive": {"kb": {"maxFileBytes": 0}},
            r"settings\.kb\.searchLimit must be between 1 and 20": {"kb": {"searchLimit": 21}},
            r"settings\.kb\.readLines must be between 1 and 400": {"kb": {"readLines": 401}},
            r"Unknown setting: settings\.flow\.maxMinutes": {"flow": {"maxMinutes": 5}},
        }
        for message, raw in cases.items():
            with self.subTest(message), self.assertRaisesRegex(ConfigError, message):
                parse_settings(raw)

    def test_a_job_alias_with_a_bad_value_is_refused_under_the_job_name(self) -> None:
        with self.assertRaisesRegex(ConfigError, r"settings\.jobs\.maxChildCalls"):
            parse_settings({"jobs": {"maxChildCalls": -3}})


if __name__ == "__main__":
    unittest.main()
