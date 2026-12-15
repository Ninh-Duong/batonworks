"""What a reader agent is told before its own role (spec 015): the common rules, then the rules and skills of its child."""
from __future__ import annotations

from ..core.rule_files import child_contract, common_rules, family_servers

RUN_NOTE = (
    "You run inside a batonworks run. The Hub has made your plan and sends your calls one at a time, so COMMON-R01 and "
    "COMMON-R06 are done for you. You are offered the read-only tools of your child and its cache refreshes; a tool that the "
    "text below names but you are not offered is not available to you."
)


def reader_rules(tool_families: tuple[str, ...]) -> str:
    """The text in front of a reader's skill file. An agent that uses no child's tools (`kb` is the knowledge base) keeps its own prompt."""
    servers = family_servers()
    children = [servers[family] for family in tool_families if family in servers]
    if not children:
        return ""
    return "\n\n".join([common_rules(), RUN_NOTE, *map(child_contract, children)])
