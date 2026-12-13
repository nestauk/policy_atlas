"""Checks every step's tests reuse: no connection held while slow, a stop not held up,
and safe to run again.

``watched_engine`` (a context manager) and ``held_connections`` (the same as a fixture):
hand the step its own engine and record how many of that engine's pooled connections
are checked out each time a stub's slow call calls ``sample()``. They fail unless every
sample is 0.

``StopCheck``: while the step waits in a slow call, asks for the run to stop and fails
unless the stop's writes are not held up by the step. The writes are rolled back, so
the same run can serve as a run never cut. A step's tests do both checks inside the
run never cut that their cut-and-run-again test makes anyway, so the step runs once.

``cut_at`` and ``run_slot``: ``cut_at(owner, "name")`` makes a function raise ``Cut`` (a
``BaseException``, so no ``except Exception`` catches it, as with a killed worker) from
its n-th call on; ``run_slot`` then runs that step's slot again as a resumed walk would.
Compare ``task_rows`` and the stubs' call counts with a run that was never cut.
"""

from __future__ import annotations

import contextlib
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any, TypeVar, cast

import pytest
from sqlalchemy import Table, create_engine, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.pool import QueuePool

from policy_atlas.api.run_queue import cancel_run
from policy_atlas.core import events
from policy_atlas.core.schema import (
    capability_run,
    chunk,
    chunk_embedding,
    event_log,
    metadata,
    task_source_snapshot,
)
from policy_atlas.runtime import runner as runner_module
from policy_atlas.runtime import step_io
from policy_atlas.runtime.task_plan import ComponentStep


class Cut(BaseException):  # noqa: N818 - named for what happened
    """A worker killed at a cut point: no ``except Exception`` sees it."""


class HeldConnections:
    """The step's engine, and the connections it held at each slow call.

    Attributes:
        engine: The engine to give the step (its own pool).
        samples: ``engine.pool.checkedout()`` at each ``sample()``.
    """

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.samples: list[int] = []

    def sample(self) -> None:
        """Record the connections checked out now; call it from inside a stubbed slow call."""
        self.samples.append(cast(QueuePool, self.engine.pool).checkedout())


@contextlib.contextmanager
def watched_engine(engine: Engine) -> Iterator[HeldConnections]:
    """A fresh engine for one run of a step; on leaving, fails if a slow call held a connection.

    Args:
        engine: The test database's engine (its address is reused).

    Yields:
        The watch: give its ``engine`` to the step and call its ``sample()`` from
        inside each stubbed slow call.
    """
    own = create_engine(engine.url.render_as_string(hide_password=False))
    watch = HeldConnections(own)
    try:
        yield watch
    finally:
        own.dispose()
    assert watch.samples, "the stubbed slow call never ran"
    assert set(watch.samples) == {0}, f"connections held during slow calls: {watch.samples}"


@pytest.fixture
def held_connections(engine: Engine) -> Iterator[HeldConnections]:
    """A fresh engine for the step under test; fails the test if a slow call held a connection."""
    with watched_engine(engine) as watch:
        yield watch


_T = TypeVar("_T")


class StopCheck:
    """A stop asked while the step waits in a slow call, which must not wait for the step.

    Call ``hold()`` from inside the stub's slow calls and run the step's slot with
    ``run(slot)``. The slot runs in a thread; once a call waits in ``hold()``, the
    stop's writes are made (the run's cancel and an event, flushed as a commit would
    write it) and timed: they must take under 5 s, so the step holds nothing they wait
    for. They are then rolled back, so the run goes on as a run never stopped.

    Attributes:
        started: Set when the first slow call waits.
        release: Set when the stop was asked; every slow call waits for it.
    """

    def __init__(self, engine: Engine, *, task_id: uuid.UUID, run_id: uuid.UUID) -> None:
        self.engine, self.task_id, self.run_id = engine, task_id, run_id
        self.started, self.release = threading.Event(), threading.Event()

    def hold(self) -> None:
        """Wait in the slow call until the stop was asked."""
        self.started.set()
        assert self.release.wait(timeout=60)

    def run(self, slot: Callable[[], _T]) -> _T:
        """Run ``slot`` in a thread, ask the stop while it waits, and return its result."""
        result: list[_T] = []
        error: list[BaseException] = []

        def target() -> None:
            try:
                result.append(slot())
            except BaseException as exc:  # noqa: BLE001 - raised again below
                error.append(exc)

        worker = threading.Thread(target=target)
        worker.start()
        try:
            assert self.started.wait(timeout=120), "the step made no slow call"
            began = time.monotonic()
            with self.engine.connect() as conn:
                stop = conn.begin()
                cancel_run(
                    self.engine, conn, task_id=self.task_id, run_id=self.run_id, actor="test"
                )
                events.append(
                    conn, task_id=self.task_id, run_id=None, event_type="test.stop_asked",
                    payload={},
                )
                events.flush(conn)
                waited = time.monotonic() - began
                stop.rollback()
            assert waited < 5, f"the stop waited {waited:.1f} s for the step"
        finally:
            self.release.set()
            worker.join(timeout=120)
        assert not worker.is_alive()
        if error:
            raise error[0]
        return result[0]


