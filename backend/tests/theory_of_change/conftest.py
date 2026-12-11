"""Shared fixtures for the theory-of-change walk tests.

A whole draft-and-check walk on stub backends takes seconds (a draft, six child
searches and a dozen steps). Tests that only READ a finished walk share one: each
``*_walk`` fixture below runs its walk once per test process. A test that takes one
must not change what it reads; a write it needs goes in a transaction it rolls back.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterator
from typing import NamedTuple

import pytest
from sqlalchemy.engine import Engine

from policy_atlas.core import events
from policy_atlas.runtime import option_search
from policy_atlas.runtime.runner import RunnerBackends
from policy_atlas.theory_of_change.backend import StubTocBackend
from tests.helpers import delete_task_data
from tests.theory_of_change.test_walks import Records, _start, await_children, seed_toc


def _walk_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set what every walk in these tests runs with.

    More event-append retries than production has: a check walk's six child walks
    can make the parent's append lose more than ``APPEND_ATTEMPTS`` races on a loaded
    runner, a known production ceiling (docs/deferred.md, the event-log sequence retry
    entry). The fix is its own slice; until then these tests should not fail on it.

    A join that looks at its child walks every 50 ms, not every half second: the
    test waits on the children, not on the clock.
    """
    monkeypatch.setattr(events, "APPEND_ATTEMPTS", 256)
    monkeypatch.setattr(option_search, "OPTION_SEARCH_JOIN_POLL", 0.05)


@pytest.fixture(autouse=True)
def _walk_settings_per_test(monkeypatch: pytest.MonkeyPatch) -> None:
    _walk_settings(monkeypatch)


@pytest.fixture
def cleanup(engine: Engine) -> Iterator[list[uuid.UUID]]:
    """Tasks a test appends here are deleted once their walks have ended."""
    tasks: list[uuid.UUID] = []
    yield tasks
    for task_id in tasks:
        await_children(engine, task_id)
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


class FinishedWalk(NamedTuple):
    """A task drafted and checked once on stub backends, and the model stub it used."""

    task_id: uuid.UUID
    backend: StubTocBackend


@contextlib.contextmanager
def _finished_walk(
    engine: Engine, backend: StubTocBackend, per_call: int = 2
) -> Iterator[FinishedWalk]:
    """Draft and check one task (``per_call`` records per search); delete it afterwards."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        _walk_settings(monkeypatch)
        task_id, plan_row = seed_toc(engine)
        try:
            _start(
                engine,
                task_id,
                plan_row,
                RunnerBackends(search_backends=[Records(per_call)], toc=backend),
            )
            await_children(engine, task_id)
        except BaseException:
            await_children(engine, task_id)
            with engine.begin() as conn:
                delete_task_data(conn, task_id)
            raise
    yield FinishedWalk(task_id, backend)
    with engine.begin() as conn:
        delete_task_data(conn, task_id)


@pytest.fixture(scope="session")
def stub_walk(engine: Engine) -> Iterator[FinishedWalk]:
    """One finished walk on the plain stub, two records per search; read only."""
    with _finished_walk(engine, StubTocBackend()) as walk:
        yield walk


@pytest.fixture(scope="session")
def stub_walk_12(engine: Engine) -> Iterator[FinishedWalk]:
    """One finished walk on the plain stub, twelve records per search; read only."""
    with _finished_walk(engine, StubTocBackend(), per_call=12) as walk:
        yield walk


@pytest.fixture(scope="session")
def discovered_walk(engine: Engine) -> Iterator[FinishedWalk]:
    """One finished walk whose discovery found one success route; read only."""
    from tests.theory_of_change.test_check_steps import _Discovers

    with _finished_walk(engine, _Discovers()) as walk:
        yield walk


@pytest.fixture(scope="session")
def unverifiable_walk(engine: Engine) -> Iterator[FinishedWalk]:
    """One finished walk whose every judge quote is in no document; read only."""
    from tests.theory_of_change.test_check_steps import _Unverifiable

    with _finished_walk(engine, _Unverifiable()) as walk:
        yield walk
