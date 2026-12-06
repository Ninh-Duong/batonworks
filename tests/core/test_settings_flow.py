"""The `kb` and `flow` settings sections; the old `jobs.*` keys no longer feed `flow.*` (spec 011 T048, spec 013)."""
from __future__ import annotations

import unittest

from batonworks.core.config import ConfigError
from batonworks.core.settings import FlowSettings, KbSettings, Settings, parse_settings


class KbAndFlowSettingsTest(unittest.TestCase):
    def test_the_flow_defaults_are_the_old_job_limits(self) -> None:
        flow = Settings().flow
        self.assertEqual((flow.max_seconds, flow.max_calls, flow.max_rounds_per_agent), (900, 30, 8))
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

    def test_the_old_job_limit_keys_are_retired_and_feed_no_flow_key(self) -> None:
        raw = {"jobs": {"maxJobSeconds": 300, "maxChildCalls": 12, "specialistMaxRounds": 4}}
        with self.assertLogs("batonworks.core.settings", "WARNING") as logs:
            settings = parse_settings(raw)
        self.assertEqual(settings.flow, FlowSettings())
        self.assertEqual(len(logs.records), 3)

    def test_max_child_calls_is_retired_and_changes_no_flow_value(self) -> None:
        with self.assertLogs("batonworks.core.settings", "WARNING") as logs:
            settings = parse_settings({"jobs": {"maxChildCalls": -3}, "flow": {"maxCalls": 20}})
        self.assertEqual(logs.records[0].getMessage(), "setting jobs.maxChildCalls is no longer used; remove it")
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


if __name__ == "__main__":
    unittest.main()
