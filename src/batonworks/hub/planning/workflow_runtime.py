"""MCP workflow operations and serialized entry points for the direct-call pilot."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import json
from dataclasses import replace
from time import perf_counter
from typing import Any

from jsonschema import Draft202012Validator
from mcp.types import CallToolResult, TextContent, Tool

from . import policy
from .briefing import briefing
from ...core.child_protocol import envelope_summary, normalize_result
from .workflow import WorkflowError
from .workflow_scope import WorkflowBusy, result_observations, error_kind, evidence_paths
from ..batch import parse_calls, BatchRefused
from ..results.runtime import FULL_RESULT_TOOL, error_result
from ..results.shape import result_succeeded

WORKFLOW_TOOL = "hub__workflow"
WORKFLOW_META = "batonworks/workflow"
# Seconds a client is told to wait before it tries again after a `busy` refusal.
RETRY_AFTER_SECONDS = 5
_BUSY = "Calls are active; wait before another request."
_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "hub_plan_id": {"type": "string"},
        "action": {"enum": ["status", "report", "finish", "provide_input"]},
        "decision": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,63}$"},
        "inputs": {"type": "object", "additionalProperties": {"type": "string"}},
        "refs": {"type": "array", "items": {"type": "string"}, "uniqueItems": True,
                 "description": "Receipt IDs this cites. Omit to cite the successful calls of this stage (finish: of the plan)."},
        "needs_source": {"type": "boolean"},
        "outcome": {"enum": ["supported", "insufficient", "blocked"]},
    },
    "required": ["hub_plan_id", "action"],
}


def workflow_tool() -> Tool:
    return Tool(
        name=WORKFLOW_TOOL, description=(
            "Inspect a playbook workflow, provide missing user context, report a decision, or finish. "
            "Follow status missing_inputs, required_writes, allowed_tools and report_options. Ask the user before "
            "log time selection or write-capable cache reads/refresh. Fill locked context once; use continue_from "
            "in hub__plan after permission for additional refresh writes. Findings are client-reported. "
            "For ticket-review, select registered be_project/db_project/optional fe_project, optional related_issue_keys and baseline_env, "
            "wait for user confirmation, then report sources_confirmed before additional ticket or source reads. "
            "Finish supported only at ready, otherwise insufficient/blocked. Only status lists the receipts."
        ), input_schema=_SCHEMA, annotations={"readOnlyHint": False, "openWorldHint": False},
    )


def attach_workflow(result: CallToolResult, data: dict[str, Any]) -> CallToolResult:
    return result.model_copy(update={"meta": {**(result.meta or {}), WORKFLOW_META: data}})


class WorkflowRuntimeMixin:
    async def _workflow_operation(self, arguments: dict[str, Any], request_id: str) -> CallToolResult:
        if not Draft202012Validator(_SCHEMA).is_valid(arguments):
            return error_result("Policy: invalid hub__workflow arguments.")
        plan = self.plans.get(arguments["hub_plan_id"])
        if plan is None or plan.workflow is None:
            return error_result("Policy: workflow unknown; create a new playbook plan.")
        workflow = plan.workflow
        try:
            action = arguments["action"]
            if action == "report":
                workflow.report(arguments.get("decision"), arguments.get("refs"), arguments.get("needs_source"))
            elif action == "finish":
                workflow.finish(arguments.get("outcome"), arguments.get("refs"))
            elif action == "provide_input":
                policy.provide_workflow_input(plan, arguments.get("inputs", {}), self._workflow_catalog())
        except (WorkflowError, policy.PolicyRefused) as exc:
            return self._workflow_refusal(workflow, exc, request_id)
        if action != "status":
            metrics = workflow.status()
            self.audit.write("hub.workflow.updated", request_id=request_id, action=action, stage=workflow.stage,
                             outcome=workflow.outcome, calls=len(workflow.receipts), refusals=workflow.refusals,
                             tool_ms=metrics["tool_ms"], elapsed_ms=metrics["elapsed_ms"])
            self._schedule_plan_save()
            if action == "finish" and self.settings.protocol.tool_exposure == "planned":
                self._schedule_announcement(self._exposed_signature())
        status = TextContent(type="text", text=json.dumps(self._workflow_status(plan, receipts=action == "status")))
        guidance = await self._briefing(plan)
        return CallToolResult(content=[status, TextContent(type="text", text=guidance)] if guidance else [status])

    async def _briefing(self, plan: Any) -> str:
        """The guidance the plan's active stage needs and the client was not sent yet."""
        text = await briefing(plan, {name: route.server_id for name, route in self.routes.items()})
        if text:
            self._schedule_plan_save()
        return text

    def _workflow_catalog(self) -> policy.PlanCatalog:
        return policy.PlanCatalog(self._call_facts, self.playbooks, self.projects,
                                  max_window_hours=self.settings.jobs.max_window_hours,
                                  policy_settings=self.settings.policy)

    def _required_writes(self, plan: Any, allowed_tools: list[str]) -> list[str]:
        return [name for name in allowed_tools if name in self._call_facts
                and not self._call_facts[name].read_only and name not in plan.writes]

    def _workflow_status(self, plan: Any, *, receipts: bool = False) -> dict[str, Any]:
        status = plan.workflow.status(receipts=receipts)
        status["required_writes"] = self._required_writes(plan, status["allowed_tools"])
        if plan.workflow.definition.multi_source:
            status["source_choices"] = sorted(self.projects)
            status["source_roles"] = ["be_project", "db_project", "fe_project"]
        execution = self._execution_status(plan, status["active_tier"], status["required_writes"])
        if execution is not None:
            status["execution"] = execution
        return status

    def _execution_status(self, plan: Any, tier: str, required_writes: list[str]) -> dict[str, Any] | None:
        cfg = getattr(plan, "execution", None)
        if cfg is None:
            return None
        recommended = cfg.orchestrate_model if tier == "orchestrate" or cfg.mode != "multi_agent" else cfg.execute_model
        delegate = bool(self.shared_service and cfg.mode == "multi_agent" and tier == "execute" and not required_writes)
        return {
            "client": cfg.client, "mode": cfg.mode, "mechanism": cfg.mechanism,
            "active_tier": tier, "recommended_model": recommended,
            "orchestrate_model": cfg.orchestrate_model, "execute_model": cfg.execute_model,
            "delegate_stage": delegate,
        }

    @asynccontextmanager
    async def _acquire_workflow_lock(self, workflow: Any) -> AsyncIterator[None]:
        # serialize concurrent workflow calls within a bounded wait instead of refusing immediately.
        await asyncio.wait_for(workflow.lock.acquire(), timeout=self.settings.policy.workflow_lock_timeout_seconds)
        try:
            yield
        finally:
            workflow.lock.release()

    async def _call_planned(self, name: str, arguments: dict[str, Any], request_id: str,
                            client_name: str, options: Any = None) -> CallToolResult:
        plan = self.plans.get(arguments.get(policy.PLAN_ID_ARG))
        if plan is None or plan.workflow is None or self.policy_mode != "enforce":
            return await self._call_planned_core(name, arguments, request_id, client_name, options)
        workflow = plan.workflow
        try:
            async with self._acquire_workflow_lock(workflow):
                try:
                    clean = policy.split_plan_id(arguments)[1]
                    self._check_workflow_call(plan, name, clean)
                except WorkflowError as exc:
                    return self._workflow_refusal(workflow, exc, request_id)
                result = await self._call_planned_core(name, arguments, request_id, client_name, options)
                return self._workflow_result(plan, result)
        except TimeoutError:
            return self._workflow_refusal(workflow, WorkflowBusy(_BUSY), request_id)

    def _workflow_refusal(self, workflow: Any, error: Exception, request_id: str) -> CallToolResult:
        """A refusal: `busy` when a call is running (try again in `RETRY_AFTER_SECONDS`), otherwise `policy`."""
        workflow.refusals += 1
        busy = isinstance(error, WorkflowBusy)
        extra = {"retry_after": RETRY_AFTER_SECONDS} if busy else {}
        self.audit.write("hub.workflow.refused", request_id=request_id, stage=workflow.stage,
                         reason="busy" if busy else "policy", **extra)
        return error_result(f"Policy: {error}" + (f" Retry after {RETRY_AFTER_SECONDS} s." if busy else ""))

    def _check_workflow_call(self, plan: Any, name: str, arguments: dict[str, Any]) -> None:
        if name == FULL_RESULT_TOOL:
            return
        facts = self._call_facts.get(name)
        if facts is None:
            raise WorkflowError("This tool is not enabled in the Hub configuration.")
        violation = policy.check(plan, facts, arguments, self._health_tools, plan.plan_id)
        if violation is not None:
            raise WorkflowError(violation.message)
        plan.workflow.check(name, arguments)

    async def _call_batch(self, arguments: dict[str, Any], request_id: str, client_name: str,
                          options: Any = None) -> CallToolResult:
        plan = self.plans.get(arguments.get(policy.PLAN_ID_ARG))
        if plan is None or plan.workflow is None or self.policy_mode != "enforce":
            return await self._call_batch_core(arguments, request_id, client_name, options)
        workflow = plan.workflow
        try:
            async with self._acquire_workflow_lock(workflow):
                try:
                    servers = {name: route.server_id for name, route in self.routes.items()}
                    builtin = frozenset({FULL_RESULT_TOOL}) if self.full_results is not None else frozenset()
                    calls = parse_calls(arguments, servers, frozenset(self._read_only),
                                        self.settings.batch.max_calls, builtin_tools=builtin)
                    if len(workflow.receipts) + sum(c.tool != FULL_RESULT_TOOL for c in calls) > workflow.max_receipts:
                        raise WorkflowError("Workflow call budget exhausted.")
                    for call in calls:
                        self._check_workflow_call(plan, call.tool, policy.split_plan_id(call.arguments)[1])
                except (WorkflowError, BatchRefused) as exc:
                    return self._workflow_refusal(workflow, exc, request_id)
                return await self._call_batch_core(arguments, request_id, client_name, options)
        except TimeoutError:
            return self._workflow_refusal(workflow, WorkflowBusy(_BUSY), request_id)

    async def _workflow_child_call(self, plan: Any, name: str, arguments: dict[str, Any],
                                   request_id: str, client_name: str, options: Any = None) -> CallToolResult:
        workflow = plan.workflow if plan is not None and self.policy_mode == "enforce" else None
        started = perf_counter()
        outcome = "failed"
        result = None
        try:
            result = await self.call_child_tool(name, arguments, request_id=request_id,
                                                client_name=client_name, options=options)
            outcome = "succeeded" if result_succeeded(result) else "failed"
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            if workflow is not None:
                observed = result_observations(result, workflow.max_receipts, workflow.max_input_chars) if result else {}
                if result is not None:
                    observed.update(_envelope_observations(result, self.routes[name].server_id if name in self.routes else "",
                                                           workflow.max_receipts))
                if result is not None and outcome == "failed":
                    observed["error_kind"] = error_kind(result)
                observed.update(_entity_observations(workflow, name, arguments, result, bool(observed.get("paths"))))
                receipt = workflow.record(name, outcome, round((perf_counter() - started) * 1000), observations=observed)
                self.audit.write("hub.workflow.call", request_id=request_id, stage=receipt.stage,
                                 outcome=outcome, duration_ms=receipt.duration_ms, tool=name)
                self._schedule_plan_save()
        if workflow is None:
            return result
        if outcome == "succeeded" and workflow.meaning(name).get("kind") == "cache_sync":
            self._allow_refreshed_reads(plan, name, arguments)
        if self._should_auto_sync(workflow, name, receipt):
            return await self._auto_sync(plan, name, arguments, request_id, client_name, options)
        allowed = workflow.allowed_tools()
        meta: dict[str, Any] = {
            "hub_plan_id": plan.plan_id, "receipt_id": receipt.receipt_id,
            "stage": workflow.stage, "allowed_tools": allowed,
        }
        execution = self._execution_status(plan, workflow.active_tier(), self._required_writes(plan, allowed))
        if execution is not None:
            meta["execution"] = execution
        return attach_workflow(result, meta)

    def _should_auto_sync(self, workflow: Any, name: str, receipt: Any) -> bool:
        """A never-synced item in an auto_sync_missing stage is synced once by the Hub (force=false only): the read
        failed with its declared `cache.missing_error`, and its `cache.sync_tool` is routed and has not run for the item."""
        cache = workflow.meaning(name).get("cache") or {}
        if not cache or receipt.error_kind != cache.get("missing_error") or not (receipt.issue_key or receipt.project):
            return False
        if not workflow.node().get("auto_sync_missing") or cache.get("sync_tool") not in self._call_facts:
            return False
        return not any(r.tool == cache["sync_tool"] and (r.issue_key, r.project) == (receipt.issue_key, receipt.project)
                       for r in workflow.receipts.values())

    async def _auto_sync(self, plan: Any, name: str, arguments: dict[str, Any], request_id: str,
                                client_name: str, options: Any = None) -> CallToolResult:
        sync_tool = plan.workflow.meaning(name)["cache"]["sync_tool"]
        carried = set(plan.workflow.meaning(sync_tool).get("entities") or {}) & set(arguments)
        sync_args = {**{key: arguments[key] for key in sorted(carried)}, "force": False}
        self.audit.write("hub.workflow.auto_sync", request_id=request_id, stage=plan.workflow.stage)
        synced = await self._workflow_child_call(plan, sync_tool, sync_args, request_id, client_name, options)
        policy.record(plan, sync_tool, sync_args, result_succeeded(synced))
        if not result_succeeded(synced):
            return synced
        return await self._workflow_child_call(plan, name, arguments, request_id, client_name, options)

    def _allow_refreshed_reads(self, plan: Any, sync_tool: str, arguments: dict[str, Any]) -> None:
        """An explicitly permitted refresh allows one intentional read of the new revision by each read it serves."""
        from ...core.tool_meta import cache_key

        for name, meaning in plan.workflow.meanings.items():
            if (meaning.get("cache") or {}).get("sync_tool") != sync_tool:
                continue
            carried = set(meaning.get("entities") or {}) & set(arguments)
            key = cache_key(name, {arg: arguments[arg] for arg in sorted(carried)})
            plan.seen.pop(key, None)
            plan.succeeded_at.pop(key, None)

    def _workflow_result(self, plan: Any, result: CallToolResult) -> CallToolResult:
        """Link the retained receipt to a full-result reference after condensation/packing."""
        data = (result.meta or {}).get(WORKFLOW_META)
        if plan is None or plan.workflow is None or not data:
            return result
        condensed = (result.meta or {}).get("batonworks/condensed", {})
        rid = condensed.get("result_id")
        receipt = plan.workflow.receipts[data["receipt_id"]]
        if rid:
            plan.workflow.receipts[receipt.receipt_id] = replace(receipt, result_id=rid)
        return result


