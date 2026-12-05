"""The signature extractor: public names and parameters from Source evidence pages, never bodies or comments (spec 011 T093)."""
from __future__ import annotations

import json
import unittest

from batonworks.flow.signatures import extract_signatures

PYTHON = '''
import os

class OrderService(Base):
    """Handles orders. def fake_in_docstring(x): BODY_DOC"""

    def __init__(self, repo: Repo) -> None:
        self._repo = repo

    async def place(self, order: Order, *, dry_run: bool = False) -> Receipt:
        """Place an order.

        def example_in_docstring(x):
            return BODY_DOC
        """
        # def commented_out(x): BODY_COMMENT
        value = compute(order)  # BODY_COMMENT
        return Receipt(value)

    def _helper(self, x): return BODY_PRIVATE

    def __str__(self) -> str:
        return "BODY_DUNDER"

def public_fn(a, b=2): return BODY_ONE_LINER

def long_one(
    first: int,  # BODY_COMMENT the first
    second: str,
) -> dict[str, int]:
    return {}

class _Hidden:
    pass

class Plain:
    pass
'''
PYTHON_EXPECTED = [
    "class OrderService(Base)",
    "def __init__(self, repo: Repo) -> None",
    "async def place(self, order: Order, *, dry_run: bool = False) -> Receipt",
    "def public_fn(a, b=2)",
    "def long_one(first: int, second: str) -> dict[str, int]",
    "class Plain",
]
JAVASCRIPT = """
export function add(a: number, b: number): number {
  return a + b; // BODY_JS
}
function _private(x) { return BODY_PRIVATE; }
export async function fetchUser(id) { return BODY_JS; }
export default function* gen<T>(items: T[]): Iterable<T> {
  yield BODY_JS;
}
export class UserService extends Base {
  constructor(private repo: Repo) {
    super();
  }
  async find(id: string): Promise<User> {
    if (id) {
      return this.repo.get(id);
    }
    for (const item of BODY_JS) {
    }
  }
  static create(): UserService {
    return new UserService(BODY_JS);
  }
  _hidden() { return BODY_PRIVATE; }
}
class Local {
}
export const double = (x: number): number => x * BODY_JS;
export const triple = x => x * 3;
export const handler = async (req, res) => {
  respond(res, () => {
    BODY_JS;
  });
};
export const label = "text";
export const sum = (a + b) * 2;
describe('suite', () => {
  it('works', () => {
    expect(BODY_JS).toBe(1);
  });
});
"""
JAVASCRIPT_EXPECTED = [
    "export function add(a: number, b: number): number",
    "export async function fetchUser(id)",
    "export default function* gen<T>(items: T[]): Iterable<T>",
    "export class UserService extends Base",
    "constructor(private repo: Repo)",
    "async find(id: string): Promise<User>",
    "static create(): UserService",
    "class Local",
    "export const double = (x: number): number =>",
    "export const triple = x =>",
    "export const handler = async (req, res) =>",
]
CSHARP = """
namespace Shop;

public class OrderService : IOrderService
{
    private readonly IRepo _repo;

    public OrderService(IRepo repo) { _repo = repo; }

    public async Task<Receipt> PlaceAsync(Order order, bool dryRun = false)
    {
        var BODY_CS = Compute(order);
        return new Receipt(BODY_CS);
    }

    public int Count { get; set; }
    private void Hidden(int x) { BODY_PRIVATE(); }
    internal void Internal() { }
    public static void Main(string[] args) => Run(BODY_CS);
    /// <summary>public void InComment(int x)</summary>
    // public void AlsoComment(int x)
    public Dictionary<string, List<int>> Group<T>(IEnumerable<T> items) where T : class
    {
    }
}
public record Point(int X, int Y);
public sealed class Box<T> where T : class
{
}
"""
CSHARP_EXPECTED = [
    "public class OrderService : IOrderService",
    "public OrderService(IRepo repo)",
    "public async Task<Receipt> PlaceAsync(Order order, bool dryRun = false)",
    "public static void Main(string[] args)",
    "public Dictionary<string, List<int>> Group<T>(IEnumerable<T> items)",
    "public record Point(int X, int Y)",
    "public sealed class Box<T>",
]
JAVA = """
package shop;

public class Greeter implements Named {
    private final String name;

    public Greeter(String name) { this.name = name; }

    public String greet(String who) throws IOException {
        return BODY_JAVA + who;
    }

    static void hidden() { BODY_PRIVATE(); }

    public static void main(String[] args) {
        System.out.println(BODY_JAVA);
    }
}
public interface Named {
    String name();
}
"""
JAVA_EXPECTED = [
    "public class Greeter implements Named",
    "public Greeter(String name)",
    "public String greet(String who) throws IOException",
    "public static void main(String[] args)",
    "public interface Named",
]
GO = """
package shop

func Add(a, b int) int {
    return a + b + BODY_GO
}

func (r *Repo) Get(id string) (*Order, error) {
    return BODY_GO, nil
}

func helper(x int) { BODY_PRIVATE() }

func Run() {
    go func() {
        BODY_GO()
    }()
}

func Many(
    a int,
    b string,
) error {
    return nil
}
"""
GO_EXPECTED = [
    "func Add(a, b int) int",
    "func (r *Repo) Get(id string) (*Order, error)",
    "func Run()",
    "func Many(a int, b string) error",
]


