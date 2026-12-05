"""Public signatures from Source evidence pages: names and parameters, never bodies, comments or docstrings (spec 011 FR-013).

Pure text work. A line counts only when it looks like the declaration of a public function, method or class in Python,
JavaScript/TypeScript, C#, Java or Go; every other line is ignored. A miss is therefore possible and an invented signature
is not. The Test agent is given this list and nothing else about the code.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator, Sequence

_MAX_JOIN = 8  # lines a parameter list may span
_MAX_LINE = 500  # a longer line is data or minified code, not a declaration
_JSON_PAGE = re.compile(r'\s*(?:\{|\[\s*[\[{"])')
_STRING = re.compile(r'"([^"\\]*(?:\\.[^"\\]*)*)(?:"|\Z)', re.S)  # an unterminated last string is a page that was cut
_COMMENT = re.compile(r"(?:^|\s)(?:#|//).*$")
_BLOCKS = (('"""', '"""'), ("'''", "'''"), ("/*", "*/"))
_NOT_A_NAME = frozenset({
    "if", "for", "while", "switch", "catch", "with", "return", "else", "do", "try", "finally", "foreach", "using", "lock",
    "fixed", "synchronized", "function", "func", "new", "await", "typeof", "delete", "throw", "yield", "super", "this",
    "case", "default", "when", "assert", "sizeof", "nameof",
})
_MODIFIERS = r"(?:(?:static|abstract|virtual|override|sealed|async|final|synchronized|extern|unsafe|new|partial|default|native|readonly)\s+)*"

_PY_DEF = re.compile(r"(?:async\s+)?def\s+(?P<name>\w+)\s*(?:\[[^\]]*\])?\s*\(")
_PY_CLASS = re.compile(r"class\s+(?P<name>\w+)\s*(?:\[[^\]]*\])?\s*(?P<open>[(:])")
_PY_RETURN = re.compile(r"\s*->\s*(?P<type>.+?)\s*:")
_JS_FUNCTION = re.compile(r"(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*(?P<name>\w+)\s*(?:<[^()]*>)?\s*\(")
_JS_CLASS = re.compile(
    r"(?P<head>(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+(?P<name>\w+)(?:\s*<[^{;()]*>)?"
    r"(?:\s+(?:extends|implements)\s+[\w.<>,\[\] ]+?)?)\s*\{?\s*$"
)
_JS_ARROW = re.compile(
    r"export\s+(?:default\s+)?const\s+(?P<name>\w+)\s*(?::[^=]+)?=\s*(?:async\s+)?(?:<[^()]*>\s*)?(?:(?P<open>\()|\w+\s*=>)"
)
_ARROW = re.compile(r"\s*(?P<ret>:[^=]+?)?\s*=>")
_JS_METHOD = re.compile(r"(?:(?:static|async|get|set|abstract|override|readonly)\s+)*(?P<name>\w+)\s*(?:<[^()]*>)?\s*\(")
_RETURN_TYPE = re.compile(r"\s*:\s*(?P<type>[^{;]+?)\s*(?:[{;]|$)")
_METHOD_BODY = re.compile(r"\s*(?::\s*(?P<type>[^{;]+?)\s*)?\{")
_GO = re.compile(r"func\s+(?:\([^()]*\)\s*)?(?P<name>[A-Z]\w*)\s*(?:\[[^\]]*\]\s*)?\(")
_GO_RETURN = re.compile(r"\s*(?P<type>[^{]*?)\s*(?:\{|$)")
_PUBLIC_TYPE = re.compile(
    r"public\s+" + _MODIFIERS + r"(?P<kind>class|interface|enum|struct|record)\s+\w+"
    r"(?=\s*(?:$|[<:{(]|extends\b|implements\b|permits\b|where\b))"
)
_PUBLIC_METHOD = re.compile(r"public\s+" + _MODIFIERS + r"(?:[\w.<>\[\],?\s]+?\s+)?\w+\s*(?:<[^()]*>)?\s*\(")
_THROWS = re.compile(r"\s*(?P<clause>throws\s+[\w.,\s]+?)\s*(?:[{;]|$)")

_Reader = Callable[[str, bool, Sequence[str], int], str | None]


def extract_signatures(pages: Sequence[str], *, limit: int = 200, max_chars: int = 200) -> list[str]:
    """The public signatures the pages show, in first-seen order without duplicates: at most `limit`, each cut to `max_chars`."""
    found: dict[str, None] = {}
    for page in pages:
        for block in _blocks(page):
            for signature in _block_signatures(block):
                signature = signature[:max_chars]
                if signature and signature not in found:
                    if len(found) >= limit:
                        return list(found)
                    found[signature] = None
    return list(found)


def _blocks(page: str) -> list[str]:
    """The texts to read in a page: the string values of a JSON tool result (even one that was cut), or the page itself."""
    if not _JSON_PAGE.match(page):
        return [page]
    blocks = []
    for match in _STRING.finditer(page):
        try:
            blocks.append(json.loads(f'"{match.group(1)}"', strict=False))
        except ValueError:
            continue
    return blocks


def _block_signatures(block: str) -> Iterator[str]:
    lines = block.splitlines()
    clean = [_COMMENT.sub("", line) for line in lines]
    closer = ""  # the delimiter that ends the docstring or block comment the previous lines opened
    for index, line in enumerate(lines):
        if closer:
            closer = "" if closer in line else closer
            continue
        text = clean[index].strip()
        if text and len(text) <= _MAX_LINE:
            signature = _declaration(text, clean[index][:1] in (" ", "\t"), clean, index)
            if signature:
                yield _tidy(signature)
        closer = _open_block(line)


def _open_block(line: str) -> str:
    """The delimiter that closes the docstring or block comment `line` leaves open, or an empty string."""
    for opener, closer in _BLOCKS:
        if opener == closer:
            if line.count(opener) % 2:
                return closer
        elif line.rfind(opener) > line.rfind(closer):
            return closer
    return ""


def _declaration(text: str, indented: bool, lines: Sequence[str], index: int) -> str | None:
    for read in _READERS:
        signature = read(text, indented, lines, index)
        if signature:
            return signature
    return None


def _close(text: str, open_at: int, lines: Sequence[str], index: int) -> tuple[str, str] | None:
    """`text` joined with the lines after it until the parenthesis at `open_at` closes: (through the `)`, the rest of the line)."""
    for extra in range(_MAX_JOIN):
        depth = 0
        for position in range(open_at, len(text)):
            depth += (text[position] == "(") - (text[position] == ")")
            if depth == 0:
                return text[:position + 1], text[position + 1:]
        following = index + extra + 1
        if following >= len(lines):
            return None
        text += " " + lines[following].strip()[:_MAX_LINE]
    return None


def _tidy(signature: str) -> str:
    text = re.sub(r"\s+", " ", signature).strip()
    return re.sub(r"([(\[]) ", r"\1", re.sub(r",? ([)\]])", r"\1", text))


def _python_def(text: str, _indented: bool, lines: Sequence[str], index: int) -> str | None:
    match = _PY_DEF.match(text)
    if not match or (match["name"].startswith("_") and match["name"] != "__init__"):
        return None
    closed = _close(text, match.end() - 1, lines, index)
    if closed is None:
        return None
    ret = _PY_RETURN.match(closed[1])
    return closed[0] + (f" -> {ret['type']}" if ret else "")


def _python_class(text: str, _indented: bool, lines: Sequence[str], index: int) -> str | None:
    match = _PY_CLASS.match(text)
    if not match or match["name"].startswith("_"):
        return None
    if match["open"] == ":":
        return f"class {match['name']}"
    closed = _close(text, match.end() - 1, lines, index)
    return closed[0] if closed and closed[1].lstrip().startswith(":") else None


def _js_function(text: str, _indented: bool, lines: Sequence[str], index: int) -> str | None:
    match = _JS_FUNCTION.match(text)
    if not match or match["name"].startswith("_"):
        return None
    closed = _close(text, match.end() - 1, lines, index)
    if closed is None:
        return None
    ret = _RETURN_TYPE.match(closed[1])
    return closed[0] + (f": {ret['type']}" if ret else "")


def _js_class(text: str, *_: object) -> str | None:
    match = _JS_CLASS.match(text)
    return match["head"] if match and not match["name"].startswith("_") else None


def _js_arrow(text: str, _indented: bool, lines: Sequence[str], index: int) -> str | None:
    match = _JS_ARROW.match(text)
    if not match or match["name"].startswith("_"):
        return None
    if not match["open"]:
        return text[:match.end()]
    closed = _close(text, match.end() - 1, lines, index)
    arrow = _ARROW.match(closed[1]) if closed else None
    return closed[0] + (arrow["ret"] or "") + " =>" if closed and arrow else None


def _js_method(text: str, indented: bool, lines: Sequence[str], index: int) -> str | None:
    """A method inside a class body: only an indented line counts, so that a top-level call is never taken for one."""
    match = _JS_METHOD.match(text) if indented else None
    if not match or match["name"] in _NOT_A_NAME or match["name"].startswith("_"):
        return None
    closed = _close(text, match.end() - 1, lines, index)
    body = _METHOD_BODY.match(closed[1]) if closed else None
    if closed is None or body is None:
        return None
    return closed[0] + (f": {body['type']}" if body["type"] else "")


def _go(text: str, _indented: bool, lines: Sequence[str], index: int) -> str | None:
    match = _GO.match(text)
    closed = _close(text, match.end() - 1, lines, index) if match else None
    if closed is None:
        return None
    ret = _GO_RETURN.match(closed[1])["type"]
    return f"{closed[0]} {ret}" if ret else closed[0]


def _public(text: str, _indented: bool, lines: Sequence[str], index: int) -> str | None:
    """A `public` class, interface, enum, struct or record, or a `public` method or constructor (C# and Java)."""
    if not text.startswith("public "):
        return None
    declared = _PUBLIC_TYPE.match(text)
    if declared:
        head = re.split(r"[{;]|\swhere\s", text, maxsplit=1)[0].rstrip()
        if "(" in head and declared["kind"] != "record":
            head = head[:head.index("(")].rstrip()
        return head if head.count("(") == head.count(")") else None
    match = _PUBLIC_METHOD.match(text)
    closed = _close(text, match.end() - 1, lines, index) if match else None
    if closed is None:
        return None
    throws = _THROWS.match(closed[1])
    return closed[0] + (f" {throws['clause']}" if throws else "")


_READERS: tuple[_Reader, ...] = (
    _python_def, _python_class, _js_function, _js_class, _js_arrow, _go, _public, _js_method,
)
