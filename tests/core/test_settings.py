from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import fields
from pathlib import Path
from unittest.mock import patch

from batonworks.core import config
from batonworks.core.config import ConfigError
from batonworks.core.settings import (
    RETIRED_SETTINGS, BatchSettings, BitnetSettings, JobSettings, PolicySettings, Settings, load_settings, parse_settings,
)


class SettingsTest(unittest.TestCase):
    def test_an_empty_block_keeps_every_default(self) -> None:
        self.assertEqual(parse_settings({}), Settings())
        self.assertEqual(Settings().http.port, 8765)
        self.assertEqual(Settings().flow.max_seconds, 900)
        self.assertEqual(Settings().jobs.max_window_hours, 168)
        self.assertEqual(Settings().bitnet.port, 8766)
        self.assertEqual(Settings().bitnet.condense_min_chars, 9000)
        self.assertEqual((Settings().children.max_concurrent_calls, Settings().children.probe_timeout_seconds), (4, 15.0))
        self.assertEqual(Settings().protocol.progress_heartbeat_seconds, 5.0)
        self.assertEqual(Settings().flow.planner_timeout_seconds, 90.0)
        self.assertEqual(Settings().bridge.read_timeout_seconds, 360.0)
        self.assertEqual(Settings().batch.pack_chars, 9500)

    def test_browser_pairing_settings_are_removed(self) -> None:
        self.assertFalse(hasattr(Settings(), "dashboard"))
        for value in ({"pairingSeconds": 120}, 12):
            with self.subTest(value=value), self.assertLogs("batonworks.core.settings", "WARNING") as logs:
                self.assertEqual(parse_settings({"dashboard": value}), Settings())
            self.assertEqual([record.getMessage() for record in logs.records],
                             ["setting group dashboard is no longer used; remove it"])

    def test_camel_case_keys_override_only_what_they_name(self) -> None:
        settings = parse_settings({
            "http": {"port": 9000, "shutdownDrainSeconds": 5},
            "jobs": {"maxActive": 3, "retentionDays": 7, "maxWindowHours": 72},
            "batch": {"maxCalls": 4},
            "logs": {"backups": 0},
            "bitnet": {"condenseMinChars": 8000, "threads": 0},
        })
        self.assertEqual((settings.http.port, settings.http.shutdown_drain_seconds), (9000, 5.0))
        self.assertIsInstance(settings.http.shutdown_drain_seconds, float)
        self.assertEqual(settings.jobs, JobSettings(max_active=3, retention_days=7, max_window_hours=72))
        self.assertEqual(settings.batch, BatchSettings(max_calls=4))
        self.assertEqual(settings.logs.backups, 0)
        self.assertEqual(settings.bitnet, BitnetSettings(condense_min_chars=8000, threads=0))

    def test_typos_and_bad_values_stop_the_hub_naming_the_key(self) -> None:
        cases = {
            "Unknown settings group: htpp": {"htpp": {}},
            "Unknown setting: settings.jobs.maxActiv": {"jobs": {"maxActiv": 3}},
            "Unknown setting: settings.bitnet.foo": {"bitnet": {"foo": 1}},
            "settings.http must be an object": {"http": 8765},
            "settings.jobs.maxActive must be a whole number": {"jobs": {"maxActive": 2.5}},
            "settings.cache.maxEntries must be a whole number": {"cache": {"maxEntries": True}},
            "settings.batch.timeoutSeconds must be a number": {"batch": {"timeoutSeconds": "120"}},
            "settings.http.port must be between 1024 and 65535": {"http": {"port": 80}},
            "settings.bitnet.port must be between 1024 and 65535": {"bitnet": {"port": 80}},
            "settings.batch.maxCalls must be at least 2": {"batch": {"maxCalls": 1}},
            "settings.flow.maxSeconds must be positive": {"flow": {"maxSeconds": 0}},
            "settings.children.reconnectMaxSeconds must be a number": {"children": {"reconnectMaxSeconds": float("inf")}},
        }
        for message, raw in cases.items():
            with self.subTest(message), self.assertRaisesRegex(ConfigError, message.replace(".", r"\.")):
                parse_settings(raw)

    def test_the_block_is_read_from_the_hub_config_in_use(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            with patch.object(config, "PRIVATE_ROOT", root), patch.dict(config.os.environ, {}, clear=False):
                config.os.environ.pop("BATONWORKS_CONFIG", None)
                self.assertEqual(load_settings(root / "hub.json"), Settings())  # no file: defaults
                (root / "hub.json").write_text("\uFEFF" + json.dumps({"version": 1, "settings": {"jobs": {"maxActive": 5}}}),
                                               encoding="utf-8")
                self.assertEqual(load_settings(root / "hub.json").jobs.max_active, 5)
                (root / "hub.json").write_text(json.dumps({"version": 1, "settings": []}), encoding="utf-8")
                with self.assertRaises(ConfigError):
                    load_settings(root / "hub.json")

    def test_the_standards_alignment_keys_have_their_defaults(self) -> None:
        settings = Settings()
        self.assertEqual((settings.bridge.presence_retry_seconds, settings.bridge.connect_timeout_seconds), (5.0, 60.0))
        self.assertEqual(settings.protocol.validate_arguments, "warn")
        self.assertEqual(settings.protocol.list_changed_debounce_seconds, 1.0)
        self.assertEqual(settings.protocol.tools_list_ttl_ms, 0)
        self.assertEqual((settings.security.tool_pin_mode, settings.security.max_description_chars), ("warn", 4096))
        self.assertEqual(settings.children.startup_wait_seconds, 10.0)
        self.assertEqual(settings.policy.repeat_after_seconds, 0.0)
        self.assertEqual(settings.jobs.coordinator_seconds, 90.0)
        self.assertEqual(settings.flow.max_rounds_per_agent, 8)
        self.assertEqual(settings.jobs.tool_result_chars, 6000)
        self.assertEqual(settings.jobs.context_chars, 48000)
        self.assertIs(settings.jobs.prompt_cache, True)
        self.assertEqual(settings.bitnet.full_result_max_bytes, 33554432)

    def test_new_keys_accept_their_documented_ranges(self) -> None:
        settings = parse_settings({
            "protocol": {
                "validateArguments": "enforce", "toolExposure": "planned",
                "listChangedDebounceSeconds": 0, "toolsListTtlMs": 0,
            },
            "security": {"toolPinMode": "enforce", "maxDescriptionChars": 512, "redactResults": False},
            "policy": {"repeatAfterSeconds": 0, "workflowLockTimeoutSeconds": 12.5},
            "jobs": {"promptCache": False, "contextChars": 1000},
            "bitnet": {"fullResultMaxBytes": 1024},
        })
        self.assertEqual(settings.protocol.validate_arguments, "enforce")
        self.assertEqual(settings.protocol.tool_exposure, "planned")
        self.assertEqual(settings.security.tool_pin_mode, "enforce")
        self.assertIs(settings.security.redact_results, False)
        self.assertEqual(settings.policy.workflow_lock_timeout_seconds, 12.5)
        self.assertIs(settings.jobs.prompt_cache, False)
        self.assertEqual(settings.security.max_description_chars, 512)
        self.assertEqual(settings.bitnet.full_result_max_bytes, 1024)
        self.assertEqual(Settings().protocol.tool_exposure, "all")
        self.assertIs(Settings().security.redact_results, True)
        self.assertEqual(Settings().policy.workflow_lock_timeout_seconds, 180.0)
        self.assertEqual(Settings().policy.confirm_execution, "always")
        self.assertEqual(parse_settings({"policy": {"confirmExecution": "always"}}).policy.confirm_execution, "always")
        self.assertEqual(parse_settings({"policy": {"confirmExecution": "off"}}).policy.confirm_execution, "off")

    def test_new_keys_refuse_bad_values_naming_the_key(self) -> None:
        cases = {
            "settings.jobs.promptCache must be true or false": {"jobs": {"promptCache": "yes"}},
            "settings.security.redactResults must be true or false": {"security": {"redactResults": "yes"}},
            "settings.protocol.validateArguments must be one of: off, warn, enforce": {
                "protocol": {"validateArguments": "block"},
            },
            "settings.protocol.toolExposure must be one of: all, planned": {
                "protocol": {"toolExposure": "lazy"},
            },
            "settings.security.toolPinMode must be one of: off, warn, enforce": {"security": {"toolPinMode": "block"}},
            "settings.policy.confirmExecution must be one of: always, off": {"policy": {"confirmExecution": "ambiguous"}},
            "settings.policy.workflowLockTimeoutSeconds must be positive": {
                "policy": {"workflowLockTimeoutSeconds": 0},
            },
            "settings.protocol.toolsListTtlMs must be at least 0": {"protocol": {"toolsListTtlMs": -1}},
            "settings.protocol.progressHeartbeatSeconds must be at least 0": {"protocol": {"progressHeartbeatSeconds": -1}},
            "settings.policy.repeatAfterSeconds must be at least 0": {"policy": {"repeatAfterSeconds": -0.5}},
            "settings.children.startupWaitSeconds must be positive": {"children": {"startupWaitSeconds": 0}},
            "settings.flow.plannerTimeoutSeconds must be positive": {"flow": {"plannerTimeoutSeconds": 0}},
            "settings.bridge.readTimeoutSeconds must be positive": {"bridge": {"readTimeoutSeconds": 0}},
            "settings.children.maxConcurrentCalls must be positive": {"children": {"maxConcurrentCalls": 0}},
            "settings.children.probeTimeoutSeconds must be positive": {"children": {"probeTimeoutSeconds": 0}},
            "settings.bridge.connectTimeoutSeconds must be a number": {"bridge": {"connectTimeoutSeconds": "60"}},
        }
        for message, raw in cases.items():
            with self.subTest(message), self.assertRaisesRegex(ConfigError, message.replace(".", r"\.")):
                parse_settings(raw)


class RetiredSettingsTest(unittest.TestCase):
    LOGGER = "batonworks.core.settings"

    def test_every_retired_key_loads_with_defaults_and_a_warning_that_names_only_the_key(self) -> None:
        for group, keys in RETIRED_SETTINGS.items():
            for key in keys:
                with self.subTest(setting=f"{group}.{key}"), self.assertLogs(self.LOGGER, "WARNING") as logs:
                    self.assertEqual(parse_settings({group: {key: 987654}}), Settings())
                self.assertEqual(len(logs.records), 1)
                message = logs.records[0].getMessage()
                self.assertEqual(message, f"setting {group}.{key} is no longer used; remove it")
                self.assertNotIn("987654", message)

    def test_the_retired_keys_load_from_a_hub_config_file_beside_live_ones(self) -> None:
        raw = {"jobs": {"maxQueued": 5, "approvalCodeMinutes": "soon", "coordinatorSummaryChars": 1, "maxActive": 3},
               "bitnet": {"summaryInputChars": 1, "summaryOutputTokens": 2, "summaryTimeoutSeconds": 3, "threads": 2}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "hub.json").write_text(json.dumps({"version": 1, "settings": raw}), encoding="utf-8")
            with patch.object(config, "PRIVATE_ROOT", root), self.assertLogs(self.LOGGER, "WARNING") as logs:
                settings = load_settings(root / "hub.json")
        self.assertEqual(settings, Settings(jobs=JobSettings(max_active=3), bitnet=BitnetSettings(threads=2)))
        self.assertEqual(len(logs.records), 6)

    def test_a_config_without_retired_keys_logs_nothing(self) -> None:
        with self.assertNoLogs(self.LOGGER, "WARNING"):
            parse_settings({"jobs": {"maxActive": 3}, "bitnet": {"threads": 2}})

    def test_an_unknown_or_misspelled_key_still_fails_even_beside_a_retired_one(self) -> None:
        cases = {
            "Unknown setting: settings.jobs.maxQueue": {"jobs": {"maxQueued": 5, "maxQueue": 5}},
            "Unknown setting: settings.bitnet.summaryChars": {"bitnet": {"summaryInputChars": 1, "summaryChars": 1}},
        }
        for message, raw in cases.items():
            with self.subTest(message), self.assertRaisesRegex(ConfigError, message.replace(".", r"\.")), \
                    self.assertLogs(self.LOGGER, "WARNING"):
                parse_settings(raw)

    def test_a_retired_key_is_accepted_only_in_its_own_group(self) -> None:
        with self.assertRaisesRegex(ConfigError, r"Unknown setting: settings\.http\.maxQueued"):
            parse_settings({"http": {"maxQueued": 5}})
        with self.assertRaisesRegex(ConfigError, r"Unknown setting: settings\.bitnet\.maxQueued"):
            parse_settings({"bitnet": {"maxQueued": 5}})

    def test_other_validation_is_unchanged_beside_a_retired_key(self) -> None:
        with self.assertRaisesRegex(ConfigError, r"settings\.jobs\.maxActive must be a whole number"), \
                self.assertLogs(self.LOGGER, "WARNING"):
            parse_settings({"jobs": {"maxQueued": 5, "maxActive": 2.5}})

    def test_the_removed_fields_no_longer_exist(self) -> None:
        removed = {JobSettings: ("max_queued", "approval_code_minutes", "coordinator_summary_chars", "max_child_calls",
                                 "specialist_max_rounds", "max_job_seconds"),
                   PolicySettings: ("workflow_initial_window_seconds",),
                   BitnetSettings: ("summary_input_chars", "summary_output_tokens", "summary_timeout_seconds")}
        for cls, names in removed.items():
            present = {item.name for item in fields(cls)}
            for name in names:
                with self.subTest(field=f"{cls.__name__}.{name}"):
                    self.assertNotIn(name, present)
                    self.assertFalse(hasattr(cls(), name))
        # the readers' own coordinator keys stay
        self.assertEqual(JobSettings().coordinator_input_chars, 12000)


if __name__ == "__main__":
    unittest.main()
