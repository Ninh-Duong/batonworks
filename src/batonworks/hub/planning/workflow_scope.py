"""Fill-once task context and deterministic tool-specific scope checks."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

from ...core.textnorm import parse_iso
from ...core.child_protocol import error_kind_of, is_envelope, normalize_result
from ...core.tool_meta import entity_arguments, forces_a_sync, picks_a_branch
from .workflow_definition import INPUTS, SOURCE_ROLES


class WorkflowError(ValueError):
    """A safe refusal with no child content."""


class WorkflowBusy(WorkflowError):
    """A call is running on this plan: the refusal says when to try again (`busy`), not that the call was wrong."""


def absolute(value: Any) -> datetime:
    parsed = parse_iso(value)
    if parsed is None or parsed.tzinfo is None:
        raise WorkflowError("Use absolute timestamps with timezones; ask the user for the time window.")
    return parsed.astimezone(UTC)


def fill_context(context: dict[str, Any], inputs: Any, max_chars: int, max_hours: int) -> dict[str, Any]:
    if not isinstance(inputs, dict) or set(inputs) - INPUTS:
        raise WorkflowError("Unknown context input; use the workflow's missing inputs.")
    updated = dict(context)
    for key, value in inputs.items():
        if not isinstance(value, str) or not value.strip() or len(value) > max_chars:
            raise WorkflowError(f"Input {key} must be a bounded, non-empty string.")
        clean = absolute(value).isoformat() if key in {"since", "until"} else value.strip()
        if key == "related_issue_keys":
            keys = [item.strip().upper() for item in clean.split(",")]
            if not all(re.fullmatch(r"[A-Z][A-Z0-9_]*-\d+", item) for item in keys):
                raise WorkflowError("Provide selected related ticket keys separated by commas.")
            clean = ",".join(dict.fromkeys(keys))
        if key == "changed_paths":
            raw_items = [item.strip().replace("\\", "/") for item in clean.split(",") if item.strip()]
            if not raw_items or not all(safe_path(item) for item in raw_items):
                raise WorkflowError("Provide safe relative changed file paths separated by commas.")
            clean = ",".join(dict.fromkeys(PurePosixPath(item).as_posix() for item in raw_items))
        if key == "baseline_env" and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", clean):
            raise WorkflowError("Provide the baseline environment by its name, for example prod.")
        if key == "path" and not safe_path(clean):
            raise WorkflowError("Source path must be relative and stay in the registered project.")
        if key in updated and updated[key] != clean:
            raise WorkflowError(f"Input {key} is locked; ask permission and create a new scoped plan.")
        updated[key] = clean
    if ("since" in updated) != ("until" in updated):
        raise WorkflowError("Supply both since and until together.")
    if "since" in updated:
        span = (absolute(updated["until"]) - absolute(updated["since"])).total_seconds()
        if not 0 < span <= max_hours * 3600:
            raise WorkflowError("Time window must be ordered and within maxWindowHours.")
    return updated


def safe_path(value: str) -> bool:
    path = PurePosixPath(value.replace("\\", "/"))
    return bool(value) and not path.is_absolute() and ".." not in path.parts and ":" not in value and path.parts not in {(), (".",)}


def missing_inputs(context: dict[str, Any], required: list[str] | tuple[str, ...]) -> list[str]:
    missing = []
    for key in dict.fromkeys(required):
        if key == "source_selection":
            if not source_projects(context):
                missing.append("source_selection")
        elif key == "window":
            missing.extend(name for name in ("since", "until") if name not in context)
        elif key == "log_target":
            if not all(context.get(name) for name in ("organization", "stream", "field")):
                missing.append("log_target")
        elif not context.get(key):
            missing.append(key)
    return list(dict.fromkeys(missing))


def source_projects(context: dict[str, Any]) -> set[str]:
    return {context[key] for key in SOURCE_ROLES if context.get(key)}


def related_issues(context: dict[str, Any]) -> set[str]:
    return set(context.get("related_issue_keys", "").split(",")) - {""}


def changed_paths(context: dict[str, Any]) -> set[str]:
    return set(context.get("changed_paths", "").split(",")) - {""}


# Arguments that, when a call names them, must equal the plan's value of the same name.
PLAN_VALUES = ("project", "env", "rcid", "issue_key", "pr_url", "organization", "stream", "field", "service")


def check_scope(meaning: dict[str, Any], arguments: dict[str, Any], context: dict[str, Any], max_limit: int,
                paths: set[str], projects: set[str] | None = None, issues: set[str] | None = None, *,
                baseline: bool = False) -> None:
    """Check a call against the plan's scope and the tool's declared `scope` (docs/child-protocol.md), in a fixed order.
    In a stage with `baseline_reads`, a code tool's branch `env` may differ from the plan's (spec 019)."""
    entities = set((meaning.get("entities") or {}).values())
    allowed = {"project": projects, "issue_key": issues}
    for key in PLAN_VALUES:
        if allowed.get(key) is not None and key in entities:
            continue
        if key == "env" and baseline and picks_a_branch(meaning):
            check_baseline_env(arguments.get("env"), context)
            continue  # a baseline read of another branch; the policy checks the project's environments
        if key in arguments and key in context and arguments[key] != context[key]:
            raise WorkflowError(f"Pass exactly the plan's {key}.")
    if forces_a_sync(arguments):
        raise WorkflowError("Forced refresh requires a separate explicit request and custom scoped plan.")
    scope, names = meaning.get("scope") or {}, entity_arguments(meaning)
    for entity in scope.get("bind", ()):
        check_bound(names.get(entity, entity), entity, arguments, context, allowed.get(entity))
    for entity in scope.get("bind_if_planned", ()):
        if entity in context:
            check_bound(names.get(entity, entity), entity, arguments, context, None)
    for name in scope.get("nonempty", ()):
        if not isinstance(arguments.get(name), str) or not arguments[name].strip():
            raise WorkflowError(f"Provide a non-empty {name} from the plan or the listed evidence.")
    for name, values in (scope.get("enum") or {}).items():
        if arguments.get(name) not in values:
            raise WorkflowError(f"Pass {name} as one of: {', '.join(map(str, values))}.")
    if scope.get("path_gate"):
        check_path(arguments.get(scope["path_gate"]), context, paths, projects)
    if scope.get("window"):
        check_window(arguments, context, scope["window"]["from"], scope["window"]["to"])
    if scope.get("limit"):
        check_limit(arguments.get(scope["limit"]), max_limit)


def check_baseline_env(env: Any, context: dict[str, Any]) -> None:
    """With a confirmed baseline (spec 019), a baseline stage reads only the target (the plan's env) or that baseline."""
    baseline = context.get("baseline_env")
    if baseline is not None and "env" in context and env not in (context["env"], baseline):
        raise WorkflowError(f"Read only the target environment '{context['env']}' or the confirmed baseline '{baseline}'.")


def check_bound(name: str, entity: str, arguments: dict[str, Any], context: dict[str, Any], allowed: set[str] | None) -> None:
    """The argument carrying `entity` equals the plan's value, or is in the plan's confirmed set when it has one."""
    if allowed is None:
        if entity not in context or arguments.get(name) != context[entity]:
            raise WorkflowError(f"Supply the bound {entity}; ask for missing context first.")
    elif arguments.get(name) not in allowed:
        raise WorkflowError("Use only a confirmed source project alias." if entity == "project"
                            else "Read only the explicitly confirmed related tickets.")


def check_path(path: Any, context: dict[str, Any], paths: set[str], projects: set[str] | None) -> None:
    user_paths = ({context.get("path")} if projects is None else set()) | changed_paths(context)
    if not isinstance(path, str) or not safe_path(path) or path not in paths | user_paths:
        raise WorkflowError("Read only a searched, caller-discovered, or bound source path.")


def check_limit(limit: Any, max_limit: int) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= max_limit:
        raise WorkflowError(f"Pass an explicit limit between 1 and {max_limit}.")


def check_window(arguments: dict[str, Any], context: dict[str, Any], start: str = "from", end: str = "to") -> None:
    actual = (absolute(arguments.get(start)), absolute(arguments.get(end)))
    expected = (absolute(context.get("since")), absolute(context.get("until")))
    if actual != expected:
        raise WorkflowError("Use exactly the plan's absolute from/to window.")


def _extract_paths(data: dict[str, Any], max_items: int, max_chars: int) -> tuple[str, ...]:
    raw: list[Any] = []
    for key in ("matches", "callers", "frames"):
        items = data.get(key)
        if isinstance(items, list):
            raw.extend(item.get("path") for item in items if isinstance(item, dict))
    target = data.get("target")
    if isinstance(target, dict):
        raw.append(target.get("path"))
    raw.append(data.get("path"))
    return tuple(dict.fromkeys(p for p in raw if isinstance(p, str) and len(p) <= max_chars and safe_path(p)))[:max_items]


# A `file` evidence ref is `<project>:<path>`, with an optional `:<line>` or `:<start>-<end>` (docs/child-protocol.md).
_FILE_REF = re.compile(r"[^:]+:(.+?)(?::\d+(?:-\d+)?)?")


def evidence_paths(result: Any, max_items: int, max_chars: int) -> tuple[str, ...]:
    """The paths of the `file` evidence in a result's envelope. Only a tool that declares `unlocks: file_path` calls
    this (SRC-R01): a trace names files too, and unlocks nothing."""
    envelope = getattr(result, "structured_content", None)
    items = envelope.get("evidence") if is_envelope(envelope) else None
    refs = (item.get("ref") for item in items or () if isinstance(item, dict) and item.get("type") == "file")
    found = (m[1] for ref in refs if isinstance(ref, str) and (m := _FILE_REF.fullmatch(ref)))
    return tuple(dict.fromkeys(p for p in found if len(p) <= max_chars and safe_path(p)))[:max_items]


def result_observations(result: Any, max_items: int, max_chars: int) -> dict[str, Any]:
    """Keep only bounded scope anchors and completeness flags, never arbitrary result text. Behind a result envelope
    the payload is its `data`, else the JSON of the text, as for a plain result."""
    data = getattr(result, "structured_content", None)
    envelope = data if is_envelope(data) else {}
    if envelope:
        data = envelope.get("data")
    if not isinstance(data, dict):
        for block in getattr(result, "content", ()) or ():
            try:
                candidate = json.loads(getattr(block, "text", ""))
            except (ValueError, TypeError):
                continue
            if isinstance(candidate, dict):
                data = candidate
                break
    assets = asset_names(result, max_items, max_chars)
    if not isinstance(data, dict):
        return {"complete": None, "paths": (), "revision": None, "assets": assets}
    paths = _extract_paths(data, max_items, max_chars)
    revision = data.get("source_commit") or data.get("revision")
    revision = str(revision) if isinstance(revision, (str, int)) else None
    revision = revision if revision and len(revision) <= max_chars else None
    matches = data.get("matches")
    total = data.get("total")
    cut = isinstance(matches, list) and isinstance(total, int) and total > len(matches)
    incomplete = bool(data.get("truncated") or data.get("next_offset") is not None or data.get("warning") or data.get("warnings") or cut
                      or envelope.get("status") == "partial")
    complete = data.get("complete") if isinstance(data.get("complete"), bool) else None
    return {"complete": False if incomplete else complete, "paths": paths, "revision": revision, "assets": assets}


def asset_names(result: Any, max_items: int, max_chars: int) -> tuple[str, ...]:
    names = []
    for block in getattr(result, "content", ()) or ():
        text = getattr(block, "text", "")
        names.extend(re.findall(r"assets/([^\s\)\]\"<>]+)", text))
    data = getattr(result, "structured_content", None)
    if isinstance(data, dict):
        for item in data.get("attachments", []) if isinstance(data.get("attachments"), list) else []:
            if isinstance(item, dict) and isinstance(item.get("filename"), str):
                names.append(item["filename"].removeprefix("assets/"))
    return tuple(dict.fromkeys(name for name in names if len(name) <= max_chars and safe_path(name)))[:max_items]


# The receipt's error kind for a result envelope's: an access problem blocks the workflow; a cache miss may be synced.
_RECEIPT_KINDS = {"no_access": "access", "not_configured": "access", "cache_missing": "cache_missing"}


def error_kind(result: Any) -> str | None:
    """A failed result's receipt error kind: the envelope's `error.kind`, or the kind its text names."""
    envelope = normalize_result(result, "")
    text = "\n".join(getattr(block, "text", "") for block in getattr(result, "content", ()) or ())
    return _RECEIPT_KINDS.get(envelope["error"]["kind"] if "error" in envelope else error_kind_of(text))
