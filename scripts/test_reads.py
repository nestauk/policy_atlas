"""Write ``scripts/test_areas.tsv``: for a changed repository path, which test suites must run.

Each test suite has its own folder (``backend/``, ``infra/``, ``frontend/``), but some
tests also read files outside it: the backend tests run the scripts in ``scripts/``,
read the ``Makefile`` and some of ``docs/``; the infra tests read backend files. This
script finds those reads and writes them down as one table that a shell step, the
``make test-changed`` command and the task-cycle skills can all read.

How the reads are found:

- backend and infra: from a traced run of the suite (``scripts/test_reads_trace.py``
  records every file each test opens outside its own folder). Pass the folders
  the traced runs wrote to.
- frontend: by reading the test and build-config sources for relative paths that
  point outside ``frontend/`` (vitest runs in Node, which the Python trace cannot see).

The table (tab-separated, ``#`` starts a comment):

- column 1: a path pattern, as in a shell ``case`` statement (``*`` matches any
  characters, ``/`` included);
- column 2: what must run, space-separated: ``backend`` (the whole backend suite),
  ``backend:<test path>`` (that backend test file or folder), ``infra``, ``frontend``,
  or ``none`` (no test reads it).

A changed path takes every row whose pattern matches it. A path that no row matches
means: run everything. A ``backend/`` path inside the backend's own folder is
narrowed further by ``scripts/test_changed.py`` (source folder to test folder).

Usage, from the repository root::

    python3 scripts/test_reads.py --trace <backend trace folder> --trace <infra trace folder>
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TABLE = REPO / "scripts" / "test_areas.tsv"
#: A folder whose traced files all have the same targets is written as one ``dir/*`` row
#: from this many files up, so a new file there is covered too.
COLLAPSE_FROM = 3
#: Paths nothing under test reads, checked by the trace and the frontend scan: changes
#: there need no test suite. (The quick checks of ``make verify`` such as okf-validate
#: and audit-paths are not test suites; they always run.)
UNREAD = ["docs/*"]
SUITES = ("backend", "infra", "frontend")
_LITERAL = re.compile(r"""["'`]([^"'`\s]+)["'`]""")


def traced(folders: list[Path]) -> dict[str, set[str]]:
    """Repository file to targets, from the traced runs' ``reads-*.json`` files.

    Folders are left out: most listed folders are the import system looking for
    modules, not a test reading them (``static_reads`` finds the folders tests name).
    """
    found: dict[str, set[str]] = collections.defaultdict(set)
    for folder in folders:
        for file in sorted(folder.glob("reads-*.json")):
            data = json.loads(file.read_text())
            suite = data["suite"]
            for path, owners in data["reads"].items():
                if not (REPO / path).is_file():
                    continue
                for owner in owners:
                    found[path].add(_target(suite, owner))
    return found


def static_reads(suite: str) -> dict[str, set[str]]:
    """Repository paths outside ``suite/`` that its Python tests name as one string.

    This finds what the trace cannot see: a path a test only checks exists
    (``(REPO / "docs/runbooks" / name).is_file()``), and folders.
    """
    root = REPO / suite
    found: dict[str, set[str]] = collections.defaultdict(set)
    for source in sorted((root / "tests").rglob("*.py")):
        target = f"backend:{source.relative_to(root).as_posix()}" if suite == "backend" else suite
        for literal in _LITERAL.findall(source.read_text(encoding="utf-8")):
            if "/" not in literal or literal.startswith(("http", "/", ".")):
                continue
            candidate = REPO / literal
            if not candidate.exists() or literal.split("/", 1)[0] == suite:
                continue
            rel = candidate.relative_to(REPO).as_posix()
            if rel in SUITES:
                continue  # a whole suite's folder named as a whole: not a read of its files
            found[f"{rel}/*" if candidate.is_dir() else rel].add(target)
    return found


def _target(suite: str, owner: str) -> str:
    if suite != "backend":
        return suite
    if owner == "<start-up>":
        return "backend"
    return f"backend:{owner.split('::', 1)[0]}"


def frontend_reads() -> dict[str, set[str]]:
    """Repository paths outside ``frontend/`` that frontend tests or build configs name."""
    root = REPO / "frontend"
    sources = [
        path
        for path in root.rglob("*")
        if "node_modules" not in path.parts
        and path.suffix in (".ts", ".tsx", ".js", ".mjs")
        and (".test." in path.name or path.parent == root or "test" in path.parts)
    ]
    found: dict[str, set[str]] = collections.defaultdict(set)
    for source in sources:
        for literal in _LITERAL.findall(source.read_text(encoding="utf-8")):
            if "/" not in literal or literal.startswith(("http", "@", "/")):
                continue
            for base in (source.parent, root):
                candidate = (base / literal).resolve()
                if not candidate.exists() or root in candidate.parents or candidate == root:
                    continue
                try:
                    rel = candidate.relative_to(REPO).as_posix()
                except ValueError:
                    continue
                found[rel].add("frontend")
    return found


def rows(reads: dict[str, set[str]]) -> list[tuple[str, list[str]]]:
    """The table's rows: read paths, then the suites' own folders, then unread paths.

    Targets that every read file under a folder shares (from ``COLLAPSE_FROM``
    files up) become one ``folder/*`` row, so a new file there is covered too;
    each file's row keeps only what that folder row does not already give.
    Nothing inside a suite's own folder is collapsed (a change there is narrowed
    by its own rule).
    """
    folders: dict[str, list[str]] = collections.defaultdict(list)
    for path in reads:
        parts = path.split("/")[:-1]
        for depth in range(1, len(parts) + 1):
            folders["/".join(parts[:depth])].append(path)
    covered: dict[str, set[str]] = collections.defaultdict(set)
    out: list[tuple[str, list[str]]] = []
    for folder in sorted(folders, key=lambda f: (f.count("/"), f)):
        if folder.split("/", 1)[0] in SUITES or len(folders[folder]) < COLLAPSE_FROM:
            continue
        shared = set.intersection(*(reads[p] for p in folders[folder]))
        new = shared - set.intersection(*(covered[p] for p in folders[folder]))
        if new:
            out.append((f"{folder}/*", sorted(new)))
            for path in folders[folder]:
                covered[path] |= new
    for path in sorted(reads):
        left = reads[path] - covered[path]
        if left:
            out.append((path, sorted(left)))
    out += [(f"{suite}/*", [suite]) for suite in SUITES]
    out += [(pattern, ["none"]) for pattern in UNREAD]
    return out


def write(table: list[tuple[str, list[str]]]) -> str:
    """The table as text."""
    head = [
        "# Which test suites a changed path needs. Made by scripts/test_reads.py: do not edit.",
        "# Column 1: a path pattern as in a shell `case` statement (* matches any characters,",
        "# / too). Column 2: what must run: backend (the whole backend suite),",
        "# backend:<test path>, infra, frontend, or none. A path takes every row that matches.",
        "# A path that no row matches: run everything.",
    ]
    body = [f"{pattern}\t{' '.join(targets)}" for pattern, targets in table]
    return "\n".join(head + body) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--trace", action="append", type=Path, default=[],
                        help="a folder a traced suite run wrote reads-*.json files to")
    args = parser.parse_args()
    reads = traced(args.trace)
    for more in (static_reads("backend"), static_reads("infra"), frontend_reads()):
        for path, targets in more.items():
            reads[path] |= targets
    TABLE.write_text(write(rows(reads)))
    print(f"wrote {TABLE.relative_to(REPO)}: {len(reads)} read paths")
    return 0


if __name__ == "__main__":
    sys.exit(main())