@contextlib.contextmanager
def cut_at(owner: Any, name: str, *, after: int = 0) -> Iterator[list[int]]:
    """Make ``owner.name`` raise :class:`Cut` from its ``after + 1``-th call on.

    The cut is sticky (every later call raises too), so the step's other
    threads stop where a killed process would.

    Args:
        owner: The module or object that holds the function.
        name: The function's name on it.
        after: How many calls go through before the cut.

    Yields:
        A one-item list with the number of calls that went through.
    """
    original = getattr(owner, name)
    through = [0]

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if through[0] >= after:
            raise Cut(f"{name} cut")
        through[0] += 1
        return original(*args, **kwargs)

    setattr(owner, name, wrapper)
    try:
        yield through
    finally:
        setattr(owner, name, original)


def open_walk(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    parent: uuid.UUID | None = None,
) -> uuid.UUID:
    """Write a running walk row (under ``parent``, if given) for a step; returns its id."""
    walk_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            capability_run.insert().values(
                capability_run_id=walk_id,
                task_id=task_id,
                evidence_scope_id=scope_id,
                capability="evidence_search",
                plan_id=uuid.uuid4(),
                plan_version=1,
                status="running",
                started_at=datetime.now(UTC),
                parent_capability_run_id=parent,
            )
        )
    return walk_id


def run_slot(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    walk_id: uuid.UUID,
    component: str,
    plan: Any,
    backends: runner_module.RunnerBackends,
    reference_kwargs: dict[str, uuid.UUID] | None = None,
    directive_delta: dict[str, Any] | None = None,
    retry_cap: int = 0,
) -> Any:
    """Run the walk's next slot of one step as the runner does; returns the last try.

    An attempt a cut left open is closed first (``cut``), as a resumed walk
    does, so the step runs again in the same slot.
    """
    with engine.begin() as conn:
        step_io.cut_open_attempts(conn, capability_run_id=walk_id)
    attempts = runner_module._run_step_tries(
        engine,
        retry_cap=retry_cap,
        flagged_events=[],
        task_id=task_id,
        evidence_scope_id=scope_id,
        plan=plan,
        plan_id=uuid.uuid4(),
        plan_version=1,
        step=ComponentStep(component=component),
        directive_delta=directive_delta or {},
        reference_kwargs=reference_kwargs or {},
        backends=backends,
        session_id=None,
        capability_run_id=walk_id,
    )
    return attempts[-1]


#: Events every attempt writes about itself; a rerun writes them again by design.
_FRAME_EVENTS = frozenset(
    {
        "run.started",
        "plan.compiled",
        "component.started",
        "component.completed",
        "component.failed",
        "component.timing",
        "component.cut",
        "run.completed",
        "run.failed",
    }
)


def task_rows(engine: Engine, task_id: uuid.UUID) -> dict[str, int]:
    """Row counts of everything a task owns, for comparing a cut-and-rerun with a clean run.

    Every table with a ``task_id`` (but the attempts, the event log and the
    live ticks, which are progress of the moment and not results), the task's
    documents' chunks and embeddings, and its events by type (but the attempts'
    own lifecycle events).
    """
    counts: dict[str, int] = {}
    with engine.connect() as conn:
        for table in metadata.sorted_tables:
            if "task_id" not in table.c or table.name in ("runs", "event_log", "live_tick"):
                continue
            counts[table.name] = _count(conn, table, table.c.task_id == task_id)
        documents = select(task_source_snapshot.c.source_snapshot_id).where(
            task_source_snapshot.c.task_id == task_id
        )
        counts["documents"] = conn.execute(
            select(func.count(func.distinct(task_source_snapshot.c.source_snapshot_id))).where(
                task_source_snapshot.c.task_id == task_id
            )
        ).scalar_one()
        counts["chunks"] = _count(conn, chunk, chunk.c.source_snapshot_id.in_(documents))
        embedded = chunk_embedding.join(chunk, chunk.c.chunk_id == chunk_embedding.c.chunk_id)
        counts["embeddings"] = conn.execute(
            select(func.count())
            .select_from(embedded)
            .where(chunk.c.source_snapshot_id.in_(documents))
        ).scalar_one()
        for event_type, count in conn.execute(
            select(event_log.c.event_type, func.count())
            .where(event_log.c.task_id == task_id)
            .group_by(event_log.c.event_type)
        ):
            if event_type not in _FRAME_EVENTS:
                counts[f"event:{event_type}"] = count
    return counts


def _count(conn: Any, table: Table, where: Any) -> int:
    return int(conn.execute(select(func.count()).select_from(table).where(where)).scalar_one())


def counting(calls: dict[str, int], key: str, fn: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap ``fn`` so each call adds one to ``calls[key]``."""

    def wrapped(*args: Any, **kwargs: Any) -> Any:
        calls[key] = calls.get(key, 0) + 1
        return fn(*args, **kwargs)

    return wrapped


def slow_but(cases: list[Any], *fast: Any) -> list[Any]:
    """The cases, each but ``fast`` marked ``slow``.

    A cut-and-run-again matrix keeps one fast case for each way a step writes
    (all at its end; each item before its end, skipped once saved); the full
    suite runs every case.
    """
    return [
        case
        if case in fast
        else pytest.param(*case if isinstance(case, tuple) else (case,), marks=pytest.mark.slow)
        for case in cases
    ]