class LanguageTest(unittest.TestCase):
    def assertSignatures(self, source: str, expected: list[str]) -> None:
        found = extract_signatures([source])
        self.assertEqual(found, expected)
        joined = "\n".join(found)
        self.assertNotIn("BODY_", joined)

    def test_python_functions_methods_and_classes(self) -> None:
        self.assertSignatures(PYTHON, PYTHON_EXPECTED)

    def test_javascript_and_typescript_functions_classes_methods_and_exported_arrows(self) -> None:
        self.assertSignatures(JAVASCRIPT, JAVASCRIPT_EXPECTED)

    def test_csharp_public_methods_classes_and_records(self) -> None:
        self.assertSignatures(CSHARP, CSHARP_EXPECTED)

    def test_java_public_methods_classes_and_interfaces(self) -> None:
        self.assertSignatures(JAVA, JAVA_EXPECTED)

    def test_go_exported_functions_and_methods(self) -> None:
        self.assertSignatures(GO, GO_EXPECTED)

    def test_windows_line_endings_read_the_same_as_unix_ones(self) -> None:
        self.assertEqual(extract_signatures([PYTHON.replace("\n", "\r\n")]), PYTHON_EXPECTED)


class PrivateNamesTest(unittest.TestCase):
    def test_a_name_that_starts_with_an_underscore_is_skipped_except_init(self) -> None:
        source = "def _a(x): pass\nclass _B :\n    def __init__(self, v): pass\n    def __call__(self): pass\n    def _c(self): pass\n"
        self.assertEqual(extract_signatures([source]), ["def __init__(self, v)"])

    def test_non_exported_go_and_non_public_csharp_and_java_are_skipped(self) -> None:
        source = "func helper() {}\nfunc (r *R) get() {}\nprivate void A() {}\nprotected int B(int x) { }\ninternal void C() {}\n"
        self.assertEqual(extract_signatures([source]), [])

    def test_an_underscore_name_in_javascript_is_skipped(self) -> None:
        source = "export const _x = (a) => a;\nfunction _y(b) {}\nclass _Z {\n}\nclass K {\n  _m() {\n  }\n}\n"
        self.assertEqual(extract_signatures([source]), ["class K"])


class NeverBodiesTest(unittest.TestCase):
    def test_a_one_line_body_is_cut_off_in_every_language(self) -> None:
        source = (
            "def f(x): return BODY_1\n"
            "function g(x) { return BODY_2; }\n"
            "public int H(int x) => BODY_3;\n"
            "public int I(int x) { return BODY_4; }\n"
            "func J(x int) int { return BODY_5 }\n"
        )
        found = extract_signatures([source])
        self.assertEqual(found, ["def f(x)", "function g(x)", "public int H(int x)", "public int I(int x)", "func J(x int) int"])

    def test_comments_and_docstrings_hold_no_signature(self) -> None:
        source = (
            "# def a(x): pass\n// function b(x) {}\n/* public void c(int x) */\n/**\n * public void d(int x)\n */\n"
            '"""\ndef e(x):\n    pass\n"""\n\'\'\'\nclass F :\n\'\'\'\n'
            "/// public void G(int x)\n"
        )
        self.assertEqual(extract_signatures([source]), [])

    def test_a_trailing_comment_between_parameters_is_not_part_of_the_signature(self) -> None:
        source = "def f(\n    a,  # BODY_A\n    b,  // BODY_B\n):\n    pass\n"
        self.assertEqual(extract_signatures([source]), ["def f(a, b)"])

    def test_a_hash_inside_a_docstring_does_not_swallow_the_code_after_it(self) -> None:
        source = '"""Heading # one"""\ndef after(x):\n    pass\n'
        self.assertEqual(extract_signatures([source]), ["def after(x)"])

    def test_code_in_a_statement_is_not_a_declaration(self) -> None:
        source = (
            "x = foo(bar) {\nresult = def_value(1)\nprint('def f(x)')\nif (ready) {\n  go(x);\n}\n"
            "    while (more) {\n    }\n    callback(function() {\n      BODY_X;\n    });\n    this.run(a) {\n"
        )
        self.assertEqual(extract_signatures([source]), [])

    def test_text_with_no_code_gives_nothing(self) -> None:
        self.assertEqual(extract_signatures(["The retry is capped at three. See the ticket for details (and the owner)."]), [])

    def test_a_parameter_list_that_never_closes_is_ignored(self) -> None:
        self.assertEqual(extract_signatures(["def broken(a,\n    b,\n"]), [])


