"""Names of the audit events that Hub modules write, outside the literal `log.write("...")` calls.

Each name is a row in the event table of docs/security-and-logging.md; scripts/check_docs.py checks both ways.
Modules import the constant instead of retyping the string, so a typo fails at import time, not in a log.
"""
from __future__ import annotations

# The Hub published notifications/tools/list_changed after the tool set or a tool definition changed (debounced).
TOOLS_LIST_CHANGED_PUBLISHED = "tools.list_changed.published"
# A child's tool definition differs from the pinned one (warn mode only; the tool keeps running).
TOOL_DEFINITION_CHANGED = "tool.definition.changed"
# A tool description has hidden characters or is longer than security.maxDescriptionChars.
TOOL_DESCRIPTION_SUSPICIOUS = "tool.description.suspicious"
# A call's arguments do not match the child's input schema (protocol.validateArguments warn/enforce).
TOOL_ARGUMENTS_INVALID = "tool.arguments.invalid"
# An operator explicitly accepted updated tool definitions for a child server.
TOOL_PINS_ACCEPTED = "tool.pins.accepted"
# An agent of a run opened or closed its in-process session on the hub; both carry `run_id` and `agent`.
INTERNAL_SESSION_OPENED = "internal.session.opened"
INTERNAL_SESSION_CLOSED = "internal.session.closed"
# A chat in batonworks Status asked for a write, and the user approved or rejected it: `tool`, `server`, never arguments.
WRITE_APPROVAL_REQUESTED = "write.approval.requested"
WRITE_APPROVAL_DECIDED = "write.approval.decided"
# A pipeline run changed state (flow/engine.py): `run_id`, `from_state`, `to_state`, and `partial` or `failed` when it set them.
FLOW_RUN_STATE = "flow.run.state"
# The user decided a gate of a write run (through Status or the CLI): `run_id`, `gate` and `approved`.
FLOW_GATE_DECIDED = "flow.gate.decided"
# The branch of a write run was pushed, or the push failed (the only write to an outside system): `run_id`, `ok`, `conflict`.
FLOW_BRANCH_PUSHED = "flow.branch.pushed"
# The guard of a write run's worktree found something after a Writer round or before the push: `run_id`, `round`
# (0 before the push), `reverted` (a count), `escaped` and `main_changed` (booleans). Never a path or a file name.
FLOW_WORKTREE_GUARD = "flow.worktree.guard"
