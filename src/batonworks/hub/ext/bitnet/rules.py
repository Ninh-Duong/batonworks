"""Rule-based hints for `hub__plan` (BitNet plan assistance): the playbook, the servers and the environment, read from clear words.

It never reads a time window from words such as "today" or "24h": the user gives log times (COMMON-R09).
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from ....core.extensions import PlanContext, PlanHints
from ....core.textnorm import fold


@dataclass(frozen=True)
class RuleResult:
    hints: PlanHints
    unresolved: frozenset[str]


_ENV_PATTERNS = (
    ("prod", re.compile(r"\b(production|prod|live|moi truong that)\b")),
    ("stg", re.compile(r"\b(staging|stage|stg|uat)\b")),
    ("dev", re.compile(r"\b(development|dev)\b")),
)

_RCID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"
    r"|\b(?:rcid|request\s*id|correlation\s*id)\s*[:=]?\s*\S+"
)
_JIRA_RE = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
_PR_RE = re.compile(r"/(?:pull-requests|pull)/\d+")
# Words that ask for a review of a ticket's requirements, not for the cause of a bug.
_REVIEW_RE = re.compile(r"\b(review|requirements?|impact|before coding|danh gia|yeu cau|truoc khi code)\b")
_CHANGE_RE = re.compile(r"\b(git changes|my changes|working tree|uncommitted|staged|newly coded|new feature)\b")
_SERVICE_RE = re.compile(r"\bservice\s+[\w.-]+")
_ERROR_RE = re.compile(r"\b(errors?|failing|failed|fails?|loi)\b")
_SOURCE_RE = re.compile(r"\b(search|find|count|grep|locate)\b.*\b(code|repository|repo|functions?|methods?|class(?:es)?|symbols?)\b")

_SERVER_KEYWORDS = (
    ("logs", re.compile(r"\b(log|logs|loi|errors?|exceptions?|500)\b")),
    ("sql", re.compile(r"\b(sql|database|db|table|bang|du lieu|query)\b")),
    ("jira", re.compile(r"\b(jira|ticket)\b")),
    ("pr", re.compile(r"\b(pr|pull\s*request)\b")),
    ("source", re.compile(r"\b(source|code|ma\s*nguon)\b")),
)


def _parse_env(folded: str, allowed_envs: tuple[str, ...]) -> str | None:
    valid_set = set(allowed_envs) if allowed_envs else {"dev", "stg", "prod"}
    matched = [env for env, pat in _ENV_PATTERNS if pat.search(folded)]
    if len(matched) == 1 and matched[0] in valid_set:
        return matched[0]
    return None


def _parse_playbook(original: str, folded: str, playbooks: Mapping[str, str]) -> str | None:
    """The playbook of the client rules' routing table that the words point to, when it is installed."""
    if _RCID_RE.search(folded):
        name = "rcid-bug"
    elif _PR_RE.search(original):
        name = "pr-review"
    elif _JIRA_RE.search(original):
        name = "ticket-review" if _REVIEW_RE.search(folded) else "jira-ticket-bug"
    elif _CHANGE_RE.search(folded):
        name = "change-review"
    elif _SERVICE_RE.search(folded) and _ERROR_RE.search(folded):
        name = "service-errors"
    elif _SOURCE_RE.search(folded):
        name = "source-search"
    else:
        return None
    return name if name in playbooks else None


def _parse_servers(folded: str, connected_servers: tuple[str, ...]) -> tuple[str, ...]:
    servers: list[str] = []
    for fragment, pat in _SERVER_KEYWORDS:
        if pat.search(folded):
            srv = next((s for s in connected_servers if fragment in s), None)
            if srv and srv not in servers:
                servers.append(srv)
    return tuple(servers)


def parse_rules(context: PlanContext) -> RuleResult:
    folded = fold(context.task)
    env = _parse_env(folded, context.envs)
    playbook = _parse_playbook(context.task, folded, context.playbooks)
    servers = _parse_servers(folded, context.servers)

    unresolved = {name for name, found in (("playbook", playbook), ("servers", servers), ("env", env)) if not found}
    hints = PlanHints(playbook=playbook, servers=servers, env=env, source="rules")
    return RuleResult(hints=hints, unresolved=frozenset(unresolved))
