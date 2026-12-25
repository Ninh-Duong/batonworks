"""Bounded workflow execution facts, fill-once context and client-reported decisions."""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime
from time import monotonic
from typing import Any

from .workflow_definition import WorkflowDefinition, SOURCE_ROLES, REVIEW_SELECTION, node_tier
from .workflow_scope import WorkflowBusy, WorkflowError, absolute, check_scope, fill_context, missing_inputs, source_projects, related_issues
from ...core.settings import JobSettings, PolicySettings
from ...core.tool_meta import entity_arguments


@dataclass(frozen=True)
class Receipt:
    receipt_id: str
    tool: str
    stage: str
    outcome: str
    duration_ms: int
    result_id: str | None = None
    complete: bool | None = None
    paths: tuple[str, ...] = ()
    revision: str | None = None
    error_kind: str | None = None
    file_id: str | None = None
    assets: tuple[str, ...] = ()
    project: str | None = None
    issue_key: str | None = None
    status: str | None = None  # the result envelope's status (docs/child-protocol.md)
    evidence: tuple[str, ...] = ()  # its evidence IDs, each prefixed with the server
    env: str | None = None  # the environment whose branch a source read used (spec 019)


# What only the Hub's own checks read, or the result itself already showed.
_INTERNAL_FIELDS = frozenset({"paths", "evidence", "assets", "duration_ms", "revision", "file_id"})


def receipt_view(receipt: Receipt) -> dict[str, Any]:
    """A receipt as `hub__workflow status` lists it: no internal, empty or unremarkable field."""
    return {key: value for key, value in asdict(receipt).items()
            if key not in _INTERNAL_FIELDS and value is not None and (key, value) not in (("complete", True), ("status", "ok"))}


