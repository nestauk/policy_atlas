"""Mark as ``slow`` the backend tests that take 1 s or more on CI, and old migration round trips.

The fast gate (``make test-fast``, ``make verify-fast``) leaves out every test marked
``slow``; the full gate (``make test``) runs everything. This script picks the tests
to mark from measured CI times, so the choice can be made again the same way.

What it marks (tests already marked ``slow`` are left as they are):

- every test whose median time on CI is 1 second or more. A test's time on CI is the
  gap between its result line and the one before it from the same pytest-xdist worker
  (so it covers setup, the test and teardown). Each worker's first result is left
  out: it also carries the worker's start-up;
- every migration round trip of a revision older than the newest: a test that calls
  ``command.downgrade`` (directly, or through a helper function or a fixture of its
  own file). ``tests/core/test_migration_head.py`` (the newest revision) is not one
  of them.

Where it puts the mark: ``pytestmark = pytest.mark.slow`` at the top of a file when
every test in the file qualifies, on the class when every test in a class qualifies,
otherwise ``@pytest.mark.slow`` on the test function. A parametrised function is
marked whole when half or more of its cases qualify (its cases run the same body).

Usage, from the repository root (the logs are the "verify" job logs of green CI runs,
downloaded with ``gh run view <run id> --log > <file>``)::

    python3 scripts/mark_slow_tests.py LOG [LOG ...]          # print the choice
    python3 scripts/mark_slow_tests.py LOG [LOG ...] --apply  # write the marks

After ``--apply``, sort the imports of the changed files with ``ruff check --fix``.
"""

from __future__ import annotations

import argparse
import ast
import collections
import datetime as dt
import re
import statistics
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
THRESHOLD_S = 1.0
#: The newest revision's round trip stays in the fast gate.
NOT_OLD = {"/".join(("tests", "core", "test_migration_head.py"))}
_RESULT = re.compile(r"\[(gw\d+)\] \[\s*\d+%\] (?:PASSED|SKIPPED|FAILED|XFAIL|XPASS|ERROR) (\S+)")
_STAMP = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)Z? ")

#: Where marks go in one file: ``"module"``, or a set of (class, function); a
#: (class, "") entry marks the whole class.
Marks = set[tuple[str, str]] | str


def ci_times(logs: list[Path]) -> dict[str, float]:
    """Median seconds per test id over the given CI logs (each worker's first result left out).

    Args:
        logs: GitHub Actions job logs, one per run.

    Returns:
        Test id (``tests/...::name[case]``) to its median gap in seconds.
    """
    gaps: dict[str, list[float]] = collections.defaultdict(list)
    for log in logs:
        last: dict[str, dt.datetime] = {}
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            result = _RESULT.search(line)
            stamp = _STAMP.search(line)
            if not result or not stamp:
                continue
            worker, test_id = result.groups()
            when = dt.datetime.fromisoformat(stamp.group(1)[:26])
            if worker in last:
                gaps[test_id].append((when - last[worker]).total_seconds())
            last[worker] = when
    return {test_id: statistics.median(values) for test_id, values in gaps.items()}


def collected(marker: str | None = None) -> set[str]:
    """The test ids pytest collects in ``backend/`` (only those marked ``marker``, if given)."""
    command = ["uv", "run", "pytest", "--collect-only", "-qq", "-p", "no:cacheprovider"]
    if marker:
        command += ["-m", marker]
    out = subprocess.run(command, cwd=BACKEND, capture_output=True, text=True, check=True).stdout
    ids = (line.strip() for line in out.splitlines() if "::" in line)
    return {test_id for test_id in ids if test_id.split("/", 1)[0] == "tests"}


def _calls_downgrade(node: ast.AST, helpers: dict[str, ast.AST], seen: set[str]) -> bool:
    """Whether ``node`` calls ``downgrade``, itself or through a helper or fixture of its file."""
    if isinstance(node, ast.FunctionDef):
        # A fixture the function asks for by name runs before it.
        for arg in node.args.args:
            if arg.arg in helpers and arg.arg not in seen:
                seen.add(arg.arg)
                if _calls_downgrade(helpers[arg.arg], helpers, seen):
                    return True
    for inner in ast.walk(node):
        if not isinstance(inner, ast.Call):
            continue
        func = inner.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        if name == "downgrade":
            return True
        if isinstance(func, ast.Name) and name in helpers and name not in seen:
            seen.add(name)
            if _calls_downgrade(helpers[name], helpers, seen):
                return True
    return False


def round_trips() -> set[tuple[str, str]]:
    """(file, function) of every test that runs a migration downgrade, but the newest's."""
    found: set[tuple[str, str]] = set()
    for path in sorted((BACKEND / "tests").rglob("test_*.py")):
        rel = path.relative_to(BACKEND).as_posix()
        if rel in NOT_OLD:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        helpers: dict[str, ast.AST] = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("test")
        }
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.FunctionDef)
                and node.name.startswith("test")
                and _calls_downgrade(node, helpers, set())
            ):
                found.add((rel, node.name))
    return found


def _function(test_id: str) -> tuple[str, str, str]:
    """(file, class or "", function) of a test id."""
    parts = test_id.split("[", 1)[0].split("::")
    return parts[0], parts[1] if len(parts) == 3 else "", parts[-1]


