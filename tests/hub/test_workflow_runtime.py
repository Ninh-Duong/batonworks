from __future__ import annotations

import asyncio
import json
import re
from dataclasses import replace
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from mcp.types import CallToolRequestParams, CallToolResult, ImageContent, TextContent

from tests.helpers.workflow import call, create_plan, runtime_fixture
from batonworks.core.client_profiles import load_client_profiles
from batonworks.hub.planning.workflow_runtime import WORKFLOW_META, workflow_tool
from batonworks.hub.planning.policy import PlanBook
from batonworks.hub.results.full_results import FullResultStore
from batonworks.core.settings import PolicySettings, Settings


class WorkflowRuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.runtime, self.client = runtime_fixture(Path(self.tmp.name))
        self.pid = await create_plan(self.runtime)

    async def child(self, name, **arguments):
        return await call(self.runtime, name, {"hub_plan_id": self.pid, **arguments})

    async def operation(self, action="status", **arguments):
        return await self.child("hub__workflow", action=action, **arguments)

    def receipt(self, result):
        self.assertFalse(result.is_error, result.content)
        return result.meta[WORKFLOW_META]["receipt_id"]

    async def listed(self, decision="cache_miss"):
        ref = self.receipt(await self.child("logs__list_ai_context_snapshots", env="dev"))
        result = await self.operation("report", decision=decision, refs=[ref])
        self.assertFalse(result.is_error, result.content)
        return ref

    def log_args(self):
        w = self.runtime.plans.get(self.pid).workflow
        return {"env": "dev", "organization": "org", "stream": "stream", "field": "request_id", "rcid": "request-1",
                "from": w.window[0].isoformat(), "to": w.window[1].isoformat(), "limit": 50}

    async def test_full_cache_only_flow(self):
        self.assertEqual(workflow_tool().name, "hub__workflow")
        await self.listed("cache_hit")
        result = await self.child("logs__read_ai_context", snapshot="cache-1", file="SUMMARY.lhub")
        ref = self.receipt(result)
        reported = await self.operation("report", decision="findings", refs=[ref], needs_source=False)
        self.assertFalse(reported.is_error)
        finished = await self.operation("finish", outcome="supported", refs=[ref])
        self.assertEqual(json.loads(finished.content[0].text)["outcome"], "supported")
        self.assertEqual([name for name, _ in self.client.calls], ["list_ai_context_snapshots", "read_ai_context"])
        status = await self.operation()
        self.assertEqual(json.loads(status.content[0].text)["stage"], "finished")

    async def test_order_scope_and_whole_batch_refusal(self):
        denied = await self.child("logs__find_openobserve_logs_by_rcid", **self.log_args())
        self.assertTrue(denied.is_error)
        batch = await self.child("hub__batch", calls=[
            {"tool": "logs__list_ai_context_snapshots", "arguments": {"env": "dev"}},
            {"tool": "logs__find_openobserve_logs_by_rcid", "arguments": self.log_args()}])
        self.assertTrue(batch.is_error)
        self.assertEqual(self.client.calls, [])
        await self.listed()
        bad_scope = await self.child("logs__find_openobserve_logs_by_rcid", **{**self.log_args(), "rcid": "other"})
        self.assertTrue(bad_scope.is_error)
        result = await self.child("logs__find_openobserve_logs_by_rcid", **self.log_args())
        ref = self.receipt(result)
        self.assertFalse((await self.operation("report", decision="findings", refs=[ref], needs_source=True)).is_error)
        self.assertTrue((await self.child("source__read", project="orders")).is_error)
        search = self.receipt(await self.child("source__search", project="orders", query="failure"))
        self.assertFalse((await self.operation("report", decision="source_found", refs=[search])).is_error)
        read = self.receipt(await self.child("source__read", project="orders", path="app.py"))
        self.assertFalse((await self.operation("report", decision="source_read", refs=[read])).is_error)
        self.assertFalse((await self.operation("finish", outcome="supported", refs=[read])).is_error)

    async def test_failure_retry_and_cross_plan_references(self):
        self.client.failure = True
        result = await self.child("logs__list_ai_context_snapshots", env="dev")
        ref = result.meta[WORKFLOW_META]["receipt_id"]
        self.assertTrue(result.is_error)
        self.assertTrue((await self.operation("report", decision="cache_miss", refs=[ref])).is_error)
        self.assertTrue((await self.operation("report", decision="cache_miss", refs=["fake"])).is_error)
        self.assertTrue((await self.operation("finish", outcome="supported", refs=[])).is_error)
        await self.child("logs__list_ai_context_snapshots", env="dev")
        self.assertTrue((await self.child("logs__list_ai_context_snapshots", env="dev")).is_error)
        self.assertEqual(len(self.client.calls), 2)
        other = await create_plan(self.runtime)
        self.assertTrue((await call(self.runtime, "hub__workflow", {
            "hub_plan_id": other, "action": "report", "decision": "cache_miss", "refs": [ref]})).is_error)
        self.assertFalse((await self.operation("report", decision="access_blocked", refs=[ref])).is_error)
        self.assertFalse((await self.operation("finish", outcome="blocked", refs=[ref])).is_error)

    async def test_busy_and_cancellation_release_lock(self):
        self.runtime.settings = Settings(
            policy=PolicySettings(mode="enforce", confirm_playbook="off", confirm_execution="off",
                                  workflow_lock_timeout_seconds=0.05),
        )
        entered, release = asyncio.Event(), asyncio.Event()

        async def slow(*args, **kwargs):
            entered.set()
            await asyncio.wait_for(release.wait(), 2)
            return CallToolResult(content=[])

        self.client.call_tool = slow
        task = asyncio.create_task(self.child("logs__list_ai_context_snapshots", env="dev"))
        await asyncio.wait_for(entered.wait(), 2)
        for refused in (await self.operation("finish", outcome="blocked"),
                        await self.child("logs__list_ai_context_snapshots", env="dev"),
                        await self.child("hub__batch", calls=[])):
            self.assertTrue(refused.is_error)
            self.assertIn("Retry after 5 s.", refused.content[0].text)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
        w = self.runtime.plans.get(self.pid).workflow
        self.assertFalse(w.lock.locked())
        self.assertEqual(next(iter(w.receipts.values())).outcome, "cancelled")

    async def test_parallel_workflow_reads_queue_cleanly_without_refusal(self):
        await self.listed("cache_hit")

        async def delayed_call(name, arguments, **kwargs):
            await asyncio.sleep(0.03)
            self.client.calls.append((name, arguments))
            return CallToolResult(content=[TextContent(type="text", text=f"ok:{arguments.get('file')}")])

        self.client.call_tool = delayed_call
        r1, r2 = await asyncio.gather(
            self.child("logs__read_ai_context", snapshot="cache-1", file="A.lhub"),
            self.child("logs__read_ai_context", snapshot="cache-1", file="B.lhub"),
        )
        self.assertFalse(r1.is_error, r1.content)
        self.assertFalse(r2.is_error, r2.content)
        self.assertEqual(self.runtime.plans.get(self.pid).workflow.refusals, 0)

    async def test_batch_metadata_condensation_and_shape(self):
        await self.listed("cache_hit")
        self.runtime.enable_core_condenser()
        self.client.result = CallToolResult(content=[TextContent(type="text", text="x " * 12000)],
                                             **{"_meta": {"child": "kept"}})
        result = await self.child("hub__batch", calls=[
            {"tool": "logs__read_ai_context", "arguments": {"snapshot": "c", "file": "a"}},
            {"tool": "logs__read_ai_context", "arguments": {"snapshot": "c", "file": "b"}}])
        self.assertFalse(result.is_error, result.content)
        self.assertEqual(set(result.meta[WORKFLOW_META]["items"]), {"1", "2"})
        w = self.runtime.plans.get(self.pid).workflow
        refs = [r for r in w.receipts.values() if r.stage == "cache_read"]
        self.assertEqual(len(refs), 2)
        self.assertTrue(all(r.result_id for r in refs))
        self.client.result = CallToolResult(content=[ImageContent(type="image", data="eA==", mime_type="image/png")],
                                             structured_content={"answer": 42})
        shaped = await self.child("logs__read_ai_context", snapshot="c", file="image")
        self.assertEqual(shaped.structured_content, {"answer": 42})
        self.assertIsInstance(shaped.content[0], ImageContent)
        self.assertIn(WORKFLOW_META, shaped.meta)

    async def test_expiry_eviction_and_invalid_input(self):
        self.runtime.full_results = FullResultStore(2, 1, clock=lambda: 2)
        expired = await self.child("hub__get_full_result", result_id="gone")
        self.assertTrue(expired.is_error)
        self.assertIn("do not replay automatically", expired.content[0].text)
        self.assertEqual(self.client.calls, [])
        self.assertTrue((await self.operation("report", decision="wrong")).is_error)
        self.runtime.plans = PlanBook(1)
        self.assertTrue((await self.operation()).is_error)
        self.assertTrue((await self.child("logs__list_ai_context_snapshots", env="dev")).is_error)

    async def test_invalid_pilot_and_non_enforcing_modes(self):
        invalid = await call(self.runtime, "hub__plan", {"task": "request", "playbook": "rcid-bug",
                                                        "project": "orders", "env": "dev"})
        self.assertFalse(invalid.is_error)
        self.assertIn('"stage": "awaiting_input"', invalid.content[0].text)
        for mode in ("warn", "off"):
            runtime, client = runtime_fixture(Path(self.tmp.name), mode)
            pid = await create_plan(runtime)
            self.assertIsNone(runtime.plans.get(pid).workflow)
            result = await call(runtime, "logs__list_ai_context_snapshots", {"hub_plan_id": pid, "env": "dev"})
            self.assertFalse(result.is_error)
            self.assertEqual(len(client.calls), 1)

    async def test_receipt_limit_rejects_batch_without_execution(self):
        await self.listed("cache_hit")
        self.runtime.plans.get(self.pid).workflow.max_receipts = 2
        result = await self.child("hub__batch", calls=[
            {"tool": "logs__read_ai_context", "arguments": {"snapshot": "c", "file": "a"}},
            {"tool": "logs__read_ai_context", "arguments": {"snapshot": "c", "file": "b"}}])
        self.assertTrue(result.is_error)
        self.assertEqual(len(self.client.calls), 1)

    async def test_a_continuation_does_not_ask_for_the_playbook_again(self):
        runtime, _ = runtime_fixture(Path(self.tmp.name))
        runtime.settings = Settings(policy=PolicySettings(mode="enforce", confirm_playbook="always", confirm_execution="off"))
        args = {"task": "Review PR", "playbook": "pr-review", "pr_url": "https://bitbucket.example.com/org/repo/pull-requests/1"}
        offer = await call(runtime, "hub__plan", args)
        token = re.search(r"confirm_token: (\S+?)\.?$", offer.content[0].text, re.M)[1]
        first = await call(runtime, "hub__plan", {**args, "confirm_token": token})
        pid = re.search(r'hub_plan_id="([^"]+)"', first.content[0].text)[1]
        again = await call(runtime, "hub__plan", {**args, "writes": ["jira__sync_ticket"], "continue_from": pid})
        self.assertFalse(again.is_error, again.content)
        self.assertIn("hub_plan_id=", again.content[0].text)
        self.assertNotIn("confirm_token", again.content[0].text)

    async def test_required_writes_disable_delegation_until_continued_with_writes(self):
        root = Path(self.tmp.name)
        runtime, _ = runtime_fixture(root)
        runtime.client_profiles = load_client_profiles(private_root=root)
        runtime.shared_service = True
        # Without its grant the playbook asks for the readers, like any playbook with a write-capable stage.
        runtime.playbooks = {**runtime.playbooks, "pr-review": replace(runtime.playbooks["pr-review"], granted_by=None, granted_writes=())}
        runtime.settings = Settings(
            policy=PolicySettings(mode="enforce", confirm_playbook="off", confirm_execution="off"),
        )
        ctx = SimpleNamespace(
            request_id="pr-exec",
            session=SimpleNamespace(client_params=SimpleNamespace(client_info=SimpleNamespace(name="Antigravity"))),
        )
        pr_url = "https://bitbucket.example.com/org/repo/pull-requests/1"
        plan_res = await runtime.call_tool(ctx, CallToolRequestParams(
            name="hub__plan",
            arguments={"task": "Review PR", "playbook": "pr-review", "pr_url": pr_url},
        ))
        self.assertFalse(plan_res.is_error, plan_res.content)
        pid = re.search(r'hub_plan_id="([^"]+)"', plan_res.content[0].text)[1]

        status_res = await runtime.call_tool(ctx, CallToolRequestParams(
            name="hub__workflow", arguments={"hub_plan_id": pid, "action": "status"},
        ))
        status = json.loads(status_res.content[0].text)
        self.assertEqual(status["active_stage"], "context")
        self.assertEqual(status["required_writes"], ["pr__get_pr_context_pack"])
        self.assertEqual(status["execution"]["active_tier"], "execute")
        self.assertIs(status["execution"]["delegate_stage"], False)

        cont_res = await runtime.call_tool(ctx, CallToolRequestParams(
            name="hub__plan",
            arguments={
                "task": "Review PR", "playbook": "pr-review", "pr_url": pr_url,
                "writes": ["pr__get_pr_context_pack"], "continue_from": pid,
            },
        ))
        self.assertFalse(cont_res.is_error, cont_res.content)
        cont_pid = re.search(r'hub_plan_id="([^"]+)"', cont_res.content[0].text)[1]
        cont_status_res = await runtime.call_tool(ctx, CallToolRequestParams(
            name="hub__workflow", arguments={"hub_plan_id": cont_pid, "action": "status"},
        ))
        cont_status = json.loads(cont_status_res.content[0].text)
        self.assertEqual(cont_status["required_writes"], [])
        self.assertIs(cont_status["execution"]["delegate_stage"], True)
        self.assertEqual(cont_status["execution"]["recommended_model"], "flash")
