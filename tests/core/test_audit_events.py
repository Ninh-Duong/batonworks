from __future__ import annotations

import re
import unittest
from pathlib import Path

from batonworks.core import audit_events

EVENTS_DOC = Path(__file__).resolve().parents[2] / "docs" / "security-and-logging.md"
NAME = re.compile(r"^[a-z_]+(?:\.[a-z_]+)+$")
EVENT_NAMES = tuple(value for key, value in vars(audit_events).items() if key.isupper() and isinstance(value, str))


class AuditEventNamesTest(unittest.TestCase):
    def test_every_new_event_name_is_a_dotted_lowercase_name(self) -> None:
        self.assertEqual(
            set(EVENT_NAMES),
            {
                "tools.list_changed.published",
                "tool.definition.changed",
                "tool.description.suspicious",
                "tool.arguments.invalid",
                "tool.pins.accepted",
                "internal.session.opened",
                "internal.session.closed",
                "flow.run.state",
                "flow.gate.decided",
                "flow.branch.pushed",
                "flow.worktree.guard",
                "write.approval.requested",
                "write.approval.decided",
            },
        )
        for name in EVENT_NAMES:
            with self.subTest(name=name):
                self.assertRegex(name, NAME)

    def test_every_new_event_name_is_documented_in_the_event_table(self) -> None:
        text = EVENTS_DOC.read_text(encoding="utf-8")
        for name in EVENT_NAMES:
            with self.subTest(name=name):
                self.assertIn(f"| `{name}` |", text)


if __name__ == "__main__":
    unittest.main()