def choose(
    all_ids: set[str], slow_ids: set[str], times: dict[str, float], trips: set[tuple[str, str]]
) -> dict[str, Marks]:
    """Where each mark goes, per file."""
    unmarked = all_ids - slow_ids
    cases: dict[tuple[str, str, str], list[str]] = collections.defaultdict(list)
    for test_id in unmarked:
        cases[_function(test_id)].append(test_id)
    picked: set[tuple[str, str, str]] = set()
    for key, ids in cases.items():
        qualifying = [
            i for i in ids if times.get(i, 0.0) >= THRESHOLD_S or (key[0], key[2]) in trips
        ]
        if qualifying and 2 * len(qualifying) >= len(ids):
            picked.add(key)
    by_file: dict[str, set[tuple[str, str, str]]] = collections.defaultdict(set)
    for test_id in all_ids:
        by_file[_function(test_id)[0]].add(_function(test_id))
    placed: dict[str, Marks] = {}
    for file, functions in sorted(by_file.items()):
        mine = functions & picked
        if not mine:
            continue
        # A function already marked counts as marked for the file- and class-wide choice.
        done = {f for f in functions if f in picked or f not in cases}
        if done == functions:
            placed[file] = "module"
            continue
        marks: set[tuple[str, str]] = set()
        for cls in {f[1] for f in mine if f[1]}:
            if {f for f in functions if f[1] == cls} <= done:
                marks.add((cls, ""))
        marks |= {(f[1], f[2]) for f in mine if (f[1], "") not in marks}
        placed[file] = marks
    return placed


def apply(placed: dict[str, Marks]) -> None:
    """Write the marks into the test files."""
    for file, marks in placed.items():
        path = BACKEND / file
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        tree = ast.parse("".join(lines))
        inserts: list[tuple[int, str]] = []  # (0-based line index, text) inserted before it
        if marks == "module":
            imports = [n for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)]
            after = (imports[-1].end_lineno or 0) if imports else 0
            inserts.append((after, "\npytestmark = pytest.mark.slow\n"))
        else:
            assert isinstance(marks, set)
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    if (node.name, "") in marks:
                        inserts.append(_above(node, lines))
                    for child in node.body:
                        if isinstance(child, ast.FunctionDef) and (node.name, child.name) in marks:
                            inserts.append(_above(child, lines))
            for node in tree.body:
                if isinstance(node, ast.FunctionDef) and ("", node.name) in marks:
                    inserts.append(_above(node, lines))
        for index, text in sorted(inserts, reverse=True):
            lines.insert(index, text)
        source = "".join(lines)
        if not re.search(r"^import pytest$", source, re.M):
            source = _add_pytest_import(source)
        path.write_text(source, encoding="utf-8")


def _above(node: ast.FunctionDef | ast.ClassDef, lines: list[str]) -> tuple[int, str]:
    """The mark as a decorator line just above the ``def`` or ``class`` line."""
    index = node.lineno - 1
    indent = lines[index][: len(lines[index]) - len(lines[index].lstrip())]
    return index, f"{indent}@pytest.mark.slow\n"


def _add_pytest_import(source: str) -> str:
    """Add ``import pytest`` before the first import after ``from __future__`` (run
    ``ruff check --fix`` on the file afterwards to sort it)."""
    tree = ast.parse(source)
    first = next(
        n
        for n in tree.body
        if isinstance(n, ast.Import | ast.ImportFrom)
        and not (isinstance(n, ast.ImportFrom) and n.module == "__future__")
    )
    lines = source.splitlines(keepends=True)
    lines.insert(first.lineno - 1, "import pytest\n")
    return "".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("logs", nargs="+", type=Path, help="CI verify job logs")
    parser.add_argument("--apply", action="store_true", help="write the marks")
    args = parser.parse_args()
    times = ci_times(args.logs)
    all_ids, slow_ids = collected(), collected("slow")
    trips = round_trips()
    placed = choose(all_ids, slow_ids, times, trips)
    unmarked = all_ids - slow_ids

    def marked(test_id: str) -> bool:
        file, cls, function = _function(test_id)
        marks = placed.get(file)
        return bool(marks) and (marks == "module" or (cls, "") in marks or (cls, function) in marks)

    to_mark = {i for i in unmarked if marked(i)}
    kept = unmarked - to_mark
    total = sum(times.get(i, 0.0) for i in all_ids)
    fast_before = sum(times.get(i, 0.0) for i in unmarked)
    fast_after = sum(times.get(i, 0.0) for i in kept)
    trips_marked = sum(1 for i in to_mark if (_function(i)[0], _function(i)[2]) in trips)
    heavy_marked = sum(1 for i in to_mark if times.get(i, 0.0) >= THRESHOLD_S)
    print(f"tests collected: {len(all_ids)}, already slow: {len(slow_ids)}")
    print(f"to mark: {len(to_mark)}")
    print(f"  of them round trips of old migrations: {trips_marked}")
    print(f"  of them {THRESHOLD_S:g} s or more on CI: {heavy_marked}")
    print(
        f"summed CI time: {total:.0f} s; fast set before: {len(unmarked)} tests, "
        f"{fast_before:.0f} s ({fast_before / total:.1%}); after: {len(kept)} tests, "
        f"{fast_after:.0f} s ({fast_after / total:.1%})"
    )
    for file, marks in placed.items():
        print(f"  {file}: {'whole file' if marks == 'module' else sorted(marks)}")
    if args.apply:
        apply(placed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
