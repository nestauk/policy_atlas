"""Run the backend tests a branch's change affects, then type check and lint.

``make test-changed`` (optionally ``BASE=<git ref>``, default ``origin/dev``) runs this.
It is the gate for a commit between full gates: it runs every backend test of the
areas the branch touched, slow ones included, plus the cross-cutting guards the change
triggers, then ``mypy`` and ``ruff`` over the whole backend as ``make verify-fast``
does. The full gate (``make verify``) still runs everything; a change that breaks
another area through an import is found there.

Two modes, printed at the start of the run:

- **Default**: the chosen tests, fast and slow (tests marked ``slow`` take a second or
  more). Use it, or the full gate, before opening a pull request.
- **Fast only** (``--fast``, ``make test-changed FAST=1``): the chosen tests not marked
  ``slow``, for a quick check while working. The guard checks still run.

When a path selects the whole suite (the fail-safe rows below), the default mode runs
the whole fast suite, plus the slow tests of the test folders the change actually
touched, plus the slow guards it triggered. It does not run every slow test in the
repository: that is the full gate's job.

Which tests, for each changed path (committed since ``BASE``, uncommitted or new):

- **The whole suite** (fail safe) for a path that many parts of the code rest on:
  ``core/`` and ``runtime/`` (the shared base and the walk engine: most of the code
  imports them), a file at the top of the package (``worker.py``,
  ``model_routes.toml``), the migrations (``alembic/``), ``pyproject.toml`` and
  ``uv.lock``, any ``conftest.py``, the shared test helpers at the top of ``tests/``,
  the shared test data (``tests/data``, ``tests/fixtures``), any other file in
  ``backend/``, the tables ``scripts/test_areas.tsv`` and ``scripts/test_guards.tsv``,
  this script, and any path the table does not list.
- ``backend/src/policy_atlas/<area>/...``: ``backend/tests/<area>``.
- ``backend/tests/<area>/...``: that folder, plus every test folder that imports
  the changed module (test helpers are shared across folders).
- anything outside ``backend/``: the rows of ``scripts/test_areas.tsv`` that match it
  (``none`` means no test reads it). Rows that name the infra or frontend suite are
  printed as a reminder; this command runs only the backend.
- **Cross-cutting guards**, on top of the above: the rows of ``scripts/test_guards.tsv``
  that match the path. These are tests that read code from every area (the test that
  pins every model request, the step-list test, the source scans) and the
  ``make prompt-guard`` and ``make drift-check`` checks. The table says why each
  pattern triggers its guard.

It prints what it chose and why before it runs anything, with each guard and the
first path that triggered it.

``--suites`` only prints which whole suites the change needs (``backend=true`` and
``frontend=true`` lines). The CI workflow reads them to skip a suite that the change
cannot affect; a path the table does not list needs both.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
TABLE = REPO / "scripts" / "test_areas.tsv"
GUARDS = REPO / "scripts" / "test_guards.tsv"
SRC = "backend/src/policy_atlas/"
TESTS = "backend/tests/"
ALL = "all"
#: The test folder, relative to ``backend/`` (where pytest runs).
TEST_DIR = "tests"
#: Paths that run the whole suite (shell ``case`` patterns; ``*`` matches ``/`` too).
FAIL_SAFE = [
    "backend/src/policy_atlas/core/*",
    "backend/src/policy_atlas/runtime/*",
    "backend/alembic/*",
    "backend/alembic.ini",
    "backend/pyproject.toml",
    "backend/uv.lock",
    "backend/tests/data/*",
    "backend/tests/fixtures/*",
    "backend/*conftest.py",
    "scripts/test_areas.tsv",
    "scripts/test_guards.tsv",
    "scripts/test_changed.py",
]


@dataclass
class Choice:
    """What to run.

    Attributes:
        tests: Backend test paths (relative to ``backend/``). ``"all"`` among them means
            the whole suite; the other paths then are the touched folders and guards.
        reasons: One line per changed path (the path, then what it brought in), then
            one line per guard (the guard, then the first path that triggered it).
        other_suites: Other suites the table says the change needs (not run here).
        checks: ``make`` targets to run from the repository root (guard checks).
    """

    tests: set[str] = field(default_factory=set)
    reasons: list[str] = field(default_factory=list)
    other_suites: set[str] = field(default_factory=set)
    checks: set[str] = field(default_factory=set)


def read_table(text: str) -> list[tuple[str, list[str]]]:
    """The rows of ``test_areas.tsv``: (pattern, targets)."""
    rows = []
    for line in text.splitlines():
        if line.strip() and not line.startswith("#"):
            pattern, targets = line.split("\t", 1)
            rows.append((pattern, targets.split()))
    return rows


def choose(
    changed: list[str],
    table: list[tuple[str, list[str]]],
    importers: dict[str, set[str]],
    test_dirs: set[str],
    guards: list[tuple[str, list[str]]] | None = None,
) -> Choice:
    """Pick the backend tests and guard checks for the changed paths.

    Args:
        changed: Changed repository paths (``backend/src/...``, ``docs/...``).
        table: The rows of ``test_areas.tsv``.
        importers: Test module path (``backend/tests/runtime/step_checks.py``) to the
            test folders (``tests/api``) whose files import it.
        test_dirs: The test folders that exist (``tests/api``, ``tests/core``, ...).
        guards: The rows of ``test_guards.tsv``.

    Returns:
        The choice; ``"all"`` in ``tests`` means the whole suite.
    """
    choice = Choice()
    triggered: dict[str, str] = {}
    for path in sorted(set(changed)):
        picked, why = _for_path(path, table, importers, test_dirs, choice.other_suites)
        choice.tests |= picked
        choice.reasons.append(f"{path}: {why}")
        for pattern, targets in guards or []:
            if fnmatch.fnmatchcase(path, pattern):
                for target in targets:
                    triggered.setdefault(target, path)
    for target, path in sorted(triggered.items()):
        kind, name = target.split(":", 1)
        if kind == "check":
            choice.checks.add(name)
        else:
            choice.tests.add(name)
        choice.reasons.append(f"guard {name}: triggered by {path}")
    return choice


def _for_path(
    path: str,
    table: list[tuple[str, list[str]]],
    importers: dict[str, set[str]],
    test_dirs: set[str],
    other_suites: set[str],
) -> tuple[set[str], str]:
    if any(fnmatch.fnmatchcase(path, pattern) for pattern in FAIL_SAFE):
        area = _area(path, test_dirs)
        return {ALL, *area}, "on the fail-safe list: the whole suite" + "".join(
            f" (touched folder {a})" for a in area
        )
    if path.startswith(SRC):
        rest = path[len(SRC):].split("/")
        if len(rest) == 1:
            return {ALL}, "a file at the top of the package: the whole suite"
        area = f"{TEST_DIR}/{rest[0]}"
        if area in test_dirs:
            return {area}, area
        return {ALL}, f"no folder {area}: the whole suite"
    if path.startswith(TESTS):
        rest = path[len(TESTS):].split("/")
        if len(rest) == 1:
            return {ALL}, "a shared test helper: the whole suite"
        area = f"{TEST_DIR}/{rest[0]}"
        picked = {area, *importers.get(path, set())}
        if ALL in picked:
            return picked, "imported by a shared test helper: the whole suite"
        return picked, " ".join(sorted(picked))
    if path.startswith("backend/"):
        return {ALL}, "a backend file outside the source and test folders: the whole suite"
    targets = [t for pattern, ts in table if fnmatch.fnmatchcase(path, pattern) for t in ts]
    if not targets:
        return {ALL}, "not in scripts/test_areas.tsv: the whole suite"
    picked: set[str] = set()
    for target in targets:
        if target == "backend":
            picked.add(ALL)
        elif target.startswith("backend:"):
            picked.add(target.split(":", 1)[1])
        elif target != "none":
            other_suites.add(target)
    if not picked:
        return set(), "no backend test reads it" + _also(targets)
    return picked, " ".join(sorted(picked)) + _also(targets)


def _area(path: str, test_dirs: set[str]) -> set[str]:
    """The test folder of a source or test path in an area (``tests/core``), if any."""
    for prefix in (SRC, TESTS):
        rest = path[len(prefix):].split("/") if path.startswith(prefix) else []
        if len(rest) > 1 and f"{TEST_DIR}/{rest[0]}" in test_dirs:
            return {f"{TEST_DIR}/{rest[0]}"}
    return set()


def suites(changed: list[str], table: list[tuple[str, list[str]]]) -> set[str]:
    """Which whole suites (``backend``, ``frontend``) the changed paths need.

    A coarser answer than :func:`choose`, for CI: any backend test the table names
    means the backend suite. The infra tests and the small checks are not in the
    answer because CI always runs them.

    Args:
        changed: Changed repository paths.
        table: The rows of ``test_areas.tsv``.

    Returns:
        The suites to run. A path that no row matches gives both (fail safe).
    """
    needed: set[str] = set()
    for path in changed:
        targets = [t for pattern, ts in table if fnmatch.fnmatchcase(path, pattern) for t in ts]
        if not targets:
            return {"backend", "frontend"}
        needed |= {t.split(":", 1)[0] for t in targets} & {"backend", "frontend"}
    return needed


def _also(targets: list[str]) -> str:
    others = sorted({t for t in targets if t in ("infra", "frontend")})
    return f" (also needs: {', '.join(others)})" if others else ""


def test_importers() -> dict[str, set[str]]:
    """Each backend test module to the test folders whose files import it, directly or not.

    A module imported from a file at the top of ``tests/`` (a shared helper) maps to
    ``all``: every folder may use it.
    """
    imported_by: dict[str, set[str]] = {}
    for path in (BACKEND / "tests").rglob("*.py"):
        importer = "backend/" + path.relative_to(BACKEND).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            module = node.module if isinstance(node, ast.ImportFrom) and node.level == 0 else None
            if module and module.startswith("tests."):
                target = "backend/" + module.replace(".", "/") + ".py"
                imported_by.setdefault(target, set()).add(importer)
    found: dict[str, set[str]] = {}
    for module in imported_by:
        seen, todo = set(), [module]
        while todo:
            for importer in imported_by.get(todo.pop(), set()) - seen:
                seen.add(importer)
                todo.append(importer)
        found[module] = {_folder(importer) for importer in seen}
    return found


def _folder(module: str) -> str:
    parts = module[len(TESTS):].split("/")
    return ALL if len(parts) == 1 else f"{TEST_DIR}/{parts[0]}"


def changed_paths(base: str) -> list[str]:
    """Paths changed since ``base`` (merge base), uncommitted, or new and not ignored."""
    def git(*args: str) -> list[str]:
        out = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=True)
        return [line for line in out.stdout.splitlines() if line]

    return sorted(
        set(git("diff", "--name-only", f"{base}...HEAD"))
        | set(git("diff", "--name-only", "HEAD"))
        | set(git("ls-files", "--others", "--exclude-standard"))
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--base", default="origin/dev", help="git ref to compare with")
    parser.add_argument("--dry-run", action="store_true", help="print the choice only")
    parser.add_argument("--suites", action="store_true", help="print the suites needed, for CI")
    parser.add_argument("--fast", action="store_true", help="leave out the tests marked slow")
    args = parser.parse_args()
    if args.suites:
        needed = suites(changed_paths(args.base), read_table(TABLE.read_text()))
        for suite in ("backend", "frontend"):
            print(f"{suite}={'true' if suite in needed else 'false'}")
        return 0
    test_dirs = {f"{TEST_DIR}/{p.name}" for p in (BACKEND / "tests").iterdir() if p.is_dir()}
    choice = choose(
        changed_paths(args.base),
        read_table(TABLE.read_text()),
        test_importers(),
        test_dirs,
        read_table(GUARDS.read_text()),
    )
    print(f"Changed since {args.base} (with uncommitted and new files):")
    for line in choice.reasons or ["(nothing)"]:
        print(f"  {line}")
    narrow = sorted(choice.tests - {ALL})
    if args.fast:
        print("Mode: fast only (--fast, FAST=1): tests marked slow are left out")
    else:
        print("Mode: default: fast and slow tests")
    if ALL in choice.tests:
        extra = "" if args.fast or not narrow else f", and the slow tests of: {' '.join(narrow)}"
        print(f"Backend tests: the whole fast suite{extra}")
    else:
        print(f"Backend tests: {' '.join(narrow) or 'none'}")
    if choice.checks:
        print(f"Checks: {' '.join(f'make {c}' for c in sorted(choice.checks))}")
    if choice.other_suites:
        print(f"Also needed, not run here: {', '.join(sorted(choice.other_suites))} tests")
    if args.dry_run:
        return 0
    pytest = ["uv", "run", "pytest", "-n", "auto"]
    steps: list[tuple[list[str], Path]] = []
    if ALL in choice.tests:
        steps.append(([*pytest, "-m", "not slow"], BACKEND))
        if narrow and not args.fast:
            steps.append(([*pytest, "-m", "slow", *narrow], BACKEND))
    elif narrow:
        steps.append(([*pytest, *(["-m", "not slow"] if args.fast else []), *narrow], BACKEND))
    steps += [(["make", check], REPO) for check in sorted(choice.checks)]
    steps += [
        (["uv", "run", "mypy", "src", "tests"], BACKEND),
        (["uv", "run", "ruff", "check", "src", "tests"], BACKEND),
    ]
    if "drift-check" in choice.checks and not (REPO / "frontend" / "node_modules").is_dir():
        print("make drift-check needs frontend/node_modules: run `make frontend-install` first")
        return 1
    env = {**os.environ, "DATABASE_URL": os.environ["TEST_DATABASE_URL"]}
    for step, cwd in steps:
        print(f"$ {' '.join(step)}", flush=True)
        # pytest exits 5 when the selection holds no test (a folder with no slow test).
        passed = (0, 5) if "pytest" in step else (0,)
        if subprocess.run(step, cwd=cwd, env=env).returncode not in passed:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
