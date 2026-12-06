"""Run the unit tests in parallel, all of them or only those that a change can affect.

    uv run python scripts/run_tests.py                       every test, in up to eight worker processes
    uv run python scripts/run_tests.py --changed             the tests the git diff affects (branch plus working tree)
    uv run python scripts/run_tests.py playbooks/ docs/      the tests a change to those files affects
    uv run python scripts/run_tests.py --changed --list      only show which tests would run, and why

Every test is a unit of work that goes to the next free worker, so a few slow tests cannot hold the rest back. A class
with its own `setUpClass` or `tearDownClass` stays in one piece. `package_qc.py` runs this under coverage; the choice of
tests is in `scripts/select_tests.py`, and a full run needs no argument.
"""
from __future__ import annotations

import argparse
import io
import logging
import multiprocessing
import os
import sys
import tempfile
import time
import unittest
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HUB_ROOT = Path(__file__).resolve().parents[1]
if str(HUB_ROOT) not in sys.path:
    sys.path.insert(0, str(HUB_ROOT))

from scripts import select_tests  # noqa: E402

PROGRESS_SECONDS = 10.0
# Starting git and PowerShell is what the slow tests do, and past about eight workers that stops getting faster.
DEFAULT_WORKERS = min(os.cpu_count() or 1, 8)
DEPTH_ENV = "BATONWORKS_TEST_RUN_DEPTH"  # how many runs of this script enclose the current process
MAX_DEPTH = 2  # one test may start a run (its own test does); a run started inside that one is a loop
OUTPUT_TAIL = 6000  # characters of a failed test's captured output that the report keeps
Unit = tuple[str, ...]  # test ids that run together in one worker


# --- one worker --------------------------------------------------------------------------------------------------------

class TimedResult(unittest.TextTestResult):
    """A text result that also remembers how long each test took."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.durations: dict[str, float] = {}
        self._started = 0.0

    def startTest(self, test: unittest.TestCase) -> None:
        self._started = time.perf_counter()
        super().startTest(test)

    def stopTest(self, test: unittest.TestCase) -> None:
        self.durations[test.id()] = time.perf_counter() - self._started
        super().stopTest(test)


@contextmanager
def captured_output() -> Iterator[list[str]]:
    """Send this process's stdout and stderr to a temporary file while the block runs; the list gets the text on exit.

    It works on file descriptors 1 and 2, so child processes are caught too, and `sys.stderr` stays a real file, which
    `subprocess` and the MCP stdio client need (`unittest`'s own `buffer=True` swaps in a `StringIO` that has none).
    """
    sys.stdout.flush()
    sys.stderr.flush()
    saved = (os.dup(1), os.dup(2))
    sink = tempfile.TemporaryFile()
    os.dup2(sink.fileno(), 1)
    os.dup2(sink.fileno(), 2)
    text: list[str] = []
    try:
        yield text
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(saved[0], 1)
        os.dup2(saved[1], 2)
        for descriptor in saved:
            os.close(descriptor)
        sink.seek(0)
        text.append(sink.read().decode("utf-8", errors="replace"))
        sink.close()


def run_suite(suite: unittest.TestSuite) -> dict[str, Any]:
    """Run a suite quietly and answer in plain data: a worker's answer must unpickle in the parent without this module."""
    runner = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0, resultclass=TimedResult)
    result = runner.run(suite)
    problems = [(test.id(), text) for test, text in (*result.failures, *result.errors)]
    problems += [(test.id(), "unexpected success") for test in result.unexpectedSuccesses]
    return {"ran": result.testsRun, "skipped": len(result.skipped), "problems": problems, "durations": result.durations}


def run_ids(ids: Unit) -> dict[str, Any]:
    """Load the tests by id (the worker imports their modules once and keeps them) and run them. What they print is
    shown only when one of them fails."""
    with captured_output() as output:
        answer = run_suite(unittest.TestLoader().loadTestsFromNames(ids))
    if answer["problems"] and output[0].strip():
        tail = output[0][-OUTPUT_TAIL:]
        answer["problems"] = [(test_id, f"{text}\n--- output while it ran ---\n{tail}") for test_id, text in answer["problems"]]
    return answer


def _init_worker() -> None:
    os.chdir(HUB_ROOT)
    logging.getLogger("asyncio").setLevel(logging.ERROR)  # debug-mode "task took 0.1 seconds" notes are not failures


# --- the units of work -------------------------------------------------------------------------------------------------

