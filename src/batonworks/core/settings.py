"""Operator tunables: one optional `settings` object in the Hub config, with every default defined here.

    "settings": {"http": {"port": 8765}, "jobs": {"maxActive": 3}, "logs": {"maxBytes": 10485760}}

A missing group or key keeps its default. An unknown group or key, or a value of the wrong type or out of
range, stops the Hub with a ConfigError that names it, so a typo never silently keeps a default. The one
exception is a key in RETIRED_SETTINGS: a setting that was removed is ignored and logged once as a warning
that names the key (never its value), so an existing config still loads. Keys are camelCase, like the rest
of the Hub config. The values are passed to the objects that use them when the service (or the stdio Hub)
starts; modules never read this file themselves.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

# Hard bound on a usage-report offset, shared by the job store and the activity routes (not an operator tunable).
MAX_ACTIVITY_OFFSET = 1_000_000

from .config import ConfigError, settings_block

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class HttpSettings:
    # The Hub always binds to 127.0.0.1; only the port can move. HTTP clients' URLs must follow it.
    port: int = 8765
    shutdown_drain_seconds: float = 20.0


@dataclass(frozen=True)
class BridgeSettings:
    # The stdio bridge (batonworks-bridge) to the shared service. The bridge does not load the Hub config: the service
    # writes these values into service.json at start and the bridge reads them there.
    presence_retry_seconds: float = 5.0
    # Connect and write timeout of the bridge's HTTP clients.
    connect_timeout_seconds: float = 60.0
    # Read timeout of the client that forwards tool calls, so a service that froze does not hold a client for ever. It must
    # outlast the longest call: the workflow lock wait (180 s) plus a batch (120 s) plus a margin.
    read_timeout_seconds: float = 360.0


DEFAULT_BRIDGE = BridgeSettings()  # the default of a function argument: the bridge's settings until it reads service.json


@dataclass(frozen=True)
class ProtocolSettings:
    # Argument checks against a child's input schema: off, warn (audit only), or enforce (reject invalid calls).
    validate_arguments: str = "warn"
    # Quiet time before one notifications/tools/list_changed is sent for a burst of tool changes.
    list_changed_debounce_seconds: float = 1.0
    # ttlMs of tools/list results; 0 tells clients not to cache them.
    tools_list_ttl_ms: int = 0
    # Which child tools tools/list returns: all allowlisted tools, or only servers named by active plans.
    tool_exposure: str = "all"
    # While a child call or a batch runs, the Hub sends a progress notification this often to a client that sent a progress
    # token, so a long call does not look frozen; 0 turns it off.
    progress_heartbeat_seconds: float = 5.0


@dataclass(frozen=True)
class SecuritySettings:
    # Tool definition pins (config/private/tool_pins.json): off, warn (audit), or enforce (block changed/suspicious).
    tool_pin_mode: str = "warn"
    # Longest tool description accepted without a finding.
    max_description_chars: int = 4096
    # Redact known child secrets and credential token shapes from CallToolResult text returned to clients.
    redact_results: bool = True


@dataclass(frozen=True)
class ChildrenSettings:
    # A dropped child is reconnected after `reconnect_initial_seconds`, doubling up to `reconnect_max_seconds`.
    reconnect_initial_seconds: float = 1.0
    reconnect_max_seconds: float = 60.0
    # Longest the Hub waits for children at start; a child that has not answered by then joins later.
    startup_wait_seconds: float = 10.0
    # Calls one child serves at once, for every client and for batch items. A call over the limit waits for a slot, and the
    # child's own timeout starts only when it gets one. Keep it below `batch.maxCalls`, or a batch is never held back.
    max_concurrent_calls: int = 4
    # Timeout of a tool declared `kind: check` or `probe: true` (core/tool_meta.is_probe): they fail in seconds, not after the full call timeout.
    probe_timeout_seconds: float = 15.0
    # Longest the Hub waits for each of a BCP child's `baton_describe` and `baton_health` answers after it connects.
    describe_timeout_seconds: float = 5.0
    # `strict`: a child without `baton_describe` is rejected; `legacy`: it still connects, routed without meanings (an outside server).
    protocol_mode: str = "strict"


@dataclass(frozen=True)
class LogSettings:
    # logs/batonworks.jsonl and each child's stderr log rotate at this size, keeping `backups` older audit files.
    max_bytes: int = 5 * 1024 * 1024
    backups: int = 3


@dataclass(frozen=True)
class CacheSettings:
    max_entries: int = 256
    max_bytes: int = 4 * 1024 * 1024


@dataclass(frozen=True)
class ResultsSettings:
    # Longest `regex` a client may pass to `hub__get_full_result`; a longer one is refused.
    full_result_max_regex_chars: int = 256
    # Most characters of one line or row a `regex` is run on; longer ones are matched on their start, and the answer says so.
    full_result_max_regex_line_chars: int = 1024
    # Most characters of code and ticket reads one answer returns whole (shared by the reads of a batch); more is cut at the end.
    whole_read_chars: int = 48000


@dataclass(frozen=True)
class JobSettings:
    max_active: int = 2
    retention_days: int = 30
    max_window_hours: int = 168
    # The time a run keeps after its budget ends to close with a report (the key keeps its old name).
    coordinator_seconds: float = 90.0
    tool_result_chars: int = 6000
    context_chars: int = 48000
    # Ask the model provider to cache the stable part of each prompt (tool list first).
    prompt_cache: bool = True
    # The model provider: the request timeout and the output budget of each call.
    provider_timeout_seconds: float = 60.0
    provider_output_tokens: int = 2048
    # The input and output budget of the Analyst and the Code reviewer (the keys keep their old coordinator names).
    coordinator_input_chars: int = 12000
    coordinator_output_tokens: int = 1200
    # The default page size of hub__get_job_detail and the longest question hub__submit_issue accepts.
    detail_page_limit: int = 2000
    question_max_chars: int = 5000


@dataclass(frozen=True)
class KbSettings:
    """The knowledge base tools `kb__search` and `kb__read` (hub/kb.py)."""
    max_file_bytes: int = 256 * 1024
    search_limit: int = 10
    read_lines: int = 200


@dataclass(frozen=True)
class FlowSettings:
    """Ceilings of one pipeline run (flow/budget.py); a pipeline file may set lower values, never higher."""
    max_seconds: float = 15 * 60
    max_calls: int = 30
    max_rounds_per_agent: int = 8
    review_rounds: int = 2
    gate_wait_minutes: float = 30.0
    # Longest one Planner answer may take (the plan of a run, or a follow-up question); then the run ends in its planning-failed ending.
    planner_timeout_seconds: float = 90.0


@dataclass(frozen=True)
class ActivitySettings:
    # The activity UI's recorder: events written per batch, the longest wait for a batch, and the queue bound.
    batch_size: int = 50
    batch_seconds: float = 1.0
    queue_limit: int = 10000
    # The activity stream sends a keep-alive comment after this many seconds without an event.
    stream_keepalive_seconds: float = 15.0


@dataclass(frozen=True)
class BatchSettings:
    max_calls: int = 8
    timeout_seconds: float = 120.0
    pack_chars: int = 9500


@dataclass(frozen=True)
class PolicySettings:
    workflow_input_max_chars: int = 2000
    workflow_max_receipts: int = 128
    workflow_max_limit: int = 50
    # Longest a concurrent workflow call waits on the plan's execution lock before being refused. Calls on one plan run one
    # at a time, so this covers the slowest holder: a batch (120 s) or a ticket read, sync and read chain.
    workflow_lock_timeout_seconds: float = 180.0
    # enforce: refuse calls that break the client's hub__plan; warn: run them with a warning; off: no plan needed.
    mode: str = "enforce"
    # Plans kept in memory; the least recently used is dropped, and a call naming it must plan again.
    max_plans: int = 256
    # Playbook confirmation (docs/usage-policy.md): session asks once per client session whether to plan automatically or
    # to confirm each plan; always asks before every plan; ambiguous asks unless exactly one playbook matches the task;
    # off never asks. A confirmation token lives confirm_token_seconds and is used once.
    confirm_playbook: str = "session"
    # Execution profile confirmation: "always" confirms per-client execution mode and models on new plans; "off" uses profile defaults.
    confirm_execution: str = "always"
    confirm_token_seconds: float = 600.0
    # A write the Chat page of batonworks Status asked for waits this long for the user, and an approval is usable this long.
    write_approval_seconds: float = 600.0
    # An identical call that already succeeded is refused, unless this many seconds have passed (0: always refused).
    repeat_after_seconds: float = 0.0
    # Connection checks: allowed only after a failed call, or when the plan says the user asked for checks.
    # Listing OpenObserve organizations is discovery, not a check; playbooks pass the project's targets instead.
    health_check_tools: tuple[str, ...] = (
        "jira__check_connection",
        "pr__check_bitbucket_connection",
        "source__check_connection",
        "sql__check_connection",
    )


@dataclass(frozen=True)
class BitnetSettings:
    # Local BitNet extension (docs/bitnet.md). Used only when the `bitnet` extension is on.
    port: int = 8766
    threads: int = 0
    model: str = "BitNet-b1.58-2B-4T"
    max_restarts: int = 3
    plan_timeout_seconds: float = 3.0
    condense_timeout_seconds: float = 8.0
    condense_min_chars: int = 9000
    full_result_ttl_seconds: float = 1800.0
    full_result_max_entries: int = 50
    # Total bytes of the original results kept in memory; the oldest are dropped first.
    full_result_max_bytes: int = 32 * 1024 * 1024
    # The sidecar: the context window in tokens, the health check timeout, and the recheck timeout while it runs.
    sidecar_context_tokens: int = 4096
    sidecar_health_seconds: float = 0.5
    sidecar_recheck_seconds: float = 1.0
    # How long a stop waits for an install to end at its next chunk, and the size of the chunks the condenser reads.
    setup_wait_seconds: float = 5.0
    condense_chunk_chars: int = 10000
    # Install from the desktop app: the GitHub repository whose Release carries the prebuilt runtime and the
    # model manifest, the time without data before a download fails, and the free space needed before it starts.
    release_repository: str = "Ninh-Duong/batonworks"
    download_timeout_seconds: float = 60.0
    min_free_bytes: int = 3 * 1024 * 1024 * 1024


@dataclass(frozen=True)
class Settings:
    http: HttpSettings = field(default_factory=HttpSettings)
    bridge: BridgeSettings = field(default_factory=BridgeSettings)
    protocol: ProtocolSettings = field(default_factory=ProtocolSettings)
    security: SecuritySettings = field(default_factory=SecuritySettings)
    children: ChildrenSettings = field(default_factory=ChildrenSettings)
    logs: LogSettings = field(default_factory=LogSettings)
    cache: CacheSettings = field(default_factory=CacheSettings)
    results: ResultsSettings = field(default_factory=ResultsSettings)
    jobs: JobSettings = field(default_factory=JobSettings)
    kb: KbSettings = field(default_factory=KbSettings)
    flow: FlowSettings = field(default_factory=FlowSettings)
    batch: BatchSettings = field(default_factory=BatchSettings)
    policy: PolicySettings = field(default_factory=PolicySettings)
    bitnet: BitnetSettings = field(default_factory=BitnetSettings)
    activity: ActivitySettings = field(default_factory=ActivitySettings)


# Lowest accepted value per key; everything else must only be positive. The port stays out of the
# privileged range, and a batch needs at least two calls to be one.
_MINIMUMS = {
    ("http", "port"): 1024,
    ("logs", "backups"): 0,
    ("batch", "max_calls"): 2,
    ("bitnet", "port"): 1024,
    ("bitnet", "threads"): 0,
    ("flow", "review_rounds"): 0,
    ("kb", "search_limit"): 1,
    ("kb", "read_lines"): 1,
    ("protocol", "list_changed_debounce_seconds"): 0,
    ("protocol", "tools_list_ttl_ms"): 0,
    ("protocol", "progress_heartbeat_seconds"): 0,
    ("policy", "repeat_after_seconds"): 0,
}
_MAXIMUMS = {
    ("http", "port"): 65535, ("bitnet", "port"): 65535,
    ("children", "describe_timeout_seconds"): 60,
    ("kb", "search_limit"): 20, ("kb", "read_lines"): 400,
}
# Settings that were removed (group -> JSON keys). A config that still holds one loads: the key is ignored and
# a warning names it. Documented in docs/settings.md ("Retired settings"); an unknown key still fails.
RETIRED_SETTINGS = {
    "jobs": ("maxQueued", "approvalCodeMinutes", "coordinatorSummaryChars", "maxChildCalls", "specialistMaxRounds", "maxJobSeconds"),
    "policy": ("workflowInitialWindowSeconds",),
    "batch": ("maxPerChild",),
    "bitnet": ("summaryInputChars", "summaryOutputTokens", "summaryTimeoutSeconds"),
}
# Whole settings groups that were removed. A config that still holds one loads: the group is ignored and one warning names it.
RETIRED_GROUPS = ("dashboard",)
# Text settings and the values each accepts.
_CHOICES = {
    ("policy", "mode"): ("enforce", "warn", "off"),
    ("policy", "confirm_playbook"): ("session", "always", "ambiguous", "off"),
    ("policy", "confirm_execution"): ("always", "off"),
    ("protocol", "validate_arguments"): ("off", "warn", "enforce"),
    ("protocol", "tool_exposure"): ("all", "planned"),
    ("security", "tool_pin_mode"): ("off", "warn", "enforce"),
    ("children", "protocol_mode"): ("legacy", "strict"),
}


def load_settings(config_path: str | Path | None = None) -> Settings:
    return parse_settings(settings_block(config_path))


def parse_settings(raw: dict[str, Any]) -> Settings:
    groups = {_camel(item.name): item for item in fields(Settings)}
    for group in RETIRED_GROUPS:
        if group in raw:
            _LOG.warning("setting group %s is no longer used; remove it", group)
    unknown = sorted(set(raw) - set(groups) - set(RETIRED_GROUPS))
    if unknown:
        raise ConfigError(f"Unknown settings group: {unknown[0]}")
    values = {}
    for key, item in groups.items():
        value = raw.get(key, {})
        if not isinstance(value, dict):
            raise ConfigError(f"settings.{key} must be an object")
        values[item.name] = _parse_group(item.name, item.default_factory, value)
    return Settings(**values)


def _without_retired(group: str, raw: dict[str, Any]) -> dict[str, Any]:
    """`raw` without the retired keys of the group, each warned about by name once."""
    retired = [key for key in RETIRED_SETTINGS.get(group, ()) if key in raw]
    for key in retired:
        _LOG.warning("setting %s.%s is no longer used; remove it", group, key)
    return {key: value for key, value in raw.items() if key not in retired}


def _parse_group(group: str, cls: type, raw: dict[str, Any]) -> Any:
    raw = _without_retired(_camel(group), raw)
    keys = {_camel(item.name): item for item in fields(cls)}
    unknown = sorted(set(raw) - set(keys))
    if unknown:
        raise ConfigError(f"Unknown setting: settings.{_camel(group)}.{unknown[0]}")
    defaults = cls()
    values = {}
    for key, item in keys.items():
        value = raw.get(key, getattr(defaults, item.name))
        values[item.name] = _checked(f"settings.{_camel(group)}.{key}", (group, item.name), value,
                                     type(getattr(defaults, item.name)))
    return cls(**values)


def _checked(label: str, key: tuple[str, str], value: Any, kind: type) -> Any:
    if kind is str:
        if key in _CHOICES:
            return _checked_choice(label, key, value)
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"{label} must be a non-empty string")
        return value.strip()
    if kind is bool:
        return _checked_flag(label, value)
    if kind is tuple:
        return _checked_names(label, value)
    return _checked_number(label, key, value, kind)


def _checked_flag(label: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{label} must be true or false")
    return value


def _checked_choice(label: str, key: tuple[str, str], value: Any) -> str:
    choices = _CHOICES[key]
    if value not in choices:
        raise ConfigError(f"{label} must be one of: {', '.join(choices)}")
    return value


def _checked_names(label: str, value: Any) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)) or not all(isinstance(item, str) and item for item in value):
        raise ConfigError(f"{label} must be a list of tool names")
    return tuple(value)


def _checked_number(label: str, key: tuple[str, str], value: Any, kind: type) -> int | float:
    wrong_kind = kind is int and not isinstance(value, int)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or wrong_kind or not math.isfinite(value):
        raise ConfigError(f"{label} must be {'a whole number' if kind is int else 'a number'}")
    low, high = _MINIMUMS.get(key), _MAXIMUMS.get(key)
    if (value <= 0 if low is None else value < low) or (high is not None and value > high):
        bounds = f"between {low} and {high}" if high is not None else (f"at least {low}" if low is not None else "positive")
        raise ConfigError(f"{label} must be {bounds}")
    return kind(value)


def _camel(name: str) -> str:
    return re.sub(r"_([a-z])", lambda match: match.group(1).upper(), name)
