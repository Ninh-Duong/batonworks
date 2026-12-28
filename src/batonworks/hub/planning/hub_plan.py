"""hub__plan on HubRuntime: planning assistance, the plan gate, and policy refusals with their audit events."""
from __future__ import annotations

import asyncio
import logging
import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from time import monotonic
from typing import Any

from mcp.types import (
    CallToolResult,
    TextContent,
)

from ...core.client_profiles import (
    ClientProfile, SessionExecution, default_session_execution, resolve_client_profile, validate_session_execution,
)
from ...core.audit_events import (
    INTERNAL_SESSION_CLOSED, INTERNAL_SESSION_OPENED, WRITE_APPROVAL_DECIDED, WRITE_APPROVAL_REQUESTED,
)
from ...core.extensions import PlanContext, PlanHints
from ...core.hub_client import InternalSession
from ...core.extensions import processing_step
from .merge import merge_plan_arguments
from . import confirm as plan_confirm, policy
from .plan_store import write_snapshot
from .policy import PLAN_TOOL, CallFacts, PlanCatalog, PolicyRefused, Violation
from .write_approvals import CHAT_CLIENT
from ...core.rule_files import child_contract
from ..results.runtime import FULL_RESULT_TOOL, error_result
from ..results.shape import result_error_summary, result_succeeded


# The plan snapshot is written at most this often, however many calls change the plans.
_SNAPSHOT_INTERVAL_SECONDS = 0.25
# Time past `bitnet.plan_timeout_seconds` before the Hub gives up on the plan assistant (its rule fallback is instant).
_PLAN_ASSIST_GRACE_SECONDS = 1.0