def _leaf_tests(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _leaf_tests(item)
        else:
            yield item


def _has_class_fixture(case: unittest.TestCase) -> bool:
    cls = type(case)
    return any(getattr(cls, name).__func__ is not getattr(unittest.TestCase, name).__func__
               for name in ("setUpClass", "tearDownClass"))


def make_units(suite: unittest.TestSuite) -> tuple[list[Unit], list[unittest.TestCase]]:
    """One unit per test, or per class when it has class fixtures. A module that failed to import cannot be loaded by
    name, so its failure comes back as a test to run here."""
    units: list[Unit] = []
    classes: dict[type, list[str]] = {}
    broken: list[unittest.TestCase] = []
    for case in _leaf_tests(suite):
        if type(case).__module__ == "unittest.loader":
            broken.append(case)
        elif _has_class_fixture(case):
            classes.setdefault(type(case), []).append(case.id())
        else:
            units.append((case.id(),))
    return units + [tuple(ids) for ids in classes.values()], broken


def execute(units: Sequence[Unit], workers: int) -> Iterator[dict[str, Any]]:
    """Answers in the order they finish. One worker means this process; more mean spawned processes (never forked: Qt
    and threads do not survive a fork)."""
    if workers <= 1:
        for ids in units:
            yield run_ids(ids)
        return
    pool = multiprocessing.get_context("spawn").Pool(workers, initializer=_init_worker)
    try:
        yield from pool.imap_unordered(run_ids, units, chunksize=1)
        pool.close()  # not `with Pool()`: terminate() would kill workers before coverage saves their data
    except BaseException:
        pool.terminate()
        raise
    finally:
        pool.join()


# --- the whole run -----------------------------------------------------------------------------------------------------

@dataclass
class Totals:
    ran: int = 0
    skipped: int = 0
    problems: list[tuple[str, str]] = field(default_factory=list)
    durations: dict[str, float] = field(default_factory=dict)

    def add(self, answer: dict[str, Any]) -> None:
        self.ran += answer["ran"]
        self.skipped += answer["skipped"]
        self.problems += answer["problems"]
        self.durations.update(answer["durations"])


def run_all(units: Sequence[Unit], broken: Sequence[unittest.TestCase], workers: int) -> Totals:
    totals = Totals()
    if broken:
        totals.add(run_suite(unittest.TestSuite(broken)))
    started = last = time.monotonic()
    for done, answer in enumerate(execute(units, workers), 1):
        totals.add(answer)
        now = time.monotonic()
        if now - last >= PROGRESS_SECONDS:
            last = now
            print(f"[tests] {done}/{len(units)} done, {len(totals.problems)} failed ({now - started:.0f}s)", flush=True)
    return totals


def report(totals: Totals, seconds: float, slowest: int) -> int:
    """Print the failures, the slowest tests and the totals; the exit code is 1 when anything failed."""
    for test_id, text in totals.problems:
        print(f"{'=' * 78}\nFAILED {test_id}\n{text}")
    slow = sorted(totals.durations.items(), key=lambda item: -item[1])[:slowest]
    if slow:
        print("[tests] slowest:")
        print("\n".join(f"  {taken:6.2f}s  {test_id}" for test_id, taken in slow))
    print(f"[tests] ran {totals.ran} tests in {seconds:.1f}s: {len(totals.problems)} failed, {totals.skipped} skipped")
    return 1 if totals.problems else 0


# --- choosing and loading ----------------------------------------------------------------------------------------------

def choose(changed: bool, since: str | None, paths: Sequence[Path]) -> select_tests.Selection:
    """Every test when nothing narrows the run or git cannot say what changed; otherwise the affected ones."""
    if not changed and not paths:
        return select_tests.Selection(full=True)
    try:
        files = select_tests.changed_files(since) if changed else []
        files += select_tests.files_under(paths)
    except select_tests.SelectionError as exc:
        return select_tests.Selection(full=True, notes=[f"cannot tell what changed ({exc}), so every test runs"])
    return select_tests.select(files)


def print_selection(selection: select_tests.Selection) -> None:
    print("\n".join(f"[tests] {note}" for note in selection.notes))
    if selection.full:
        print("[tests] every test module runs")
        return
    print(f"[tests] {len(selection.tests)} test modules selected:")
    print("\n".join(f"  {module}   <- {why}" for module, why in sorted(selection.tests.items())))


def load(selection: select_tests.Selection) -> unittest.TestSuite:
    """Import the test modules in this process, only to list the tests (the workers import them again as they run)."""
    loader = unittest.TestLoader()
    if selection.full:
        return loader.discover("tests", top_level_dir=".")
    return loader.loadTestsFromNames(sorted(selection.tests))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="*", type=Path, help="files or folders; run the tests a change to them affects")
    parser.add_argument("--changed", action="store_true", help="the tests affected by the git diff")
    parser.add_argument("--since", help="with --changed: compare with this commit (default: where the branch left master)")
    parser.add_argument("--list", action="store_true", help="show the selected tests and why, and run nothing")
    parser.add_argument("-j", "--jobs", type=int, default=DEFAULT_WORKERS, help="worker processes (default: CPUs, at most 8)")
    parser.add_argument("--durations", type=int, default=10, metavar="N", help="show the N slowest tests (default 10)")
    return parser


@contextmanager
def run_depth() -> Iterator[None]:
    """Count this run in the environment, which the workers and any test's subprocess inherit, and refuse a loop: a
    test that starts the runner on itself would otherwise start processes without end."""
    before = os.environ.get(DEPTH_ENV)
    depth = int(before) if before and before.isdigit() else 0
    if depth >= MAX_DEPTH:
        raise SystemExit(f"[tests] refusing to start a test run inside {depth} test runs: a test is starting the runner on itself")
    os.environ[DEPTH_ENV] = str(depth + 1)
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(DEPTH_ENV, None)
        else:
            os.environ[DEPTH_ENV] = before


def _keep_going_on_odd_characters() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # a traceback with a non-ASCII character must not hide the failure


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    paths = [path.resolve() for path in args.paths]  # relative to where the user stands, before the move to the root
    os.chdir(HUB_ROOT)
    _keep_going_on_odd_characters()
    selection = choose(args.changed, args.since, paths)
    if args.list:
        print_selection(selection)
        return 0
    print("\n".join(f"[tests] {note}" for note in selection.notes))
    if not selection.full and not selection.tests:
        print("[tests] no test is affected by this change")
        return 0
    with run_depth():
        started = time.monotonic()
        units, broken = make_units(load(selection))
        _init_worker()
        totals = run_all(units, broken, max(1, min(args.jobs, len(units))))
        return report(totals, time.monotonic() - started, args.durations)


if __name__ == "__main__":
    sys.exit(main())
