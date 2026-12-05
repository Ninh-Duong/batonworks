"""Investigation readiness: jobs need an encrypting store, and each provider needs its SDK package installed."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from batonworks.core.projects import ProjectConfig
from batonworks.core.security import dpapi
from batonworks.core.security.dpapi import WINDOWS_ONLY_MESSAGE, DPAPIProtector
from batonworks.flow.compat_jobs import CompatJobs
from batonworks.flow.store import JobStore
from batonworks.llm import providers
from batonworks.llm.config import AGENT_NAMES, AgentConfig
from batonworks.llm.providers import create_provider
from tests.helpers.legacy_jobs import insert_legacy_job


class _PlainProtector:
    available = True

    def protect(self, data: bytes) -> bytes:
        return data

    def unprotect(self, data: bytes) -> bytes:
        return data


def _agents(provider: str | None = None) -> dict[str, AgentConfig]:
    return {name: AgentConfig(name, provider, "example-model" if provider else None, "test-key" if provider else None,
                              runner="codex" if provider and name == "writer" else None) for name in AGENT_NAMES}


class _JobsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def jobs(self, protector, agents: dict[str, AgentConfig] | None = None) -> CompatJobs:
        store = JobStore(Path(self.tmp.name) / "jobs.sqlite3", protector=protector)
        self.addCleanup(store.close)
        return CompatJobs(engine=None, store=store, execute_write=AsyncMock(), agents=agents or _agents(),
                          projects={"orders": ProjectConfig("orders", ("dev",), default_env="dev")})


class WindowsOnlyJobsTest(_JobsCase):
    def test_jobs_fail_fast_off_windows_with_a_clear_message(self) -> None:
        with patch.object(dpapi, "os", SimpleNamespace(name="posix")):
            jobs = self.jobs(DPAPIProtector())
            self.assertFalse(jobs.store.encryption_available)
            result = asyncio.run(jobs.call_tool("hub__submit_issue", {"project": "orders", "question": "why?"}))
            status = jobs.agent_status()

        self.assertTrue(result.is_error)
        self.assertEqual(result.content[0].text, WINDOWS_ONLY_MESSAGE)
        self.assertEqual(jobs.store.list_runs(), [])
        self.assertEqual(list(status), list(AGENT_NAMES))
        self.assertEqual({entry["unavailable"] for entry in status.values()}, {"windows-only"})
        self.assertEqual({entry["reason"] for entry in status.values()}, {WINDOWS_ONLY_MESSAGE})
        self.assertFalse(any(entry["configured"] for entry in status.values()))

    def test_protector_availability_follows_the_platform(self) -> None:
        with patch.object(dpapi, "os", SimpleNamespace(name="nt")):
            self.assertTrue(DPAPIProtector().available)
        with patch.object(dpapi, "os", SimpleNamespace(name="posix")):
            self.assertFalse(DPAPIProtector().available)

    def test_default_job_store_encrypts_off_windows_with_fernet_fallback(self) -> None:
        with patch.object(dpapi, "dpapi_available", return_value=False):
            store = JobStore(Path(self.tmp.name) / "posix.sqlite3")
            self.addCleanup(store.close)
            self.assertTrue(store.encryption_available)
            job_id = insert_legacy_job(store, project="orders", question="posix test")
            store.save_summary(job_id, "posix summary")
            self.assertEqual(store.get_job(job_id)["summary"], "posix summary")
            raw = store._connection.execute("SELECT request_blob FROM jobs WHERE job_id=?", (job_id,)).fetchone()[0]
            self.assertNotIn(b"posix test", raw)
            self.assertIn("posix test", store.protector.unprotect(raw).decode("utf-8"))


class ProviderPackageTest(_JobsCase):
    def test_missing_package_is_reported_instead_of_failing_later(self) -> None:
        with patch.object(providers.importlib.util, "find_spec", return_value=None):
            self.assertFalse(providers.provider_package_installed("openai"))
            with self.assertRaisesRegex(ValueError, providers.PACKAGE_MISSING_MESSAGE):
                create_provider(AgentConfig("runtime", "openai", "example-model", "test-key"))
            status = self.jobs(_PlainProtector(), _agents("openai")).agent_status()

        self.assertEqual({entry["unavailable"] for entry in status.values()}, {"package-missing"})
        self.assertEqual({entry["reason"] for entry in status.values()}, {providers.PACKAGE_MISSING_MESSAGE})

    def test_installed_package_is_ready_and_unknown_or_broken_parents_are_not(self) -> None:
        self.assertFalse(providers.provider_package_installed("unknown"))
        with patch.object(providers.importlib.util, "find_spec", side_effect=ModuleNotFoundError("google")):
            self.assertFalse(providers.provider_package_installed("gemini"))
        with patch.object(providers.importlib.util, "find_spec", return_value=object()):
            status = self.jobs(_PlainProtector(), _agents("anthropic")).agent_status()
        self.assertEqual({(entry["configured"], entry["unavailable"]) for entry in status.values()}, {(True, None)})

    def test_an_unconfigured_agent_says_so_and_is_not_blamed_on_the_platform(self) -> None:
        status = self.jobs(_PlainProtector()).agent_status()
        self.assertEqual({(entry["configured"], entry["unavailable"]) for entry in status.values()}, {(False, None)})
        self.assertEqual(status["planner"], {"provider": None, "model": None, "configured": False, "unavailable": None, "reason": None})

    def test_opencode_provider_is_created_with_custom_or_default_base_url(self) -> None:
        with patch.object(providers.importlib.util, "find_spec", return_value=object()):
            created = create_provider(AgentConfig("runtime", "opencode", "example-model", "test-key", "https://example.com/v1"))
        self.assertIsInstance(created, providers.OpenCodeProvider)
        self.assertEqual(created.base_url, "https://example.com/v1")


if __name__ == "__main__":
    unittest.main()
