"""The user journeys of the playbooks and their permission/scope boundaries, without upstream services."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from mcp.types import CallToolResult, TextContent

from tests.helpers.workflow import call, create_plan, runtime_fixture
from batonworks.hub.planning.workflow_runtime import WORKFLOW_META
from batonworks.hub.planning.workflow_definition import parse_definition, compile_definition, WorkflowDefinition
from batonworks.core.config import HUB_ROOT, PLAYBOOKS_ROOT, ConfigError


class PlaybookJourneysTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runtime, self.client = runtime_fixture(Path(self.temp.name))

    async def operation(self, pid, action="status", **values):
        return await call(self.runtime, "hub__workflow", {"hub_plan_id": pid, "action": action, **values})

    async def tool(self, pid, name, **arguments):
        return await call(self.runtime, name, {"hub_plan_id": pid, **arguments})

    def receipt(self, result):
        self.assertFalse(result.is_error, result.content)
        return result.meta[WORKFLOW_META]["receipt_id"]

    async def report(self, pid, decision, ref, **values):
        result = await self.operation(pid, "report", decision=decision, refs=[ref], **values)
        self.assertFalse(result.is_error, result.content)
        return json.loads(result.content[0].text)

    async def continuation(self, pid, writes, **extra):
        old = self.runtime.plans.get(pid)
        scope = (await self.operation(pid)).content[0].text
        args = {"task": old.task, "playbook": old.playbook.id, **json.loads(scope)["scope"],
                "writes": writes, "continue_from": pid, **extra}
        result = await call(self.runtime, "hub__plan", args)
        return result

    def plan_id(self, result):
        self.assertFalse(result.is_error, result.content)
        return re.search(r'hub_plan_id="([^"]+)"', result.content[0].text)[1]

    def data(self, **values):
        self.client.result = CallToolResult(content=[TextContent(type="text", text=json.dumps(values))])

    async def test_rcid_missing_time_then_related_service(self):
        pid = await create_plan(self.runtime, since=None, until=None)
        status = json.loads((await self.operation(pid)).content[0].text)
        self.assertEqual(status["stage"], "awaiting_input")
        self.assertIn("since", status["missing_inputs"])
        self.assertTrue((await self.tool(pid, "logs__list_ai_context_snapshots", env="dev")).is_error)
        supplied = await self.operation(pid, "provide_input", inputs={"since": "2026-11-22T00:00:00Z", "until": "2026-11-22T01:00:00Z"})
        self.assertFalse(supplied.is_error, supplied.content)
        ref = self.receipt(await self.tool(pid, "logs__list_ai_context_snapshots", env="dev"))
        await self.report(pid, "cache_miss", ref)
        args = self.logs(pid)
        unbound = await self.tool(pid, "logs__get_openobserve_service_logs", **args, service="orders-api", level="Error")
        self.assertTrue(unbound.is_error)  # the service is not in the plan yet
        ref = self.receipt(await self.tool(pid, "logs__find_openobserve_logs_by_rcid", **args))
        state = await self.report(pid, "no_errors", ref)
        self.assertEqual((state["active_stage"], state["missing_inputs"]), ("warnings", ["service"]))
        self.assertFalse((await self.operation(pid, "provide_input", inputs={"service": "orders-api"})).is_error)
        ref = self.receipt(await self.tool(pid, "logs__get_openobserve_service_logs", **args, service="orders-api", level="Warning"))
        await self.report(pid, "findings", ref, needs_source=False)
        self.assertFalse((await self.operation(pid, "finish", outcome="supported", refs=[ref])).is_error)

    def logs(self, pid):
        context = self.runtime.plans.get(pid).workflow.context
        return {"env": context["env"], "organization": context["organization"], "stream": context["stream"],
                "field": context["field"], "rcid": context.get("rcid", "request-1"),
                "from": context["since"], "to": context["until"], "limit": 50}

    async def test_service_select_group_request_and_source(self):
        pid = await create_plan(self.runtime, playbook="log-errors", rcid=None)
        ref = self.receipt(await self.tool(pid, "logs__list_ai_context_snapshots", env="dev"))
        await self.report(pid, "cache_miss", ref)
        window = {"from": "2026-11-22T00:00:00Z", "to": "2026-11-22T01:00:00Z"}
        self.assertTrue((await self.tool(pid, "logs__list_openobserve_services", env="dev", organization="org", stream="stream")).is_error)
        self.receipt(await self.tool(pid, "logs__list_openobserve_services", env="dev", organization="org", stream="stream", **window))
        self.assertFalse((await self.operation(pid, "provide_input", inputs={"service": "orders-api"})).is_error)
        args = self.logs(pid)
        args.pop("rcid")
        self.assertTrue((await self.tool(pid, "logs__get_openobserve_service_logs", **args, service="orders-api", level="Warning")).is_error)
        self.receipt(await self.tool(pid, "logs__get_openobserve_service_logs", **args, service="orders-api", level="Error"))
        self.assertTrue((await self.tool(pid, "logs__find_openobserve_logs_by_rcid", **self.logs(pid))).is_error)  # no rcid bound
        self.assertFalse((await self.operation(pid, "provide_input", inputs={"rcid": "request-1"})).is_error)
        ref = self.receipt(await self.tool(pid, "logs__find_openobserve_logs_by_rcid", **self.logs(pid)))
        await self.report(pid, "findings", ref, needs_source=True)
        self.data(matches=[{"path": "app.py", "line": 1}], total=1)
        self.receipt(await self.tool(pid, "source__search", project="orders", query="error"))
        self.assertTrue((await self.tool(pid, "source__read", project="orders", path="other.py")).is_error)
        ref = self.receipt(await self.tool(pid, "source__read", project="orders", path="app.py"))
        state = await self.report(pid, "answered", ref)
        self.assertEqual(state["active_stage"], "ready")

    async def test_a_cached_export_answers_without_a_log_search(self):
        pid = await create_plan(self.runtime)
        ref = self.receipt(await self.tool(pid, "logs__list_ai_context_snapshots", env="dev"))
        await self.report(pid, "cache_hit", ref)
        ref = self.receipt(await self.tool(pid, "logs__read_ai_context", env="dev", snapshot="s", file="rcid/request_id-request-1.lhub", limit=200))
        state = await self.report(pid, "sufficient", ref)
        self.assertEqual(state["active_stage"], "ready")
        self.assertFalse((await self.operation(pid, "finish", outcome="supported", refs=[ref])).is_error)
        self.assertEqual([name for name, _ in self.client.calls], ["list_ai_context_snapshots", "read_ai_context"])

    async def test_a_partial_cache_continues_in_the_logs_and_a_stack_trace_unlocks_the_code(self):
        pid = await create_plan(self.runtime)
        ref = self.receipt(await self.tool(pid, "logs__list_ai_context_snapshots", env="dev"))
        await self.report(pid, "cache_hit", ref)
        ref = self.receipt(await self.tool(pid, "logs__read_ai_context", env="dev", snapshot="s", file="SUMMARY.lhub"))
        self.assertEqual((await self.report(pid, "cache_insufficient", ref))["active_stage"], "logs")
        ref = self.receipt(await self.tool(pid, "logs__find_openobserve_logs_by_rcid", **self.logs(pid)))
        self.assertEqual((await self.report(pid, "need_source", ref))["active_stage"], "source")
        self.data(origin="api/orders.py:3", frames=[{"symbol": "Orders.Create", "path": "api/orders.py"}])
        self.receipt(await self.tool(pid, "source__locate", project="orders", text="Orders.Create"))
        self.receipt(await self.tool(pid, "source__read_symbol", project="orders", symbol="Orders.Create"))
        ref = self.receipt(await self.tool(pid, "source__read", project="orders", path="api/orders.py"))
        self.assertEqual((await self.report(pid, "answered", ref))["active_stage"], "ready")

    async def test_jira_refresh_permissions_and_no_replay(self):
        pid = await create_plan(self.runtime, playbook="jira-ticket-bug", issue_key="EX-1", rcid=None, since=None, until=None)
        self.client.result = CallToolResult(content=[TextContent(type="text", text="Ticket not cached")], is_error=True)
        result = await self.tool(pid, "jira__read_ticket", issue_key="EX-1")
        self.assertTrue(result.is_error)
        ref = result.meta[WORKFLOW_META]["receipt_id"]
        await self.report(pid, "cache_missing", ref)
        before = len(self.client.calls)
        self.assertTrue((await self.tool(pid, "jira__sync_ticket", issue_key="EX-1")).is_error)
        self.assertEqual(len(self.client.calls), before)
        next_pid = self.plan_id(await self.continuation(pid, ["jira__sync_ticket"]))
        self.assertEqual(len(self.client.calls), before)
        self.assertEqual(self.runtime.plans.get(pid).workflow.stage, "superseded")
        self.assertTrue((await self.tool(pid, "jira__read_ticket", issue_key="EX-1")).is_error)
        self.data(ticket="facts")
        self.assertTrue((await self.tool(next_pid, "jira__sync_ticket", issue_key="EX-1", force=True)).is_error)
        ref = self.receipt(await self.tool(next_pid, "jira__sync_ticket", issue_key="EX-1", force=False))
        await self.report(next_pid, "refreshed", ref)
        ref = self.receipt(await self.tool(next_pid, "jira__read_ticket", issue_key="EX-1"))
        await self.report(next_pid, "has_rcid", ref)
        state = json.loads((await self.operation(next_pid)).content[0].text)
        self.assertEqual(state["active_stage"], "log-errors.cache_list")
        self.assertIn("since", state["missing_inputs"])
        window = {"since": "2026-11-22T00:00:00Z", "until": "2026-11-22T01:00:00Z"}
        self.assertFalse((await self.operation(next_pid, "provide_input", inputs=window)).is_error)
        ref = self.receipt(await self.tool(next_pid, "logs__list_ai_context_snapshots", env="dev"))
        await self.report(next_pid, "cache_miss", ref)
        args = self.logs(next_pid)
        self.assertTrue((await self.tool(next_pid, "logs__find_openobserve_logs_by_rcid", **args)).is_error)  # the rcid is still missing
        self.assertFalse((await self.operation(next_pid, "provide_input", inputs={"rcid": args["rcid"]})).is_error)
        self.receipt(await self.tool(next_pid, "logs__find_openobserve_logs_by_rcid", **args))

    async def test_ticket_review_auto_syncs_missing_ticket_once(self):
        pid = await create_plan(self.runtime, playbook="ticket-review", issue_key="EX-1", project=None, env=None,
                                rcid=None, since=None, until=None)
        missing = CallToolResult(content=[TextContent(type="text", text="❌ EX-1 has no synced 'ticket.md'. Call jira_sync_ticket first.")], is_error=True)
        ok = CallToolResult(content=[TextContent(type="text", text="synced")])
        ticket = CallToolResult(content=[TextContent(type="text", text="ticket facts")])
        self.client.queue = [missing, ok, ticket]
        result = await self.tool(pid, "jira__read_ticket", issue_key="EX-1")
        ref = self.receipt(result)
        self.assertEqual([name for name, _ in self.client.calls], ["read_ticket", "sync_ticket", "read_ticket"])
        self.assertEqual(self.client.calls[1][1], {"issue_key": "EX-1", "force": False})
        state = await self.report(pid, "ticket_reviewed", ref)
        self.assertEqual(state["active_stage"], "confirm_sources")

    async def test_failed_auto_sync_is_not_retried(self):
        pid = await create_plan(self.runtime, playbook="ticket-review", issue_key="EX-1", project=None, env=None,
                                rcid=None, since=None, until=None)
        self.client.result = CallToolResult(content=[TextContent(type="text", text="Ticket not cached")], is_error=True)
        result = await self.tool(pid, "jira__read_ticket", issue_key="EX-1")
        self.assertTrue(result.is_error)
        self.assertEqual([name for name, _ in self.client.calls], ["read_ticket", "sync_ticket"])
        await self.report(pid, "cache_missing", result.meta[WORKFLOW_META]["receipt_id"])

    async def test_jira_ticket_read_does_not_require_log_targets(self):
        self.runtime.projects["orders"] = self.runtime.projects["orders"].__class__("orders", ("dev",), "dev")
        pid = await create_plan(self.runtime, playbook="jira-ticket-bug", issue_key="EX-1", rcid=None)
        ref = self.receipt(await self.tool(pid, "jira__read_ticket", issue_key="EX-1"))
        await self.report(pid, "has_service", ref)
        self.assertIn("log_target", json.loads((await self.operation(pid)).content[0].text)["missing_inputs"])

    async def test_access_error_cannot_be_treated_as_cache_miss(self):
        pid = await create_plan(self.runtime, playbook="jira-ticket-bug", issue_key="EX-1")
        self.client.result = CallToolResult(content=[TextContent(type="text", text="No access: not cached")], is_error=True)
        result = await self.tool(pid, "jira__read_ticket", issue_key="EX-1")
        ref = result.meta[WORKFLOW_META]["receipt_id"]
        self.assertTrue((await self.operation(pid, "report", decision="cache_missing", refs=[ref])).is_error)
        self.assertEqual(self.runtime.plans.get(pid).workflow.stage, "blocked")
        self.assertFalse((await self.operation(pid, "finish", outcome="blocked", refs=[ref])).is_error)
        self.assertTrue((await self.continuation(pid, ["jira__sync_ticket"])).is_error)

    async def pr_review(self, revision="one"):
        pid = await create_plan(self.runtime, playbook="pr-review", pr_url="https://example.com/pr/1",
                                project=None, env=None, rcid=None, since=None, until=None)
        self.assertIn("pr__get_pr_context_pack", json.loads((await self.operation(pid)).content[0].text)["required_writes"])
        denied = await self.tool(pid, "pr__get_pr_context_pack", pr_url="https://example.com/pr/1")
        self.assertTrue(denied.is_error)
        self.assertEqual(self.client.calls, [])
        writes = ["pr__get_pr_context_pack", "pr__search_pr_files", "pr__get_pr_file_changes", "pr__get_pr_file_context",
                  "pr__get_pr_comments", "pr__get_pr_comment"]
        pid = self.plan_id(await self.continuation(pid, writes))
        self.data(source_commit=revision)
        ref = self.receipt(await self.tool(pid, "pr__get_pr_context_pack", pr_url="https://example.com/pr/1"))
        await self.report(pid, "context_read", ref)
        ref = self.receipt(await self.tool(pid, "pr__search_pr_files", pr_url="https://example.com/pr/1"))
        await self.report(pid, "files_selected", ref)
        return pid

    async def test_pr_diff_context_order_and_revision_change(self):
        pid = await self.pr_review()
        args = {"pr_url": "https://example.com/pr/1", "file_id": "1"}
        self.assertTrue((await self.tool(pid, "pr__get_pr_file_context", **args)).is_error)
        cross = await self.tool(pid, "hub__batch", calls=[{"tool": "pr__get_pr_file_changes", "arguments": args},
                                                         {"tool": "pr__get_pr_file_context", "arguments": args}])
        self.assertTrue(cross.is_error)
        self.receipt(await self.tool(pid, "pr__get_pr_file_changes", **args))
        self.assertTrue((await self.tool(pid, "pr__get_pr_file_context", **{**args, "file_id": "2"})).is_error)
        ref = self.receipt(await self.tool(pid, "pr__get_pr_file_context", **args))
        self.data(source_commit="two")
        self.receipt(await self.tool(pid, "pr__get_pr_file_changes", **{**args, "file_id": "3"}))
        self.assertEqual(self.runtime.plans.get(pid).workflow.stage, "blocked")
        self.assertTrue((await self.operation(pid, "finish", outcome="supported", refs=[ref])).is_error)

    async def test_pr_review_complete_and_threads(self):
        pid = await self.pr_review()
        args = {"pr_url": "https://example.com/pr/1"}
        ref = self.receipt(await self.tool(pid, "pr__get_pr_file_changes", **args, file_id="1"))
        self.receipt(await self.tool(pid, "pr__get_pr_comments", **args))
        self.receipt(await self.tool(pid, "pr__get_pr_comment", **args, comment_id=1))
        await self.report(pid, "review_complete", ref)
        self.assertFalse((await self.operation(pid, "finish", outcome="supported", refs=[ref])).is_error)

    async def test_pr_without_url_and_source_direct_read(self):
        pid = await create_plan(self.runtime, playbook="pr-review", pr_url=None, since=None, until=None)
        ref = self.receipt(await self.tool(pid, "pr__list_synced_prs"))
        self.assertFalse((await self.operation(pid, "provide_input", inputs={"pr_url": "https://example.com/pr/1"})).is_error)
        await self.report(pid, "pr_selected", ref)
        pid = await create_plan(self.runtime, playbook="source-search", query=None, path="app.py")
        ref = self.receipt(await self.tool(pid, "source__read", project="orders", path="app.py"))
        await self.report(pid, "source_read", ref)

    async def test_source_count_is_bounded_and_scope_fixed(self):
        pid = await create_plan(self.runtime, playbook="source-search", query="retry", glob="*.py")
        self.data(matches=[{"path": "app.py"}], total=200, truncated=True)
        self.assertTrue((await self.tool(pid, "source__search", project="billing", query="retry", glob="*.py")).is_error)
        self.assertTrue((await self.tool(pid, "source__search", project="orders", query="retry", glob="*.cs")).is_error)
        ref = self.receipt(await self.tool(pid, "source__search", project="orders", query="retry", glob="*.py"))
        state = await self.report(pid, "answered", ref)
        listed = json.loads((await self.operation(pid)).content[0].text)["receipts"]
        self.assertFalse(listed[0]["complete"])
        self.assertIn("exact repository-wide count", state["limitations"][0])
        self.assertNotIn("500", state["limitations"][0])

    async def test_one_source_plan_runs_several_queries_on_its_project(self):
        pid = await create_plan(self.runtime, playbook="source-search", query=None)
        self.data(matches=[{"path": "app.py"}], total=1)
        for query in ("CreateOrder", "Retry", "PaymentFailed"):
            self.assertFalse((await self.tool(pid, "source__search", project="orders", query=query)).is_error, query)
        self.assertFalse((await self.tool(pid, "source__find_entry", project="orders", query="Orders")).is_error)

    async def test_source_entry_and_symbol_paths_unlock_reads(self):
        pid = await create_plan(self.runtime, playbook="source-search", query="CreateOrder")
        self.data(matches=[{"path": "api/orders.py", "line": 3}], total=1)
        ref = self.receipt(await self.tool(pid, "source__find_entry", project="orders", query="CreateOrder"))
        await self.report(pid, "source_found", ref)
        self.data(text="CreateOrder -> Repo.save (lib/repo.py:9)")
        self.receipt(await self.tool(pid, "source__trace", project="orders", entry="CreateOrder"))
        self.assertTrue((await self.tool(pid, "source__read", project="orders", path="lib/repo.py")).is_error)
        self.data(path="lib/repo.py", start_line=9, code="def save(): ...")
        self.receipt(await self.tool(pid, "source__read_symbol", project="orders", symbol="Repo.save"))
        self.receipt(await self.tool(pid, "source__read", project="orders", path="lib/repo.py"))
        ref = self.receipt(await self.tool(pid, "source__outline", project="orders", path="api/orders.py"))
        await self.report(pid, "source_read", ref)

    async def test_locate_and_callers_paths_unlock_reads(self):
        pid = await create_plan(self.runtime, playbook="source-search", query=None)
        self.data(origin="api/orders.py:3", frames=[{"symbol": "Orders.Create", "path": "api/orders.py"}])
        ref = self.receipt(await self.tool(pid, "source__locate", project="orders", text="Orders.Create"))
        await self.report(pid, "source_found", ref)
        self.data(path="api/orders.py", content="...")
        self.receipt(await self.tool(pid, "source__read", project="orders", path="api/orders.py"))
        files = [{"id": "F1", "type": "file", "ref": "orders:lib/repo.py:9-12"}, {"id": "F2", "type": "file", "ref": "orders:other.py:1-2"}]
        self.client.result = CallToolResult(content=[TextContent(type="text", text="Repo.save  lib/repo.py:9-12\n")],
                                            structured_content={"schema": "batonworks.result/v1", "status": "ok", "evidence": files[1:]})
        self.receipt(await self.tool(pid, "source__trace", project="orders", symbol="Repo.save"))
        self.assertTrue((await self.tool(pid, "source__read", project="orders", path="other.py")).is_error, "a trace unlocks nothing")
        self.client.result = CallToolResult(content=[TextContent(type="text", text="Repo.save  lib/repo.py:9-12\n")],
                                            structured_content={"schema": "batonworks.result/v1", "status": "ok", "evidence": files[:1]})
        self.receipt(await self.tool(pid, "source__callers", project="orders", symbol="Repo.save"))
        self.data(path="lib/repo.py", content="...")
        self.receipt(await self.tool(pid, "source__read", project="orders", path="lib/repo.py"))

    async def test_service_no_errors_reads_warning(self):
        pid = await create_plan(self.runtime, playbook="log-errors", service="orders-api", rcid=None)
        ref = self.receipt(await self.tool(pid, "logs__list_ai_context_snapshots", env="dev"))
        await self.report(pid, "cache_miss", ref)
        args = self.logs(pid)
        args.pop("rcid")
        window = {"from": args["from"], "to": args["to"]}
        self.data(services=[{"name": "orders-api", "count": 0}])
        self.assertTrue((await self.tool(pid, "logs__list_openobserve_services", env="dev", organization="org", stream="stream",
                                         **{**window, "from": "2026-11-21T00:00:00Z"})).is_error)
        self.receipt(await self.tool(pid, "logs__list_openobserve_services", env="dev", organization="org", stream="stream", **window))
        self.data(total=0, logs=[])
        ref = self.receipt(await self.tool(pid, "logs__get_openobserve_service_logs", **args, service="orders-api", level="Error"))
        state = await self.report(pid, "no_errors", ref)
        self.assertEqual(state["active_stage"], "warnings")
        self.assertTrue((await self.tool(pid, "logs__get_openobserve_service_logs", **{**args, "limit": 40},
                                         service="orders-api", level="Error")).is_error)
        self.data(total=1, logs=[{"level": "Warning", "message": "timeout"}])
        ref = self.receipt(await self.tool(pid, "logs__get_openobserve_service_logs", **args, service="orders-api", level="Warning"))
        await self.report(pid, "findings", ref, needs_source=False)
        self.assertFalse((await self.operation(pid, "finish", outcome="supported", refs=[ref])).is_error)

    async def test_jira_code_reference_enters_source_stage(self):
        pid = await create_plan(self.runtime, playbook="jira-ticket-bug", issue_key="EX-1", rcid=None)
        self.data(ticket="NullReferenceException at OrderService.Create")
        ref = self.receipt(await self.tool(pid, "jira__read_ticket", issue_key="EX-1"))
        state = await self.report(pid, "has_code_reference", ref)
        self.assertEqual(state["active_stage"], "log-errors.source")
        self.assertEqual(state["missing_inputs"], [])
        self.data(matches=[{"path": "app.py", "line": 1}], total=1)
        self.receipt(await self.tool(pid, "source__search", project="orders", query="OrderService.Create"))
        ref = self.receipt(await self.tool(pid, "source__read", project="orders", path="app.py"))
        state = await self.report(pid, "answered", ref)
        self.assertEqual(state["active_stage"], "ready")

    async def test_jira_data_reference_enters_read_only_sql_stage(self):
        pid = await create_plan(self.runtime, playbook="jira-ticket-bug", issue_key="EX-1", rcid=None)
        query = "SELECT TOP 5 * FROM EntityDepartment WHERE EntityId = 2700"
        self.assertTrue((await self.tool(pid, "sql__run_select", env="dev", query=query)).is_error)
        self.data(ticket="Sale department missing for entity 2700")
        ref = self.receipt(await self.tool(pid, "jira__read_ticket", issue_key="EX-1"))
        state = await self.report(pid, "has_data_reference", ref)
        self.assertEqual(state["active_stage"], "data")
        self.assertTrue((await self.tool(pid, "sql__run_select", env="prod", query=query)).is_error)
        self.data(rows=[{"EntityId": 2700, "Type": "SALE"}])
        ref = self.receipt(await self.tool(pid, "sql__run_select", env="dev", query=query))
        state = await self.report(pid, "sufficient", ref)
        self.assertEqual(state["active_stage"], "ready")

    async def review_diff(self):
        pid = await self.pr_review()
        ref = self.receipt(await self.tool(pid, "pr__get_pr_file_changes", pr_url="https://example.com/pr/1", file_id="1"))
        return pid, ref

    async def test_pr_optional_ticket_and_impact(self):
        pid, ref = await self.review_diff()
        state = await self.report(pid, "check_ticket", ref)
        self.assertEqual((state["active_stage"], state["missing_inputs"]), ("ticket", ["issue_key"]))
        self.assertFalse((await self.operation(pid, "provide_input", inputs={"issue_key": "EX-1"})).is_error)
        self.data(ticket="Acceptance criteria")
        ref = self.receipt(await self.tool(pid, "jira__read_ticket", issue_key="EX-1"))
        state = await self.report(pid, "check_impact", ref)
        self.assertEqual((state["active_stage"], state["missing_inputs"]), ("impact", ["project"]))
        self.assertFalse((await self.operation(pid, "provide_input", inputs={"project": "orders"})).is_error)
        self.data(matches=[{"path": "app.py", "line": 1}], total=1)
        ref = self.receipt(await self.tool(pid, "source__search", project="orders", query="changed_symbol"))
        await self.report(pid, "impact_checked", ref)
        self.assertFalse((await self.operation(pid, "finish", outcome="supported", refs=[ref])).is_error)

    async def test_pr_bound_project_still_ends_ready_without_opt_in(self):
        pid, ref = await self.review_diff()
        self.assertFalse((await self.operation(pid, "provide_input", inputs={"project": "orders"})).is_error)
        state = await self.report(pid, "review_complete", ref)
        self.assertEqual(state["active_stage"], "ready")

    async def test_pr_review_plans_with_only_the_pr_server(self):
        pid = await create_plan(self.runtime, playbook="pr-review", pr_url="https://example.com/pr/1", servers=["mcp-pr-companion"],
                                project=None, env=None, rcid=None, since=None, until=None)
        self.assertTrue((await self.tool(pid, "jira__read_ticket", issue_key="EX-1")).is_error)
        self.assertIn("pr__get_pr_context_pack", json.loads((await self.operation(pid)).content[0].text)["required_writes"])

    async def test_continuation_refuses_scope_change_and_retains_old_on_failure(self):
        pid = await create_plan(self.runtime, playbook="jira-ticket-bug", issue_key="EX-1")
        for extra in ({"env": "prod"}, {"task": "another task"}, {"rcid": "other"}):
            self.assertTrue((await self.continuation(pid, ["jira__sync_ticket"], **extra)).is_error)
            self.assertNotEqual(self.runtime.plans.get(pid).workflow.stage, "superseded")
        workflow = self.runtime.plans.get(pid).workflow
        async with workflow.lock:
            self.assertTrue((await self.continuation(pid, ["jira__sync_ticket"])).is_error)
        self.assertTrue((await self.continuation(pid, [])).is_error)

    async def test_bad_input_is_atomic_and_no_default_window(self):
        pid = await create_plan(self.runtime, since=None, until=None)
        old = dict(self.runtime.plans.get(pid).workflow.context)
        for values in ({"project": "unknown"}, {"env": "prod"}, {"since": "1h"},
                       {"since": "2026-11-22T00:00:00Z"}, {"query": "x" * 2001}):
            self.assertTrue((await self.operation(pid, "provide_input", inputs=values)).is_error)
            self.assertEqual(self.runtime.plans.get(pid).workflow.context, old)

    async def test_known_service_skips_discovery_and_empty_rows_stop(self):
        pid = await create_plan(self.runtime, playbook="log-errors", service="orders-api", rcid=None)
        ref = self.receipt(await self.tool(pid, "logs__list_ai_context_snapshots", env="dev"))
        state = await self.report(pid, "cache_miss", ref)
        self.assertEqual(state["active_stage"], "logs")
        self.data(total=0, logs=[])
        args = self.logs(pid)
        args.pop("rcid")
        ref = self.receipt(await self.tool(pid, "logs__get_openobserve_service_logs", **args, service="orders-api", level="Error"))
        self.assertFalse((await self.operation(pid, "finish", outcome="insufficient", refs=[ref])).is_error)
        self.assertNotIn("list_openobserve_services", [name for name, _ in self.client.calls])

    async def test_stale_ticket_refresh_reads_new_revision_and_listed_asset_only(self):
        pid = await create_plan(self.runtime, playbook="jira-ticket-bug", issue_key="EX-1")
        self.client.result = CallToolResult(content=[TextContent(type="text", text="Screenshot: [image](assets/screenshot.png)")])
        ref = self.receipt(await self.tool(pid, "jira__read_ticket", issue_key="EX-1"))
        self.assertTrue((await self.tool(pid, "jira__read_asset", issue_key="EX-1", filename="other.png")).is_error)
        self.receipt(await self.tool(pid, "jira__read_asset", issue_key="EX-1", filename="screenshot.png"))
        await self.report(pid, "cache_stale", ref)
        next_pid = self.plan_id(await self.continuation(pid, ["jira__sync_ticket"]))
        ref = self.receipt(await self.tool(next_pid, "jira__sync_ticket", issue_key="EX-1", force=False))
        await self.report(next_pid, "refreshed", ref)
        self.receipt(await self.tool(next_pid, "jira__read_ticket", issue_key="EX-1"))
        self.assertEqual([name for name, _ in self.client.calls].count("read_ticket"), 2)


class DefinitionValidationTest(unittest.TestCase):
    def test_unknown_nested_references_and_targets(self):
        node = {"tools": ["a__read"], "reports": {"done": "@missing"}}
        definition = WorkflowDefinition("read", (), {"read": node}, ("missing",))
        with self.assertRaises(ConfigError):
            compile_definition("a", {"a": definition}, {"a__read"})
        for target in ("missing", "@undeclared"):
            bad = WorkflowDefinition("read", (), {"read": {"tools": ["a__read"], "reports": {"done": target}}})
            with self.assertRaises(ConfigError):
                compile_definition("a", {"a": bad}, {"a__read"})
        with self.assertRaises(ConfigError):
            parse_definition('```workflow\n{}\n```\n```workflow\n{}\n```', "a")

    def test_all_playbook_prose_names_their_tools_and_limits(self):
        for name in ("log-errors", "jira-ticket-bug", "pr-review", "source-search"):
            text = (PLAYBOOKS_ROOT / f"{name}.md").read_text(encoding="utf-8")
            self.assertIn("## Steps and tool inputs", text)
            self.assertIn("## Answer and stop conditions", text)
            self.assertIn("```workflow", text)

    def test_readme_has_copyable_journeys_and_human_permission_guidance(self):
        text = (HUB_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertEqual(text.count("```text"), 8)  # the seven playbook journeys plus the one-command ticket analysis
        for playbook in ("log-errors", "jira-ticket-bug", "pr-review", "source-search", "ticket-review", "change-review"):
            self.assertIn(f"`{playbook}`", text)
        self.assertIn("If you omit the time window, the AI asks", text)
        self.assertIn("Allow a cache refresh", text)
        self.assertNotIn("hub_plan_id", text)
