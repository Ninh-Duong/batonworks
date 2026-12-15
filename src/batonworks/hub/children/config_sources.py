"""Where each child's required settings come from, as the child itself reports through `baton_health`.

The Hub's own check reads only `config/private/mcps/<id>.json`, but a child may keep its accounts in its own
local files. The protocol probe asks a BCP child's `baton_health` (`check: "config"`) once after it connects, and
hands its `groups` (`{"<group-id>": "env|hub|local|default|unset"}`) to `record`. A group the child reports as
set no longer counts as a gap.

A failed probe, or a child without `baton_health`, keeps the gaps read from the Hub file, so an error never hides a
real gap. Only group ids and source words are stored or logged, never values.
"""
from __future__ import annotations

from collections.abc import Mapping

from ...core.audit import AuditLog
from ...core.child_requirements import MissingGroup, remaining_keys


class ConfigSources:
    """The latest source report per child, replaced at each connect."""

    def __init__(self, audit: AuditLog) -> None:
        self.audit = audit
        self._reports: dict[str, dict[str, str]] = {}

    def report(self, server_id: str) -> dict[str, str]:
        return dict(self._reports.get(server_id, {}))

    def reports(self) -> dict[str, dict[str, str]]:
        return {server_id: dict(report) for server_id, report in self._reports.items()}

    def forget(self, server_id: str) -> None:
        """Drop a child's report when it connects without `baton_health`, so an old report never hides a gap."""
        self._reports.pop(server_id, None)

    def record(self, server_id: str, report: dict[str, str]) -> None:
        """Keep a child's source report, from its `baton_health` groups."""
        self._reports[server_id] = dict(report)
        self.audit.write("child_config_status", server_id=server_id, ok=True, groups=report)


def gaps_after_reports(
    keys: Mapping[str, tuple[str, ...]],
    groups: Mapping[str, tuple[MissingGroup, ...]],
    reports: Mapping[str, Mapping[str, str]],
) -> dict[str, list[str]]:
    """Each child's remaining missing key paths once its own report is applied; children with none left are omitted."""
    remaining: dict[str, list[str]] = {}
    for server_id, file_keys in keys.items():
        gaps = groups.get(server_id)
        left = remaining_keys(gaps, reports.get(server_id)) if gaps is not None else file_keys
        if left:
            remaining[server_id] = list(left)
    return remaining
