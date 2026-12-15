"""Checks the rule files (spec 015): every rule has one ID and one home, and nothing copies it.

- `rules/common.md` and `contracts/<server-id>/rules.md` hold the rules, one line each: `- **LOGS-R01** MUST ...`;
- IDs are well formed, unique and carry the prefix of their folder;
- a rule ID named in a playbook, a skill or a report standard exists;
- no rule sentence of eight words or more is copied into a playbook, a skill or a report standard;
- playbook and skill prose does not state a number that a child or a setting owns;
- the common block of `docs/client-rules.md` equals `rules/common.md` (`--write` refreshes it);
- every default child's legacy `contracts/<server-id>/manifest.json` validates and describes exactly its allowlisted tools (spec 016).

Exit code 1 and one line per problem; the last line is `rules_check=PASS` or `rules_check=FAIL`. `scripts/package_qc.py` runs it.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from batonworks.core.child_protocol import validate_payload

ROOT = Path(__file__).resolve().parents[1]
# The ID prefix of each child's rules; a new child adds its own here (rules/README.md).
PREFIXES = {
    "mcp-server-logs": "LOGS", "mcp-jira-sync": "JIRA", "mcp-pr-companion": "PR", "mcp-read-source": "SRC",
    "mcp-sqlserver": "SQL",
}
RULE_LINE = re.compile(r"^- \*\*([^*]+)\*\*(.*)$")
ID_FORMAT = re.compile(r"^([A-Z]+)-R\d{2}$")
MIN_WORDS = 8
READERS = ("ticket", "source", "data", "runtime", "pr")
CHILD_FILES = ("rules.md", "skills.md", "setup.md")
OWNED_NUMBER = re.compile(r"\b(?:up to|at most|max(?:imum)?|limit(?: of)?|normally)\s+\d+\b", re.IGNORECASE)
BLOCK = re.compile(r"<!-- common:start -->\n(.*?)<!-- common:end -->", re.DOTALL)


def rule_files(root: Path) -> list[tuple[Path, str]]:
    """(file, expected prefix) for every file that holds rules."""
    found = [(root / "rules" / "common.md", "COMMON")]
    for folder in sorted((root / "contracts").glob("*/")):
        if folder.is_dir():
            found.append((folder / "rules.md", PREFIXES.get(folder.name, "")))
    return [(path, prefix) for path, prefix in found if path.is_file()]


def load_rules(root: Path) -> tuple[dict[str, str], list[str]]:
    """The rules by ID (their text), and the problems found in the rule lines."""
    rules: dict[str, str] = {}
    problems: list[str] = []
    for path, prefix in rule_files(root):
        where = path.relative_to(root).as_posix()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            match = RULE_LINE.match(line)
            if match is None:
                continue
            rule_id, text = match.group(1), match.group(2)
            problems += _line_problems(f"{where}:{number}", rule_id, text, prefix)
            if rule_id in rules:
                problems.append(f"{where}:{number}: duplicate rule ID {rule_id}")
            rules[rule_id] = text
    return rules, problems


def _line_problems(where: str, rule_id: str, text: str, prefix: str) -> list[str]:
    parsed = ID_FORMAT.match(rule_id)
    if parsed is None:
        return [f"{where}: {rule_id} is not an ID like LOGS-R01"]
    problems = []
    if parsed.group(1) != prefix:
        problems.append(f"{where}: {rule_id} must start with {prefix or 'a prefix set in PREFIXES'}-R")
    if not re.search(r"\b(MUST|NEVER)\b", text):
        problems.append(f"{where}: {rule_id} must say MUST or NEVER")
    return problems


def agent_files(root: Path) -> list[Path]:
    """The files that may point to a rule but must not copy one."""
    patterns = ("playbooks/*.md", "playbooks/shared/*.md", "skills/*.md", "kb/standards/*.md", "src/batonworks/flow/defaults/*.md")
    skipped = {"README.md"}
    return sorted(path for pattern in patterns for path in root.glob(pattern) if path.name not in skipped)


def check_references(root: Path, rules: dict[str, str]) -> list[str]:
    """Every rule ID that a playbook, a skill or a report standard names must exist."""
    problems = []
    for path in agent_files(root):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            problems += [f"{path.relative_to(root).as_posix()}:{number}: unknown rule {rule_id}"
                         for rule_id in re.findall(r"\b[A-Z]+-R\d{2}\b", line) if rule_id not in rules]
    return problems


def normalize(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def sentences(text: str) -> list[str]:
    """The sentences of a rule (normalized) that are long enough to count as a copy."""
    parts = (normalize(part) for part in re.split(r"[.;:!?]\s|\n", text))
    return [part for part in parts if len(part.split()) >= MIN_WORDS]


def check_copies(root: Path, rules: dict[str, str]) -> list[str]:
    problems = []
    for path in agent_files(root):
        text = normalize(path.read_text(encoding="utf-8"))
        for rule_id, rule in rules.items():
            if any(sentence in text for sentence in sentences(rule)):
                problems.append(f"{path.relative_to(root).as_posix()} copies {rule_id}: cite it by its ID, {rule_id}")
    return problems


def prose(text: str) -> list[tuple[int, str]]:
    """(line number, line) of the text outside the front matter and the fenced blocks."""
    lines = text.splitlines()
    start = lines.index("---", 1) + 1 if lines[:1] == ["---"] and "---" in lines[1:] else 0
    kept, fenced = [], False
    for number, line in enumerate(lines[start:], start + 1):
        if line.strip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            kept.append((number, line.replace("`", "")))
    return kept


def number_files(root: Path) -> list[Path]:
    """The playbooks and the skills of the readers, which use a child's tools; other agents own their own output limits."""
    return sorted([*root.glob("playbooks/*.md"), *(root / "skills" / f"{name}.md" for name in READERS)])