@dataclass
class Workflow:
    definition: WorkflowDefinition
    context: dict[str, Any]
    max_receipts: int
    max_limit: int
    max_input_chars: int = PolicySettings().workflow_input_max_chars
    max_window_hours: int = JobSettings().max_window_hours
    stage: str = ""
    receipts: dict[str, Receipt] = field(default_factory=dict)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    started: float = field(default_factory=monotonic)
    stopped: float | None = None
    outcome: str | None = None
    refusals: int = 0
    revision: str | None = None
    # Exposed tool name -> what its child declares (docs/child-protocol.md); every rule below reads this, never a name.
    meanings: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.stage = self.stage or self.entry()

    def entry(self) -> str:
        return next((stage for key, stage in (self.definition.entry_choices or {}).items() if self.context.get(key)), self.definition.entry)

    @property
    def window(self) -> tuple[datetime, datetime] | None:
        if "since" not in self.context:
            return None
        return absolute(self.context["since"]), absolute(self.context["until"])

    def node(self) -> dict[str, Any]:
        return self.definition.nodes.get(self.stage, {"tools": [], "reports": {}})

    def missing(self) -> list[str]:
        if self.stage in {"finished", "blocked", "superseded", "ready"}:
            return []
        return missing_inputs(self.context, [*self.definition.inputs, *self.node().get("requires", [])])

    def active_tier(self) -> str:
        return "orchestrate" if self.missing() else node_tier(self.stage, self.node())

    def status(self, *, full: bool = False) -> dict[str, Any]:
        """What the next step needs; `full` adds the scope, the counters and the history, which grows with every call."""
        state = {
            "stage": "awaiting_input" if self.missing() else self.stage, "active_stage": self.stage,
            "active_tier": self.active_tier(),
            "missing_inputs": self.missing(), "allowed_tools": self.allowed_tools(),
            "report_options": [*self.node()["reports"], "access_blocked"], "outcome": self.outcome,
            "calls_left": self.max_receipts - len(self.receipts), "limitations": self.limitations(),
        }
        if not full:
            return state
        return {
            **state, **self.metrics(), "busy": self.lock.locked(), "revision": self.revision, "calls": len(self.receipts),
            "scope": {key: value for key, value in self.context.items() if key in {"project", "env", "rcid", "service", "issue_key", "pr_url", "query", "glob", "path", "since", "until"} | REVIEW_SELECTION},
            "refusals": self.refusals, "failed": sum(r.outcome != "succeeded" for r in self.receipts.values()),
            "receipts": [receipt_view(receipt) for receipt in self.receipts.values()], "decisions": list(self.decisions),
        }

    def metrics(self) -> dict[str, int]:
        return {"tool_ms": sum(r.duration_ms for r in self.receipts.values()),
                "elapsed_ms": round(((self.stopped or monotonic()) - self.started) * 1000)}

    def meaning(self, tool: str) -> dict[str, Any]:
        return self.meanings.get(tool, {})

    def carries(self, tool: str, entity: str) -> bool:
        """True when the tool takes an argument that names `entity` (a project, a ticket, a pull request...)."""
        return entity in (self.meaning(tool).get("entities") or {}).values()

    def _reads(self, tool: str, evidence: str) -> bool:
        meaning = self.meaning(tool)
        return meaning.get("kind") == "read" and evidence in meaning.get("evidence", ())

    def ticket_read(self, tool: str) -> bool:
        return self._reads(tool, "ticket")

    def source_read(self, tool: str) -> bool:
        return self._reads(tool, "file") and self.carries(tool, "project")

    def limitations(self) -> list[str]:
        notes = []
        if any(self.meaning(r.tool).get("kind") == "search" and "file" in self.meaning(r.tool).get("evidence", ())
               for r in self.receipts.values()):
            notes.append("File search scans a bounded set of files and may be truncated; do not infer an exact repository-wide count.")
        if self.definition.multi_ticket:
            read = {r.issue_key for r in self.receipts.values() if self.ticket_read(r.tool) and r.outcome == "succeeded"}
            missing = related_issues(self.context) - read
            if missing:
                notes.append("Selected related ticket evidence is not available: " + ", ".join(sorted(missing)))
        return notes

    def allowed_tools(self) -> list[str]:
        return [] if self.missing() else list(self.node()["tools"])

    def provide_input(self, inputs: Any) -> None:
        self._idle()
        if self.stage in {"blocked", "ready"}:
            raise WorkflowError("This stage does not accept more context.")
        updated = self.input_context(inputs)
        self.context = updated
        if not self.receipts:
            self.stage = self.entry()

    def input_context(self, inputs: Any) -> dict[str, Any]:
        """Source roles can be adjusted before confirmation; confirmed scope can never grow."""
        self._idle()
        base = dict(self.context)
        if isinstance(inputs, dict) and set(inputs) & REVIEW_SELECTION:
            if set(inputs) & SOURCE_ROLES and not self.definition.multi_source:
                raise WorkflowError("This workflow does not support role-based source selection.")
            if "related_issue_keys" in inputs and not self.definition.multi_ticket:
                raise WorkflowError("This workflow does not support related-ticket selection.")
            if "changed_paths" in inputs and not any("changed_paths" in n.get("requires", ()) for n in self.definition.nodes.values()):
                raise WorkflowError("This workflow does not support changed-path selection.")
            confirmed = (
                any(d["decision"] in {"sources_confirmed", "impact_analyzed", "risks_confirmed"} for d in self.decisions)
                or any(self.carries(r.tool, "project") for r in self.receipts.values())
            )
            tickets_locked = (
                confirmed or any(d["decision"] == "related_reviewed" for d in self.decisions)
                or (self.stage != "confirm_sources" and any(d["decision"] == "ticket_reviewed" for d in self.decisions))
            )
            editable = (set() if confirmed else (SOURCE_ROLES | {"changed_paths", "baseline_env"})) | (set() if tickets_locked else {"related_issue_keys"})
            locked_keys = (set(inputs) & REVIEW_SELECTION) - editable
            if locked_keys - set(base):
                raise WorkflowError("Review scope is confirmed; start a new scoped plan to add selections.")
            base = {key: value for key, value in base.items() if key not in set(inputs) & editable}
            inputs = {key: value for key, value in inputs.items() if key not in editable or value != ""}
        return fill_context(base, inputs, self.max_input_chars, self.max_window_hours)

    def check(self, tool: str, arguments: dict[str, Any]) -> None:
        if tool not in self.allowed_tools():
            raise WorkflowError("Use hub__workflow status: provide missing context or use this stage's allowed tools.")
        if len(self.receipts) >= self.max_receipts:
            raise WorkflowError("Workflow call budget exhausted; finish with the available evidence.")
        paths = {path for ref in self.receipts.values() if self.carries(ref.tool, "project") and ref.outcome == "succeeded"
                 and ref.project == arguments.get("project") for path in ref.paths}
        projects = source_projects(self.context) if self.definition.multi_source else None
        issues = related_issues(self.context) if self.definition.multi_ticket and self.node().get("ticket_scope") == "related" else None
        check_scope(self.meaning(tool), arguments, self.context, self.max_limit, paths, projects, issues,
                    baseline=bool(self.node().get("baseline_reads")))
        for key, value in self.node().get("arguments", {}).get(tool, {}).items():
            if arguments.get(key) != value:
                raise WorkflowError(f"Pass this stage's required {key}.")
        self._check_ticket(tool, arguments)
        predecessor = self.node().get("after", {}).get(tool)
        same_file = self.carries(tool, "file_id") and bool(predecessor) and self.carries(predecessor, "file_id")
        file_id = str(arguments.get(entity_arguments(self.meaning(tool)).get("file_id", "file_id")))
        if predecessor and not any(r.tool == predecessor and r.outcome == "succeeded" and (not same_file or r.file_id == file_id)
                                   for r in self.receipts.values()):
            raise WorkflowError("Read the prerequisite evidence first; dependent calls cannot share a batch.")

    def _check_ticket(self, tool: str, arguments: dict[str, Any]) -> None:
        issue = arguments.get("issue_key")
        reads = [r for r in self.receipts.values() if self.ticket_read(r.tool) and r.issue_key == issue]
        meaning = self.meaning(tool)
        if (meaning.get("scope") or {}).get("requires_prior") == "issue_key" and "asset" in meaning.get("evidence", ()):
            successful = [r for r in reads if r.outcome == "succeeded"]
            assets = set(successful[-1].assets) if successful else set()
            if str(arguments.get("filename", "")).removeprefix("assets/") not in assets:
                raise WorkflowError("Read only an attachment listed by this ticket's successful evidence.")
        if meaning.get("kind") == "cache_sync" and self.carries(tool, "issue_key") and self.node().get("ticket_scope") == "related":
            if not any(r.outcome == "succeeded" or r.error_kind == "cache_missing" for r in reads):
                raise WorkflowError("Read this selected related ticket before requesting its cache refresh.")

    def record(self, tool: str, outcome: str, duration_ms: int, result_id: str | None = None,
               observations: dict[str, Any] | None = None) -> Receipt:
        data = observations or {}
        project = data.get("project") or (self.context.get("project") if self.carries(tool, "project") and not self.definition.multi_source else None)
        issue = data.get("issue_key") or (self.context.get("issue_key") if self.carries(tool, "issue_key") else None)
        receipt = Receipt(f"r{len(self.receipts) + 1}", tool, self.stage, outcome, duration_ms, result_id, project=project, issue_key=issue,
                          **{key: data[key] for key in ("complete", "paths", "revision", "error_kind", "file_id", "assets", "status", "evidence", "env")
                             if key in data})
        self.receipts[receipt.receipt_id] = receipt
        if receipt.error_kind == "access":
            self.stage = "blocked"
        if self.carries(tool, "pr_url") and receipt.revision and outcome == "succeeded":
            if self.revision is not None and self.revision != receipt.revision:
                self.stage = "blocked"
            else:
                self.revision = receipt.revision
        return receipt

    def _default_refs(self, receipts: list[Receipt], decision: Any = None) -> list[str]:
        """The calls an answer without `refs` cites: the successful ones, or all when none succeeded or a failure is reported."""
        succeeded = [r.receipt_id for r in receipts if r.outcome == "succeeded"]
        return succeeded if succeeded and decision != "access_blocked" else [r.receipt_id for r in receipts]

    def report(self, decision: Any, refs: Any = None, needs_source: Any = None) -> None:
        self._idle()
        if refs is None:
            refs = self._default_refs([r for r in self.receipts.values() if r.stage == self.stage], decision)
        if self.missing():
            raise WorkflowError("Provide missing context before reporting this stage.")
        if decision == "sources_confirmed":
            # per alias: a search and a read to map it, and a read of its own in the reverse-impact stage
            minimum = len(related_issues(self.context)) + 3 * len(source_projects(self.context))
            if minimum > self.max_receipts - len(self.receipts):
                raise WorkflowError("Selected review scopes exceed the remaining call budget; reduce the selection.")
        receipts = self._references(refs)
        if self.node().get("interaction"):
            req_all = self.node().get("evidence", [])
            req_any = self.node().get("evidence_any", [])
            ok_all = all(any(r.tool == tool and r.outcome == "succeeded" for r in self.receipts.values()) for tool in req_all)
            ok_any = not req_any or any(r.tool in req_any and r.outcome == "succeeded" for r in self.receipts.values())
            if not (ok_all and ok_any):
                raise WorkflowError("Read the required evidence before confirming this stage.")
        elif not receipts or any(r.stage != self.stage for r in receipts):
            raise WorkflowError("Report references must be from the current stage.")
        if decision != "access_blocked":
            self._check_coverage(decision)
        target = self._next_stage(decision, receipts, needs_source)
        self.decisions.append({"decision": decision, "refs": list(refs), "trust": "client-reported"})
        self.stage = target

    def _check_coverage(self, decision: Any) -> None:
        """The stage's coverage rules: every confirmed source read in this stage (`source_coverage`), its baseline branch
        read too when the stage compares with it (`baseline_reads`, spec 019), and every confirmed related ticket tried."""
        reads = [r for r in self.receipts.values() if self.source_read(r.tool) and r.outcome == "succeeded" and r.stage == self.stage]
        if self.node().get("source_coverage") and source_projects(self.context) - {r.project for r in reads}:
            raise WorkflowError("Read evidence from every confirmed source or finish insufficient with limitations.")
        target_env, baseline = self.context.get("env"), self.context.get("baseline_env")
        if self.node().get("baseline_reads") and decision != "baseline_skipped" and target_env:
            compared = {r.project for r in reads if r.env and r.env != target_env and (baseline is None or r.env == baseline)}
            if source_projects(self.context) - compared:
                raise WorkflowError("Read the baseline branch of every confirmed source, or report baseline_skipped and say "
                                    "why (for example, an alias has no such branch).")
        if self.node().get("ticket_coverage"):
            attempted = {r.issue_key for r in self.receipts.values() if self.ticket_read(r.tool) and r.stage == self.stage}
            if related_issues(self.context) - attempted:
                raise WorkflowError("Attempt each confirmed related ticket or finish insufficient with limitations.")

    def _next_stage(self, decision: Any, receipts: list[Receipt], needs_source: Any) -> str:
        failed = [r for r in receipts if r.outcome != "succeeded"]
        if decision == "access_blocked" and failed:
            return "blocked"
        missing_allowed = decision in {"cache_missing", "cache_stale"} or self.node().get("allow_missing_cache")
        if failed and not (missing_allowed and all(r.error_kind == "cache_missing" for r in failed)):
            raise WorkflowError("Failed calls do not complete a step; retry or report access_blocked.")
        event = decision
        if decision == "findings":
            if not isinstance(needs_source, bool):
                raise WorkflowError("findings requires needs_source true or false.")
            event = "need_source" if needs_source else "sufficient"
        target = self.node()["reports"].get(event)
        if target is None:
            raise WorkflowError("Use a report_option for this stage.")
        return target if isinstance(target, str) else target["present" if self.context.get(target["input"]) else "missing"]

    def finish(self, outcome: Any, refs: Any = None) -> None:
        self._idle()
        if refs is None:
            refs = self._default_refs(list(self.receipts.values()))
        receipts = self._references(refs)
        if outcome not in {"supported", "insufficient", "blocked"}:
            raise WorkflowError("Finish outcome must be supported, insufficient or blocked.")
        if self.stage == "blocked" and outcome != "blocked":
            raise WorkflowError("Blocked workflows must finish blocked.")
        evidence = any(self.meaning(r.tool).get("kind") != "list" for r in receipts)
        if outcome == "supported" and (self.stage != "ready" or not evidence or any(r.outcome != "succeeded" for r in receipts)):
            raise WorkflowError("Supported requires ready stage and successful evidence references.")
        if outcome == "supported" and self.definition.multi_source:
            if source_projects(self.context) - {r.project for r in receipts if self.source_read(r.tool)}:
                raise WorkflowError("Supported source review must reference reads from every confirmed source.")
        if outcome == "supported" and self.definition.multi_ticket:
            read = {r.issue_key for r in receipts if self.ticket_read(r.tool) and r.outcome == "succeeded"}
            if related_issues(self.context) - read:
                raise WorkflowError("Supported review must reference successful reads of every confirmed related ticket.")
        self.outcome, self.stage, self.stopped = outcome, "finished", monotonic()

    def _idle(self) -> None:
        if self.lock.locked():
            raise WorkflowBusy("Calls are active; wait before changing workflow state.")
        if self.stage in {"finished", "superseded"}:
            raise WorkflowError("Workflow is finished or superseded; use its successor or create a new plan.")

    def _references(self, refs: Any) -> list[Receipt]:
        if not isinstance(refs, list) or len(refs) > self.max_receipts:
            raise WorkflowError("refs must be a bounded list of receipt IDs from this plan.")
        if any(not isinstance(ref, str) or ref not in self.receipts for ref in refs):
            raise WorkflowError("Unknown reference; use only receipt IDs from this plan.")
        return [self.receipts[ref] for ref in refs]