class PagesTest(unittest.TestCase):
    def test_a_json_tool_result_is_read_through_its_strings(self) -> None:
        page = json.dumps({"project": "shop", "path": "a.py", "start_line": 1, "content": "class Foo:\n    def run(self, job):\n        return BODY_J\n"})
        self.assertEqual(extract_signatures([page]), ["class Foo", "def run(self, job)"])

    def test_a_json_page_that_was_cut_still_gives_what_came_before_the_cut(self) -> None:
        page = '{"path":"a.py","content":"def f(x):\\n    return 1\\nclass Foo:\\n    def g(self, y):\\n        pass\\n    de'
        self.assertEqual(extract_signatures([page]), ["def f(x)", "class Foo", "def g(self, y)"])

    def test_search_hits_are_read_one_by_one(self) -> None:
        page = json.dumps({"source": "text", "matches": [
            {"path": "a.py", "line": 3, "text": "    def run(self, job):"},
            {"path": "b.ts", "line": 9, "text": "export function load(id: string): Promise<Item> {"},
            {"path": "c.py", "line": 4, "text": "    value = run(job)"},
        ], "total": 3})
        self.assertEqual(extract_signatures([page]), ["def run(self, job)", "export function load(id: string): Promise<Item>"])

    def test_a_page_that_starts_with_an_attribute_is_code_not_json(self) -> None:
        self.assertEqual(extract_signatures(['[Route("api/x")]\npublic class XController']), ["public class XController"])

    def test_first_seen_order_across_pages_and_no_duplicates(self) -> None:
        pages = ["def b(x): pass\ndef a(y): pass", "def a(y): pass\ndef c(z): pass\ndef b(x): pass"]
        self.assertEqual(extract_signatures(pages), ["def b(x)", "def a(y)", "def c(z)"])

    def test_empty_input(self) -> None:
        for pages in ([], [""], ["", "   \n"]):
            with self.subTest(pages=pages):
                self.assertEqual(extract_signatures(pages), [])


class LimitsTest(unittest.TestCase):
    PAGE = "\n".join(f"def function_{number}(argument_{number}): pass" for number in range(10))

    def test_the_limit_stops_the_list_in_first_seen_order(self) -> None:
        found = extract_signatures([self.PAGE], limit=3)
        self.assertEqual(found, [f"def function_{n}(argument_{n})" for n in range(3)])

    def test_a_zero_limit_gives_nothing(self) -> None:
        self.assertEqual(extract_signatures([self.PAGE], limit=0), [])

    def test_a_long_signature_is_cut_to_max_chars(self) -> None:
        found = extract_signatures(["def f(" + ", ".join(f"a{n}: int" for n in range(30)) + "): pass"], max_chars=40)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0], ("def f(" + ", ".join(f"a{n}: int" for n in range(30)))[:40])

    def test_two_signatures_that_are_equal_after_the_cut_count_once(self) -> None:
        found = extract_signatures(["def shared_prefix(a, b1)\ndef shared_prefix(a, b2)"], max_chars=17)
        self.assertEqual(found, ["def shared_prefix"])

    def test_a_line_longer_than_the_line_limit_is_data_and_is_ignored(self) -> None:
        self.assertEqual(extract_signatures(["def f(" + "a, " * 400 + "z): pass"]), [])


if __name__ == "__main__":
    unittest.main()