def check_numbers(root: Path) -> list[str]:
    problems = []
    for path in number_files(root):
        if not path.is_file() or path.name == "README.md":
            continue
        for number, line in prose(path.read_text(encoding="utf-8")):
            if OWNED_NUMBER.search(line):
                problems.append(f"{path.relative_to(root).as_posix()}:{number}: a number a child or a setting owns: say 'the limit of the tool'")
    return problems


def common_text(root: Path) -> str:
    """The rule lines of rules/common.md, as the client rules carry them."""
    lines = (root / "rules" / "common.md").read_text(encoding="utf-8").splitlines()
    return "".join(f"{line}\n" for line in lines if RULE_LINE.match(line))


def check_common_block(root: Path) -> list[str]:
    path = root / "docs" / "client-rules.md"
    if not path.is_file() or not (root / "rules" / "common.md").is_file():
        return []
    match = BLOCK.search(path.read_text(encoding="utf-8"))
    if match is None:
        return ["docs/client-rules.md has no common block (<!-- common:start --> ... <!-- common:end -->)"]
    if match.group(1) != common_text(root):
        return ["docs/client-rules.md: the common block differs from rules/common.md; run scripts/check_rules.py --write"]
    return []


def write_common_block(root: Path) -> None:
    path = root / "docs" / "client-rules.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(BLOCK.sub(lambda _m: f"<!-- common:start -->\n{common_text(root)}<!-- common:end -->", text), encoding="utf-8")


def check_layout(root: Path) -> list[str]:
    """Every default child has its three files and an ID prefix."""
    config = root / "config" / "hub.example.json"
    servers = json.loads(config.read_text(encoding="utf-8")).get("servers", {}) if config.is_file() else {}
    problems = [f"{server_id} has no ID prefix: add it to PREFIXES in scripts/check_rules.py" for server_id in servers if server_id not in PREFIXES]
    for server_id in servers:
        problems += [f"contracts/{server_id}/{name} is missing" for name in CHILD_FILES if not (root / "contracts" / server_id / name).is_file()]
    return problems


def _manifest_problems(where: str, payload: object, allowed: set[str]) -> list[str]:
    if validate_payload("describe", payload):
        return [f"{where} is invalid: run it through docs/child-protocol.md"]
    tools = payload["tools"]
    problems = [f"{where} does not describe {name}" for name in sorted(allowed - set(tools))]
    problems += [f"{where} describes {name}, which is not allowlisted" for name in sorted(set(tools) - allowed)]
    return problems + [f"{where}: {name} syncs with {meaning['cache']['sync_tool']}, which it does not describe"
                       for name, meaning in tools.items() if meaning.get("cache", {}).get("sync_tool", name) not in tools]


def check_manifests(root: Path) -> list[str]:
    """Every default child's legacy manifest is valid and matches its allowlist in `config/hub.example.json`."""
    config = root / "config" / "hub.example.json"
    data = json.loads(config.read_text(encoding="utf-8")) if config.is_file() else {}
    tools = [tool for feature in data.get("features", {}).values() for tool in feature.get("tools", [])]
    problems: list[str] = []
    for server_id in data.get("servers", {}):
        where, path = f"contracts/{server_id}/manifest.json", root / "contracts" / server_id / "manifest.json"
        if not path.is_file():
            problems.append(f"{where} is missing")
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            payload = None
        problems += _manifest_problems(where, payload, {tool["name"] for tool in tools if tool.get("server") == server_id})
    return problems


def all_problems(root: Path = ROOT) -> list[str]:
    rules, problems = load_rules(root)
    return [*problems, *check_layout(root), *check_manifests(root), *check_references(root, rules), *check_copies(root, rules), *check_numbers(root),
            *check_common_block(root)]


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    if "--write" in (sys.argv[1:] if argv is None else argv):
        write_common_block(root)
    problems = all_problems(root)
    for problem in problems:
        print(problem)
    print("rules_check=" + ("FAIL" if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
