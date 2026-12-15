"""Batonworks Child Protocol (BCP) v1: what every child MCP declares so the Hub can use it without child-specific code.

The standard is docs/child-protocol.md; the JSON Schemas are in `schemas/`. This module holds the fixed vocabularies,
loads and validates the schemas, parses a child's manifest (the `baton_describe` result) into `ToolMeaning`s, and checks a
manifest against the tools the child lists. It imports only `core.config`.
"""
from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any

import jsonschema

from .config import SCHEMAS_ROOT

PROTOCOL_MAJOR = 1
RESERVED_TOOLS = ("baton_describe", "baton_health", "baton_fetch")
TOOL_KINDS = ("read", "list", "search", "check", "cache_sync", "write")
ENTITIES = ("project", "env", "issue_key", "pr_url", "rcid", "service", "organization", "stream", "field", "glob",
            "database", "from", "to", "file_path", "file_id", "snapshot")
ERROR_KINDS = ("not_configured", "no_access", "not_found", "cache_missing", "invalid_input", "upstream", "timeout")
_READ_KINDS = frozenset({"read", "list", "search", "check"})
_MAX_PROBLEMS = 5


class ManifestError(Exception):
    """A manifest the Hub cannot use. `reason` is a code from the data model; `detail` names fields, never values."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class ToolMeaning:
    """What one child tool means, as its manifest declares it (data-model.md, ToolMeaning)."""
    name: str
    raw: Mapping[str, Any]

    @property
    def kind(self) -> str:
        return self.raw["kind"]

    @property
    def writes(self) -> str | None:
        return self.raw.get("writes")

    @property
    def writes_anything(self) -> bool:
        return self.writes is not None

    @property
    def entities(self) -> dict[str, str]:
        return dict(self.raw.get("entities", {}))

    @property
    def cache_sync_tool(self) -> str | None:
        return self.raw.get("cache", {}).get("sync_tool")

    def as_meta(self) -> dict[str, Any]:
        """The JSON put on the exposed tool's `_meta`, so clients and agents read the same meaning."""
        return copy.deepcopy(dict(self.raw))


@dataclass(frozen=True)
class Manifest:
    protocol: str
    domain: str
    tools: dict[str, ToolMeaning]


@cache
def load_schema(name: str) -> dict[str, Any]:
    """One of `describe`, `health`, `fetch`, `result` from `schemas/<name>.v1.json`."""
    return json.loads((SCHEMAS_ROOT / f"{name}.v1.json").read_text(encoding="utf-8"))


def validate_payload(name: str, payload: Any) -> list[str]:
    """Schema problems of `payload` (empty when valid): JSON paths and messages, at most a few."""
    validator = jsonschema.Draft202012Validator(load_schema(name))
    errors = sorted(validator.iter_errors(payload), key=lambda error: list(error.absolute_path))
    return [f"{'/'.join(map(str, error.absolute_path)) or '<root>'}: {error.message[:160]}" for error in errors][:_MAX_PROBLEMS]


def supports_protocol(marker: Any) -> bool:
    """True for a `MAJOR.MINOR` string whose major the Hub speaks."""
    if not isinstance(marker, str):
        return False
    major, dot, minor = marker.partition(".")
    return bool(dot) and major.isdigit() and minor.isdigit() and int(major) == PROTOCOL_MAJOR


def parse_manifest(payload: Any) -> Manifest:
    """A validated manifest; raises ManifestError(`invalid_manifest`) naming the first problems."""
    problems = validate_payload("describe", payload)
    if problems:
        raise ManifestError("invalid_manifest", "; ".join(problems))
    tools = {name: ToolMeaning(name, meaning) for name, meaning in payload["tools"].items()}
    return Manifest(protocol=payload["protocol"], domain=payload["domain"], tools=tools)


def _read_only(tool: Any) -> bool:
    annotations = getattr(tool, "annotations", None)
    return getattr(annotations, "read_only_hint", None) is True


def check_against_tools(manifest: Manifest, tools: Mapping[str, Any]) -> list[str]:
    """What does not match between the manifest and the listed tools (empty when all match)."""
    problems = [f"reserved_tool_missing: {name}" for name in RESERVED_TOOLS if name not in tools]
    for name, meaning in manifest.tools.items():
        listed = tools.get(name)
        if listed is None:
            problems.append(f"manifest_tool_missing: {name}")
            continue
        if meaning.writes_anything and _read_only(listed):
            problems.append(f"annotation_mismatch: {name} writes but is readOnlyHint")
        elif meaning.kind in _READ_KINDS and not meaning.writes_anything and not _read_only(listed):
            problems.append(f"annotation_mismatch: {name} is {meaning.kind} but not readOnlyHint")
        sync = meaning.cache_sync_tool
        if sync is not None and sync not in manifest.tools:
            problems.append(f"manifest_tool_missing: {name} cache.sync_tool {sync}")
    return problems


def result_payload(result: Any) -> Any:
    """The JSON a successful tool result carries: its structured content, else its first text block; None otherwise."""
    if getattr(result, "is_error", False):
        return None
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for block in getattr(result, "content", None) or ():
        text = getattr(block, "text", None)
        if isinstance(text, str):
            try:
                return json.loads(text)
            except ValueError:
                return None
    return None
