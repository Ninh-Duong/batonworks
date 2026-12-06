"""The Analyst agent: compares the evidence and writes the report in the user's standard (spec 011, US1 and US2).

The standard is a file of `kb/standards/` (`ticket-analysis.md` unless the pipeline names another), read through the
hub: every `##` heading, in order, is a required section, and its first line may set the language. When the file is missing the built-in default is used and the report
says so. The model writes the text; `finalize_report` then makes the report keep the standard whatever the model did:
the sections come in order, a missing one says "No finding.", and a claim that cites no known evidence is labeled a
hypothesis, whether it is a bullet, a paragraph, a table row or text before the first section (SC-002). This part never
reads a file itself: the caller gives the built-in default.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from ..core.hub_client import HubClient
from ..core.settings import FlowSettings, JobSettings
from ..core.textnorm import fold
from ..core.tool_meta import is_read_only_tool
from ..llm.harness import Exchange
from ..llm.loop import LoopError, minimize_model_content, run_model_loop, validate_tool_call
from ..llm.providers import ModelProvider, ModelToolCall
from .roster import AgentSpec

KB_PREFIX = "kb__"
LANGUAGES = {"en": "Write the report in English.", "vi": "Write the report in Vietnamese.",
             "request": "Write the report in the language of the question."}
NO_FINDING = "No finding."
_FENCES = ("```", "~~~")
_HEADING = re.compile(r"^##\s+(.+?)\s*$")
_BULLET = re.compile(r"^(\s*(?:[-*+]|\d+[.)])\s+)(.*\S.*)$")
_CITATION = re.compile(r"\[([A-Za-z0-9_-]+)\]")
_ANY_HEADING = re.compile(r"^\s{0,3}#{1,6}\s")
_THEMATIC_BREAK = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_LEAD = re.compile(r"^(\s*\|?\s*)(.*)$")  # the indent, and the pipe of a table row, before the text of a block's first line
_SENTENCE_END = re.compile(r"[.!](?:\s|$)")
# Questions and suggestions are not findings, so they need no evidence.
_NOT_FINDINGS = ("question", "next step", "open item", "recommend")
_DEFAULT_NOTE = "Report format: the built-in default was used, because kb/standards/{name}.md was not found."


@dataclass(frozen=True)
class ReportStandard:
    language: str  # "request", "en" or "vi"
    sections: tuple[str, ...]
    text: str


@dataclass(frozen=True)
class AnalystInput:
    question: str
    findings: list[dict[str, Any]]  # per reader: agent, summary, limitation, evidence [{source_id, tool}]
    default_standard: str  # the built-in standard, used when the kb has none
    standard: str = "ticket-analysis"  # the file of kb/standards/ that the report follows


@dataclass(frozen=True)
class AnalystReport:
    text: str
    standard: str  # "kb" or "default"
    sections: tuple[str, ...]


def parse_standard(text: str) -> ReportStandard:
    lines = text.splitlines()
    first = next((line.strip() for line in lines if line.strip()), "")
    language = first.partition(":")[2].strip() if first.lower().startswith("language:") else "request"
    sections: list[str] = []
    fenced = False
    for line in lines:
        if line.lstrip().startswith(_FENCES):
            fenced = not fenced
        elif not fenced and (heading := _HEADING.match(line)):
            sections.append(heading.group(1))
    return ReportStandard(language if language in LANGUAGES else "request", tuple(sections), text)


async def run_analyst(
    spec: AgentSpec, provider: ModelProvider, hub: HubClient, analysis: AnalystInput, *,
    max_rounds: int = FlowSettings().max_rounds_per_agent, output_tokens: int = JobSettings().coordinator_output_tokens,
    result_chars: int = JobSettings().tool_result_chars, input_chars: int = JobSettings().coordinator_input_chars,
    redactor: Callable[[str], str] | None = None,
) -> AnalystReport:
    await hub.plan("Write the report", families=[], steps=["read the report standard from the knowledge base"])
    tools = [tool for tool in await hub.list_tools() if tool.name.startswith(KB_PREFIX) and is_read_only_tool(tool)]
    standard, source = await _standard(hub, analysis.default_standard, analysis.standard)
    known = [item["source_id"] for finding in analysis.findings for item in finding["evidence"]]
    payload = {"question": analysis.question, "language": LANGUAGES[standard.language], "sections": list(standard.sections),
               "standard": standard.text, "findings": analysis.findings, "known_source_ids": known}
    base = [{"role": "system", "content": spec.prompt},
            {"role": "user", "content": minimize_model_content(json.dumps(payload, ensure_ascii=False), limit=input_chars, redactor=redactor)}]

    async def handle(call: ModelToolCall) -> tuple[Exchange, None]:
        try:
            validate_tool_call(call, tools)
        except LoopError as error:
            return Exchange(call.call_id, "", f"Error: {error}."), None
        return Exchange(call.call_id, "", minimize_model_content(await hub.call(call.name, call.arguments), limit=result_chars, redactor=redactor)), None

    outcome = await run_model_loop(provider, base, tools, handle, max_rounds=max_rounds, output_tokens=output_tokens)
    text = finalize_report(outcome.text, standard.sections, known, default_used=source == "default", standard=analysis.standard)
    return AnalystReport(text, source, standard.sections)


async def _standard(hub: HubClient, default: str, name: str) -> tuple[ReportStandard, str]:
    """The kb standard (all of its pages), or the built-in default when the file is missing or has no section."""
    lines: list[str] = []
    offset: int | None = 1
    while offset is not None:
        result = await hub.call("kb__read", {"path": f"standards/{name}.md", "offset": offset, "limit": 400})
        page = _json(result)
        if result.is_error or page is None:
            return parse_standard(default), "default"
        lines.extend(page["lines"])
        offset = page["next_offset"]
    standard = parse_standard("\n".join(lines))
    return (standard, "kb") if standard.sections else (parse_standard(default), "default")


def _json(result: Any) -> dict[str, Any] | None:
    text = "".join(block.text for block in result.content or [] if getattr(block, "type", "") == "text")
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) and "lines" in data else None


def finalize_report(
    text: str, sections: tuple[str, ...], known_ids: list[str] | tuple[str, ...], *, default_used: bool = False,
    standard: str = "ticket-analysis",
) -> str:
    """The model's text as a report that keeps the standard: its sections in order, no unlabeled claim.

    The text before the first section, and every section that holds findings, is checked line by line (SC-002).
    """
    preamble, bodies, titles = _split(text, sections)
    known = set(known_ids)
    parts = [_label_findings(preamble.strip(), known, titles)] if preamble.strip() else []
    for section in sections:
        body = bodies.get(section, "").strip() or NO_FINDING
        parts.append(f"## {section}\n\n{_label_findings(body, known, titles) if _needs_evidence(section) else body}")
    if default_used:
        parts.append(_DEFAULT_NOTE.format(name=standard))
    return "\n\n".join(parts) + "\n"


def _split(text: str, sections: tuple[str, ...]) -> tuple[str, dict[str, str], frozenset[str]]:
    """The text before the first required heading, the text of each required section, and the bold lines that stand for
    headings. A heading that is not in the standard becomes bold text inside the section before it."""
    by_name = {fold(section): section for section in sections}
    preamble: list[str] = []
    bodies: dict[str, list[str]] = {}
    titles: set[str] = set()
    current: list[str] = preamble
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith(_FENCES):
            fenced = not fenced
        heading = None if fenced else _HEADING.match(line)
        if heading and fold(heading.group(1)) in by_name:
            current = bodies.setdefault(by_name[fold(heading.group(1))], [])
        elif heading:
            titles.add(f"**{heading.group(1)}**")
            current.append(f"**{heading.group(1)}**")
        else:
            current.append(line)
    return "\n".join(preamble), {name: "\n".join(lines) for name, lines in bodies.items()}, frozenset(titles)


def _needs_evidence(section: str) -> bool:
    return not any(word in fold(section) for word in _NOT_FINDINGS)


def _label_findings(body: str, known: set[str], titles: frozenset[str]) -> str:
    """Every claim that cites no known evidence gets the hypothesis label: a bullet, a paragraph or a table row.

    Not claims: headings, blank lines, code fences, a table's header and rule rows, a question, and "No finding.".
    """
    out: list[str] = []
    for is_claim, lines in _blocks(body.splitlines(), titles):
        out.extend(_label_block(lines, known) if is_claim else lines)
    return "\n".join(out)


def _blocks(lines: list[str], titles: frozenset[str]) -> Iterator[tuple[bool, list[str]]]:
    """`(is_claim, lines)`: a bullet or a paragraph with its continuation lines is one claim, so is each table row."""
    fenced, text = False, []
    for index, line in enumerate(lines):
        marker = line.lstrip().startswith(_FENCES)
        kind = "keep" if fenced or marker else _kind(line, lines[index + 1] if index + 1 < len(lines) else "", titles)
        fenced = fenced != marker
        if text and kind != "text":  # a blank line, a heading, a table row or a new bullet ends the claim being read
            yield True, text
            text = []
        if kind in ("bullet", "text"):
            text.append(line)
        else:
            yield kind == "row", [line]
    if text:
        yield True, text


def _kind(line: str, following: str, titles: frozenset[str]) -> str:
    """"keep" (not a claim), "row" (a table row with data), "bullet" (starts a claim) or "text" (a paragraph line)."""
    if not line.strip() or _ANY_HEADING.match(line) or _THEMATIC_BREAK.match(line) or line.strip() in titles:
        return "keep"
    if line.lstrip().startswith("|"):
        return "keep" if _TABLE_RULE.match(line) or _TABLE_RULE.match(following) else "row"  # a header row is followed by the rule
    return "bullet" if _BULLET.match(line) else "text"


def _label_block(lines: list[str], known: set[str]) -> list[str]:
    """The claim as it is when it is supported; else with the label after its marker (indent, list marker or table pipe)."""
    match = _BULLET.match(lines[0]) or _LEAD.match(lines[0])
    prefix, content = match.group(1), match.group(2)
    if _supported("\n".join([content, *lines[1:]]), known):
        return lines
    return [f"{prefix}**Hypothesis:** {content}", *lines[1:]]


def _supported(content: str, known: set[str]) -> bool:
    """True for a claim that cites known evidence, and for one that already says it is a hypothesis, has no finding or asks."""
    plain = fold(content.replace("*", "").strip())
    if plain.startswith("hypothesis") or plain.rstrip(".") == "no finding" or _is_question(plain):
        return True
    return any(citation in known for citation in _CITATION.findall(content))


def _is_question(plain: str) -> bool:
    """One sentence that ends with a question mark. A question is not a finding, so it needs no evidence."""
    text = plain.rstrip("_`\"')")
    return text.endswith("?") and not _SENTENCE_END.search(text[:-1])