class PlanningMixin:
    """Methods of HubRuntime, moved out of server.py."""

    @property
    def policy_mode(self) -> str:
        return self.settings.policy.mode

    def _call_policy_mode(self) -> str:
        """The mode for the call being handled. An agent of a run (a registered internal session) is always enforced, so a call
        outside its plan never runs, whatever `policy.mode` is; every other client gets the configured mode."""
        return "enforce" if self.internal_sessions.current() is not None else self.policy_mode

    async def _assist_plan(self, arguments: dict[str, Any], skip: bool = False) -> tuple[dict[str, Any], str]:
        task = arguments.get("task")
        # A playbook the user chose, or "none" after the user was asked, needs no guessing; nor does an agent's own plan.
        if skip or self.plan_assistant is None or arguments.get("playbook") is not None or not isinstance(task, str) or not task.strip():
            return arguments, "off"
        proj = self.projects.get(arguments["project"]) if isinstance(arguments.get("project"), str) else None
        envs = tuple(proj.allowed_envs) if proj is not None else ()
        context = PlanContext(
            task=task,
            playbooks={pb_id: pb.when for pb_id, pb in self.playbooks.items()},
            servers=tuple(self.clients.keys()),
            envs=envs,
        )
        try:
            # The assistant keeps to plan_timeout_seconds itself and then falls back to its rules; the grace lets
            # that fallback return instead of being cut off with the model call.
            hints = await processing_step(self.processing_observer, "plan", asyncio.wait_for(
                self.plan_assistant.hints(context),
                self.settings.bitnet.plan_timeout_seconds + _PLAN_ASSIST_GRACE_SECONDS,
            ))
        except Exception:
            hints = None
        if hints is None:
            return arguments, "fallback"
        cleaned_hints = self._clean_hints(hints, context)
        merged, used = merge_plan_arguments(arguments, cleaned_hints)
        assist = cleaned_hints.source if (used or hints is not None) else "fallback"
        return merged, assist

    def _clean_hints(self, hints: PlanHints, context: PlanContext) -> PlanHints:
        pb = hints.playbook if hints.playbook in context.playbooks else None
        servers = tuple(s for s in hints.servers if s in context.servers)
        env = hints.env if (not context.envs or hints.env in context.envs) else None
        return replace(hints, playbook=pb, servers=servers, env=env)

    async def _create_plan(
        self, arguments: dict[str, Any], request_id: str, client_name: str = "unknown", session: Any = None,
    ) -> CallToolResult:
        """`hub__plan`: store a new plan and return its ID, its tools, and each planned child's contract."""
        fields = {"request_id": request_id, "feature": "hub", "server": "batonworks", "tool": PLAN_TOOL}
        # An agent of a run needs no confirmation: the Planner's workflow is the user's choice (research R2).
        internal = self.internal_sessions.current() is not None
        try:
            offer, execution, playbook_confirmed, arguments = self._plan_confirmation(
                arguments, fields, client_name, session, internal)
        except PolicyRefused as exc:
            self.audit.write("tool.call.denied", level=logging.WARNING, **fields, reason="policy:plan")
            return error_result(f"Policy: {exc}")
        if offer is not None:
            return offer
        arguments, assist = await self._assist_plan(arguments, skip=internal or playbook_confirmed)
        plan = self._checked_plan(arguments, execution, internal, fields)
        if isinstance(plan, CallToolResult):
            return plan
        guidance = await self._briefing(plan) if plan.workflow is not None else ""
        contracts = {} if plan.workflow is not None else await asyncio.to_thread(
            lambda: {sid: child_contract(sid) for sid in plan.servers})
        self.audit.write(
            "hub.plan.created", **fields, plan_id=plan.plan_id, servers=sorted(plan.servers),
            env_set=plan.env is not None, writes=sorted(plan.writes), steps=len(plan.steps),
            connection_checks=plan.connection_checks, mode=self.policy_mode,
            playbook=plan.playbook.id if plan.playbook else None, project_set=plan.project is not None,
            assist=assist, client_profile=plan.execution.client if plan.execution else "default",
            execution_mode=plan.execution.mode if plan.execution else "single_agent",
        )
        text = policy.plan_summary(plan, self.tools_by_server(), contracts) + self._plan_access_notes(plan)
        if plan.workflow is not None:
            text += (f"\n\n{guidance}\n" if guidance else "") + "\nWorkflow: " + json.dumps(self._workflow_status(plan))
        self._schedule_plan_save()
        if self.settings.protocol.tool_exposure == "planned":
            self._schedule_announcement(self._exposed_signature())
        return CallToolResult(content=[TextContent(type="text", text=text)])

    def _checked_plan(
        self, arguments: dict[str, Any], execution: SessionExecution | None, internal: bool, fields: dict[str, Any],
    ) -> policy.Plan | CallToolResult:
        """The stored plan, or the refusal of one that is invalid or needs only what the user turned off."""
        catalog = PlanCatalog(
            self._call_facts, self.playbooks, self.projects, max_window_hours=self.settings.jobs.max_window_hours,
            policy_settings=self.settings.policy, internal=internal,
        )
        try:
            plan = self.plans.create(arguments, catalog, execution=execution)
        except policy.NeedsRegistration as exc:
            self.audit.write("hub.plan.needs_registration", level=logging.WARNING, **fields,
                             playbook=arguments.get("playbook"))
            return error_result(f"Policy: {exc}")
        except PolicyRefused as exc:
            self.audit.write("tool.call.denied", level=logging.WARNING, **fields, reason="policy:plan")
            return error_result(f"Policy: {exc}")
        # An agent of a run is not refused: its other children still work, and the gate refuses the calls that are off.
        refusal = None if internal else self._plan_access_refusal(plan)
        if refusal is None:
            return plan
        self.plans.discard(plan.plan_id)
        self.audit.write("tool.call.denied", level=logging.WARNING, **fields, reason="access:plan")
        return error_result(f"Policy: {refusal}")

    def open_internal_session(self, run_id: str, agent: str) -> InternalSession:
        """Issue the in-process session of one agent in one run. Only `app` calls this."""
        session = self.internal_sessions.register(run_id, agent)
        self.audit.write(INTERNAL_SESSION_OPENED, run_id=run_id, agent=agent)
        return session

    def close_internal_session(self, session: InternalSession) -> None:
        self.internal_sessions.unregister(session)
        self.audit.write(INTERNAL_SESSION_CLOSED, run_id=session.run_id, agent=session.agent)

    def _schedule_plan_save(self) -> None:
        """Mark the plan metadata changed; one writer saves it off the event loop, at most once per interval."""
        path = self.plans.persist_path
        if path is None:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            self._write_plan_snapshot(path, *self._plan_write_args())
            return
        self._plans_dirty = True
        if self._plan_writer is None or self._plan_writer.done():
            self._plan_writer = asyncio.ensure_future(self._write_plans_while_dirty(path))
            self._keep_background(self._plan_writer)

    async def _write_plans_while_dirty(self, path: Path) -> None:
        while self._plans_dirty:
            self._plans_dirty = False
            await asyncio.to_thread(self._write_plan_snapshot, path, *self._plan_write_args())
            await asyncio.sleep(_SNAPSHOT_INTERVAL_SECONDS)

    def _plan_write_args(self) -> tuple[list[dict[str, Any]], int]:
        """The plans as they are now and their sequence number; taken on the event loop, in write order."""
        self._plan_seq += 1
        return self.plans.snapshot_entries(), self._plan_seq

    def _write_plan_snapshot(self, path: Path, entries: list[dict[str, Any]], seq: int) -> None:
        """Save a snapshot unless a newer one is already saved: a thread that outlived its cancelled writer cannot
        put an older snapshot over a newer one."""
        with self._plan_write_lock:
            if seq < self._plan_written_seq:
                return
            try:
                write_snapshot(path, entries)
            except OSError as exc:
                self.audit.write("plan.snapshot.failed", level=logging.WARNING, error_type=type(exc).__name__)
            self._plan_written_seq = seq

    async def flush_plan_snapshot(self) -> None:
        """At shutdown: stop the writer and save a change it had not saved yet."""
        writer = self._plan_writer
        if writer is not None:
            writer.cancel()
            await asyncio.gather(writer, return_exceptions=True)
        path = self.plans.persist_path
        if self._plans_dirty and path is not None:
            self._plans_dirty = False
            await asyncio.to_thread(self._write_plan_snapshot, path, *self._plan_write_args())

    def _plan_confirmation(
        self, arguments: dict[str, Any], fields: dict[str, Any], client_name: str, session: Any, internal: bool,
    ) -> tuple[CallToolResult | None, SessionExecution | None, bool, dict[str, Any]]:
        """The session's mode question, then playbook and execution confirmation; returns the arguments to plan with."""
        if internal:
            return None, None, False, arguments
        chat_mode = self.chat_mode if client_name == CHAT_CLIENT else None
        if chat_mode is not None:
            # The user answered on the Chat page; what the agent says about it does not count.
            self.confirm_modes.set(session, chat_mode)
            arguments = {key: value for key, value in arguments.items() if key != plan_confirm.MODE_ARG}
        gate, arguments, mode = self._session_mode_gate(arguments, fields, session)
        if gate is not None:
            return gate, None, False, arguments
        return (*self._confirm_and_execution(arguments, fields, client_name, mode or chat_mode), arguments)

    def write_refusal(
        self, tool: str, server: str, arguments: dict[str, Any], request_id: str, client_name: str,
    ) -> CallToolResult | None:
        """The refusal of a chat's write the user has not approved; None for any other client or an approved call."""
        if client_name != CHAT_CLIENT:
            return None
        arguments = policy.split_plan_id(arguments)[1]
        route = self.routes.get(tool)
        denied = self._access_denied(route, arguments, request_id) if route is not None else None
        if denied is not None:
            return denied  # the user is never asked for a call that an access switch would refuse anyway
        waiting = len(self.write_approvals.pending())
        reason = self.write_approvals.refusal(tool, server, arguments)
        if reason is None:
            return None
        if len(self.write_approvals.pending()) > waiting:
            self.audit.write(WRITE_APPROVAL_REQUESTED, request_id=request_id, server=server, tool=tool)
        return error_result(reason)

    def decide_write(self, request_id: str, approve: bool) -> bool:
        """The user's decision on a waiting write, from batonworks Status; False when it no longer waits."""
        request = self.write_approvals.decide(request_id, approve)
        if request is None:
            return False
        self.audit.write(WRITE_APPROVAL_DECIDED, server=request.server, tool=request.tool, approved=approve)
        return True

    def _session_mode_gate(
        self, arguments: dict[str, Any], fields: dict[str, Any], session: Any,
    ) -> tuple[CallToolResult | None, dict[str, Any], str | None]:
        """Under `confirmPlaybook = session`: ask once per session for auto or plan, and return (offer_or_error,
        arguments, mode). In auto mode the one playbook that matches the task fills a plan that names none."""
        task = arguments.get("task")
        if (self.settings.policy.confirm_playbook != "session" or arguments.get("continue_from") is not None
                or not isinstance(task, str) or not task.strip()):
            return None, arguments, None
        requested = arguments.get(plan_confirm.MODE_ARG)
        rest = {key: value for key, value in arguments.items() if key != plan_confirm.MODE_ARG}
        ask_again = requested is not None and arguments.get(plan_confirm.CONFIRM_ARG) is None
        if requested is not None and not ask_again:
            try:
                offer = self.confirm_tokens.redeem(rest.pop(plan_confirm.CONFIRM_ARG), task, requested)
                if offer.playbooks != frozenset(plan_confirm.MODE_CHOICES):
                    raise PolicyRefused(f"'{plan_confirm.MODE_ARG}' needs the token of a mode offer.")
            except PolicyRefused as exc:
                self.audit.write("hub.plan.confirm_refused", level=logging.WARNING, **fields, mode="session")
                return error_result(f"Policy: {exc}"), rest, None
            self.confirm_modes.set(session, requested)
        mode = None if ask_again else self.confirm_modes.get(session)
        if mode is None:
            token = self.confirm_tokens.issue(task, plan_confirm.MODE_CHOICES)
            self.audit.write("hub.plan.confirm_requested", **fields, mode="session", options=len(plan_confirm.MODE_CHOICES))
            return CallToolResult(content=[TextContent(type="text", text=plan_confirm.mode_offer_text(token))]), rest, None
        if mode == plan_confirm.AUTO_MODE and rest.get("playbook") is None and not rest.get("servers"):
            match = plan_confirm.single_match(task, self.playbooks)
            if match is not None:
                rest = {**rest, "playbook": match}
        return None, rest, mode

    def _confirm_and_execution(
        self, arguments: dict[str, Any], fields: dict[str, Any], client_name: str, mode: str | None = None,
    ) -> tuple[CallToolResult | None, SessionExecution | None, bool]:
        """Run playbook + session execution confirmation and return (offer_or_error, resolved_execution,
        playbook_confirmed): the last is true when the user was asked for the playbook and answered. `mode` is the
        session's answer under `confirmPlaybook = session`: auto asks only when no playbook fits, plan asks always."""
        profile = self._resolve_profile(arguments, client_name)
        previous = self.plans.get(arguments["continue_from"]) if arguments.get("continue_from") is not None else None
        continuing = previous is not None
        self._check_continuation_client(previous, arguments)
        task = arguments.get("task")
        valid_task = isinstance(task, str) and bool(task.strip())
        auto = mode == plan_confirm.AUTO_MODE
        confirm_exec = not continuing and not auto and self.settings.policy.confirm_execution == "always"
        setting = self.settings.policy.confirm_playbook
        if setting == "session" or auto:  # auto also comes from the Chat page, whatever the setting
            setting = "always" if not auto else "off" if arguments.get("playbook") or arguments.get("servers") else "ambiguous"
        # A continuation keeps the playbook of the plan it continues, so it is never asked again.
        need_pb = valid_task and not continuing and plan_confirm.needs_confirmation(setting, task, self.playbooks)
        need_exec = valid_task and confirm_exec and profile.has_choices
        execution: SessionExecution | None = None
        if need_pb or need_exec or (valid_task and arguments.get(plan_confirm.CONFIRM_ARG) is not None):
            offer, execution = self._confirm_gate(
                arguments, fields, profile, need_pb=need_pb, need_exec=need_exec, confirm_exec=confirm_exec,
            )
            if offer is not None:
                return offer, None, False
        if continuing and not _has_execution_args(arguments):
            return None, None, False
        resolved = execution if execution is not None else self._resolve_execution(profile, arguments, require_explicit=need_exec)
        return None, resolved, need_pb and arguments.get(plan_confirm.CONFIRM_ARG) is not None

    def _check_continuation_client(self, previous: Any, arguments: dict[str, Any]) -> None:
        explicit = arguments.get("client")
        if previous is None or previous.execution is None or not isinstance(explicit, str) or not explicit.strip():
            return
        try:
            matched = resolve_client_profile(self.client_profiles, "unknown", explicit, shared_service=self.shared_service)
        except ValueError as exc:
            raise PolicyRefused(str(exc)) from None
        if matched.key != previous.execution.client:
            raise PolicyRefused("Continuation must keep the confirmed session execution setup.")

    def _resolve_profile(self, arguments: dict[str, Any], client_name: str) -> ClientProfile:
        explicit = arguments.get("client")
        if explicit is not None and not isinstance(explicit, str):
            raise PolicyRefused("'client' must be a string.")
        try:
            return resolve_client_profile(
                self.client_profiles, client_name, explicit, shared_service=self.shared_service,
            )
        except ValueError as exc:
            raise PolicyRefused(str(exc)) from None

    def _resolve_execution(
        self, profile: ClientProfile, arguments: dict[str, Any], *, require_explicit: bool,
    ) -> SessionExecution:
        if not require_explicit and not _has_execution_args(arguments):
            return default_session_execution(profile)
        try:
            return validate_session_execution(
                profile,
                arguments.get("execution_mode"),
                arguments.get("orchestrate_model"),
                arguments.get("execute_model"),
            )
        except ValueError as exc:
            raise PolicyRefused(str(exc)) from None

    def _confirm_gate(
        self, arguments: dict[str, Any], fields: dict[str, Any], profile: ClientProfile,
        *, need_pb: bool, need_exec: bool, confirm_exec: bool,
    ) -> tuple[CallToolResult | None, SessionExecution | None]:
        """Offer playbooks and/or execution setup until confirmed with a single-use token."""
        task = arguments["task"]
        mode = self.settings.policy.confirm_playbook
        if arguments.get(plan_confirm.CONFIRM_ARG) is None:
            options = plan_confirm.choices(task, self.playbooks) if need_pb else None
            offered = [option for option, _ in options] if options is not None else None
            token = self.confirm_tokens.issue(task, offered, profile_key=profile.key if confirm_exec else None)
            self.audit.write("hub.plan.confirm_requested", **fields, mode=mode, options=len(options or ()))
            known = sorted(self.client_profiles.profiles) if (profile.key == "default" and confirm_exec) else ()
            text = plan_confirm.session_offer_text(
                token, options, profile if need_exec else None, known, shared_service=self.shared_service,
            )
            return CallToolResult(content=[TextContent(type="text", text=text)]), None
        choice = (arguments.get("playbook") or plan_confirm.NONE_CHOICE) if need_pb else None
        try:
            offer = self.confirm_tokens.redeem(arguments[plan_confirm.CONFIRM_ARG], task, choice)
            if offer.profile_key is not None and offer.profile_key != profile.key:
                raise PolicyRefused(
                    "Client profile changed after confirmation offer; call hub__plan without confirm_token to get a new offer."
                )
            execution = self._resolve_execution(profile, arguments, require_explicit=True) if need_exec else None
        except PolicyRefused as exc:
            self.audit.write("hub.plan.confirm_refused", level=logging.WARNING, **fields, mode=mode)
            return error_result(f"Policy: {exc}"), None
        return None, execution

    async def _call_full_result(self, arguments: dict[str, Any], request_id: str) -> CallToolResult:
        """A client's direct `hub__get_full_result`: the plan rule of `hub__batch`, then the lookup off the loop."""
        return await self._call_own_tool(
            FULL_RESULT_TOOL, arguments, request_id,
            lambda args: self._full_result_call(args, request_id),
        )

    async def _call_kb(self, name: str, arguments: dict[str, Any], request_id: str) -> CallToolResult:
        """`kb__search` or `kb__read`: the same plan rule, allowed in every plan, audited like any Hub tool."""
        return await self._call_own_tool(name, arguments, request_id, lambda args: self._run_kb(name, args, request_id))

    async def _run_kb(self, name: str, arguments: dict[str, Any], request_id: str) -> CallToolResult:
        fields = {"request_id": request_id, "feature": "hub", "server": "batonworks", "tool": name}
        self.audit.write("tool.call.started", **fields)
        started = monotonic()
        result = await self.kb.call(name, arguments)
        duration_ms = int((monotonic() - started) * 1000)
        if result.is_error:
            self.audit.write("tool.call.failed", level=logging.WARNING, **fields, duration_ms=duration_ms,
                             error_summary=result_error_summary(result) or "")
        else:
            self.audit.write("tool.call.succeeded", **fields, duration_ms=duration_ms)
        return result

    async def _call_own_tool(
        self, name: str, arguments: dict[str, Any], request_id: str,
        run: Callable[[dict[str, Any]], Awaitable[CallToolResult]],
    ) -> CallToolResult:
        """A Hub tool that serves local data: the plan rule of `hub__batch` (no child server is named), then `run`."""
        plan_id, arguments = policy.split_plan_id(arguments)
        plan = self.plans.get(plan_id)
        violation = None
        mode = self._call_policy_mode()
        if mode != "off":
            violation = policy.check(
                plan, CallFacts(name, "batonworks", True, False), arguments, self._health_tools, plan_id,
                builtin_tools=frozenset({name}),
            )
        if violation is not None and mode == "enforce":
            return self._policy_denied(name, request_id, violation)
        policy.reserve(plan, name, arguments)
        result = await self._run_recorded(plan, name, arguments, lambda: run(arguments))
        if violation is None:
            return result
        self._policy_audit("tool.call.policy_warned", name, request_id, violation)
        warning = TextContent(type="text", text=f"Policy warning: {violation.message}")
        return result.model_copy(update={"content": [warning, *result.content]})

    async def _run_full_result(self, plan: Any, arguments: dict[str, Any], request_id: str) -> CallToolResult:
        """The lookup on a worker thread (a client regex over a large result must not stall the Hub); recorded in the plan."""
        return await self._run_recorded(
            plan, FULL_RESULT_TOOL, arguments, lambda: self._full_result_call(arguments, request_id),
        )

    async def _run_recorded(
        self, plan: Any, name: str, arguments: dict[str, Any], call: Callable[[], Awaitable[CallToolResult]],
    ) -> CallToolResult:
        """Run a reserved call and record its outcome in the plan, however it ends: a cancelled, timed-out or
        raising call counts as a failed attempt."""
        ok = False
        try:
            result = await call()
            ok = result_succeeded(result)
        finally:
            policy.record(plan, name, arguments, ok)
        return result

    def _policy_denied(self, name: str, request_id: str, violation: Violation) -> CallToolResult:
        self._policy_audit("tool.call.denied", name, request_id, violation)
        return error_result(f"Policy: {violation.message}")

    def _policy_audit(self, event: str, name: str, request_id: str, violation: Violation) -> None:
        route = self.routes.get(name)  # a Hub tool, or one a route rebuild just removed, has none
        feature, server, tool = (route.feature, route.server_id, route.tool_name) if route else ("hub", "batonworks", name)
        self.audit.write(
            event, level=logging.WARNING, request_id=request_id, feature=feature, server=server,
            tool=tool, reason=f"policy:{violation.rule}",
        )



def _has_execution_args(arguments: dict[str, Any]) -> bool:
    return any(arguments.get(key) is not None for key in ("execution_mode", "orchestrate_model", "execute_model"))