def _entity_observations(workflow: Any, name: str, arguments: dict[str, Any], result: Any, has_paths: bool) -> dict[str, Any]:
    """The receipt fields a call's declared entities name (a project, a ticket, a file id), and the paths an
    `unlocks: file_path` tool's `file` evidence unlocks when its result carries no structured paths."""
    meaning, limit = workflow.meaning(name), workflow.max_input_chars
    observed: dict[str, Any] = {}
    for argument, entity in (meaning.get("entities") or {}).items():
        value = arguments.get(argument)
        if entity in ("project", "issue_key") and isinstance(value, str):
            observed[entity] = value[:limit]
        elif entity == "file_id" and argument in arguments:
            observed[entity] = str(value)[:limit]
        elif entity == "branch" and isinstance(value, str):
            observed["env"] = value[:limit]
    if meaning.get("unlocks") == "file_path" and result is not None and not has_paths:
        observed["paths"] = evidence_paths(result, workflow.max_receipts, limit)
    return observed


def _envelope_observations(result: Any, server_id: str, max_items: int) -> dict[str, Any]:
    """The receipt's status and evidence IDs, from the result's `batonworks.result/v1` envelope (native or wrapped)."""
    summary = envelope_summary(normalize_result(result, server_id))
    return {"status": summary["status"], "evidence": tuple(summary.get("evidence", ()))[:max_items]}
