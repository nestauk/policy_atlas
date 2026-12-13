"""A pytest plugin that records the repository files a test suite reads outside its own folder.

Used once in a while to refresh ``scripts/test_areas.tsv`` (see
``scripts/test_reads.py``). It asks Python to report every file the test process
opens or lists (an "audit hook", a standard Python feature) and every program it
starts, and keeps the ones inside the repository but outside the suite's own
folder (``backend/`` for the backend suite, ``infra/`` for the infra suite), each
with the tests that read it. Reads made while a test file is being imported are
put down to that file; reads made before any test file is imported, to
``<start-up>``. Files a started program reads itself are not seen, only the paths
named on its command line.

Run it with the plugin on the import path and an output folder::

    PYTHONPATH=<repo>/scripts TEST_READS_OUT=<folder> pytest -p test_reads_trace ...

Each test process (each pytest-xdist worker) writes ``<folder>/reads-<worker>.json``:
``{"suite": "backend", "reads": {"docs/x.md": ["tests/a/test_b.py::test_c", ...]}}``.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
_state: dict[str, Any] = {"owner": "<start-up>", "suite": None}
_reads: dict[str, set[str]] = {}


def _record(raw: Any) -> None:
    if isinstance(raw, int) or raw is None:
        return
    try:
        path = Path(os.fsdecode(raw))
    except TypeError:
        return
    if not path.is_absolute():
        path = Path.cwd() / path
    try:
        rel = Path(os.path.normpath(path)).relative_to(REPO)
    except ValueError:
        return
    if not rel.parts or rel.parts[0] in (_state["suite"], ".git") or "node_modules" in rel.parts:
        return
    if rel.parent.name == "__pycache__" and rel.suffix == ".pyc":
        # An import reads the cached bytecode, not the source: name the source.
        rel = rel.parent.parent / (rel.name.split(".", 1)[0] + ".py")
    _reads.setdefault(rel.as_posix(), set()).add(_state["owner"])


def _hook(event: str, args: tuple[Any, ...]) -> None:
    if event == "open":
        _record(args[0])
    elif event in ("os.listdir", "os.scandir") and os.fspath(args[0] or ".") not in sys.path:
        # The import system lists the folders on the import path: not a read by a test.
        _record(args[0])
    elif event == "subprocess.Popen":
        argv = args[1] if isinstance(args[1], list | tuple) else [args[1]]
        for arg in argv:
            if isinstance(arg, str | os.PathLike) and ("/" in os.fspath(arg) or arg == "Makefile"):
                _record(arg)


def pytest_configure(config: pytest.Config) -> None:
    """Start recording; the suite's folder is the one holding its pytest configuration."""
    _state["suite"] = Path(str(config.rootpath)).resolve().relative_to(REPO).parts[0]
    sys.addaudithook(_hook)


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector: pytest.Collector) -> Generator[None, None, None]:
    """Put reads made while a test file is imported down to that file."""
    if isinstance(collector, pytest.Module):
        _state["owner"] = collector.nodeid
    yield


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: pytest.Item) -> Generator[None, None, None]:
    """Put reads made during a test's setup, run and teardown down to the test."""
    _state["owner"] = item.nodeid
    yield


def pytest_sessionfinish(session: pytest.Session) -> None:
    """Write what this process saw."""
    out = os.environ.get("TEST_READS_OUT")
    if not out:
        return
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    target = Path(out) / f"reads-{_state['suite']}-{worker}.json"
    reads = {path: sorted(owners) for path, owners in sorted(_reads.items())}
    target.write_text(json.dumps({"suite": _state["suite"], "reads": reads}, indent=1))
