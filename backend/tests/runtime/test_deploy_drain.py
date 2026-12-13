"""A worker told to stop hands its runs back at a step end; another worker finishes them.

Worker A runs a task's run. At a step boundary it gets the stop signal
(``Worker.shutdown``): it takes no new run, its runs stop at their step end
and go back to the queue whole, children included. Worker B then claims the
run and goes on from its last finished step. The task's rows at the end equal
those of a run never stopped. A child walk still inside a step when another
worker takes its run over is refused its next write.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.engine import Engine

from policy_atlas.api import run_io
from policy_atlas.api.run_queue import execute_claim
from policy_atlas.core.schema import capability_run, event_log, runs, worker
from policy_atlas.runtime import fencing, option_search, stops
from policy_atlas.runtime import harness as step_harness
from policy_atlas.runtime import runner as runner_module
from policy_atlas.runtime.worker import Worker, WorkerConfig
from tests.helpers import delete_task_data
from tests.runtime.resume_harness import drive, quiet_queue, walk_statuses
from tests.runtime.step_checks import task_rows
from tests.runtime.test_resume_parity import _evidence_search, _longlist
from tests.runtime.test_runner import _runner_backends

__all__ = ["quiet_queue"]

#: Events only a handed-back run writes: its return to the queue, the take-over's
#: record, and a child walk opened again under its own id.
_HAND_BACK_EVENTS = ("event:run.queued", "event:run.resumed", "event:run.opened")

_CONFIG = WorkerConfig(cap=2, ceiling=100, streak_s=0.0)


@pytest.fixture
def cleanup(engine: Engine) -> Iterator[list[uuid.UUID]]:
    tasks: list[uuid.UUID] = []
    yield tasks
    with engine.begin() as conn:
        for task_id in tasks:
            delete_task_data(conn, task_id)


def _worker(engine: Engine) -> Worker:
    taker = Worker(
        engine,
        _CONFIG,
        execute=lambda w, c: execute_claim(w, c, backends=_runner_backends(), run_resume=True),
        heartbeat_engine=engine,
    )
    taker.register()
    return taker


def _run_to_end(taker: Worker, deadline: float) -> None:
    while taker.scan() or taker.held:
        assert time.monotonic() < deadline, "the runs did not end"
        taker.wait_idle(timeout=1.0)


def _rows(engine: Engine, task_id: uuid.UUID) -> dict[str, int]:
    return {
        name: count
        for name, count in task_rows(engine, task_id).items()
        if name not in _HAND_BACK_EVENTS
    }


def _event_types(engine: Engine, task_id: uuid.UUID) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(event_log.c.event_type).where(event_log.c.task_id == task_id)
            ).scalars()
        )


def _stop_at_boundary(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, first: Worker, *, in_child: bool
) -> threading.Event:
    """Send A the stop signal at its walks' first step boundary (a child's, with ``in_child``).

    Returns:
        Set once A's shutdown has returned.
    """
    stopped = threading.Event()
    original = runner_module._handle_after_component_boundary

    def boundary(*args: Any, **kwargs: Any) -> Any:
        held = fencing.current()
        if held is not None and held.worker_id == first.worker_id and not stopped.is_set():
            with engine.connect() as conn:
                parent = conn.execute(
                    select(capability_run.c.parent_capability_run_id).where(
                        capability_run.c.capability_run_id == kwargs["capability_run_id"]
                    )
                ).scalar_one()
            if (parent is not None) == in_child and not getattr(boundary, "sent", False):
                boundary.sent = True  # type: ignore[attr-defined]

                def signal() -> None:
                    first.shutdown(step_end_s=120.0)
                    stopped.set()

                threading.Thread(target=signal, daemon=True).start()
        return original(*args, **kwargs)

    monkeypatch.setattr(runner_module, "_handle_after_component_boundary", boundary)
    return stopped


def _children_of(first: Worker, monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Count A's child walks still in flight (they run on shared pools)."""
    in_flight = {"n": 0}
    lock = threading.Lock()
    original = option_search._run_child

    def child(*args: Any, **kwargs: Any) -> None:
        held = fencing.current()
        mine = held is not None and held.worker_id == first.worker_id
        with lock:
            in_flight["n"] += mine
        try:
            original(*args, **kwargs)
        finally:
            with lock:
                in_flight["n"] -= mine

    monkeypatch.setattr(option_search, "_run_child", child)
    return in_flight


@pytest.mark.usefixtures("quiet_queue")
@pytest.mark.parametrize(("chain", "in_child"), [("evidence_search", False), ("longlist", True)])
@pytest.mark.slow
def test_a_run_whose_worker_is_told_to_stop_goes_back_whole_and_ends_as_one_never_stopped(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    cleanup: list[uuid.UUID],
    chain: str,
    in_child: bool,
) -> None:
    """The longlist is stopped while its option searches (child walks) are in flight."""
    seed = {"evidence_search": _evidence_search, "longlist": _longlist}[chain]
    clean_task = seed(engine)
    cleanup.append(clean_task)
    with monkeypatch.context() as patched:
        drive(engine, clean_task, _runner_backends(), patched)
    expected_rows = _rows(engine, clean_task)
    expected_walks = walk_statuses(engine, clean_task)

    task_id = seed(engine)
    cleanup.append(task_id)
    deadline = time.monotonic() + 300
    with monkeypatch.context() as patched:
        patched.setattr(run_io, "ParkIO", runner_module.NullIO)
        first = _worker(engine)
        children = _children_of(first, patched)
        stopped = _stop_at_boundary(engine, patched, first, in_child=in_child)
        assert first.scan()
        assert stopped.wait(timeout=120), "the stop did not end"
        while children["n"]:
            assert time.monotonic() < deadline, "a child of the stopped worker still runs"
            time.sleep(0.02)
        with engine.connect() as conn:
            handed_back = conn.execute(
                select(capability_run.c.status, capability_run.c.stop_reason).where(
                    capability_run.c.task_id == task_id,
                    capability_run.c.parent_capability_run_id.is_(None),
                )
            ).one()
            gone = conn.execute(
                select(worker.c.worker_id).where(worker.c.worker_id == first.worker_id)
            ).first()
        assert tuple(handed_back) == ("queued", "deploy")
        assert gone is None

        second = _worker(engine)
        try:
            _run_to_end(second, deadline)
        finally:
            second.stop()

    with engine.connect() as conn:
        cut = conn.execute(
            select(runs.c.run_id).where(runs.c.task_id == task_id, runs.c.status == "cut")
        ).all()
        crash_resumes = conn.execute(
            select(capability_run.c.crash_resumes).where(
                capability_run.c.task_id == task_id,
                capability_run.c.parent_capability_run_id.is_(None),
            )
        ).scalar_one()
    # The walk ended the step it was in: nothing was cut, no crash counted.
    assert cut == [] and crash_resumes == 0
    assert "run.interrupted" not in _event_types(engine, task_id)
    assert walk_statuses(engine, task_id) == expected_walks
    assert _rows(engine, task_id) == expected_rows


@pytest.mark.usefixtures("quiet_queue")
@pytest.mark.parametrize("stops_in_step", [1, 4])
@pytest.mark.slow
def test_a_run_given_up_in_its_step_at_a_stop_is_taken_over_from_that_step_and_no_crash_counts(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, cleanup: list[uuid.UUID], stops_in_step: int
) -> None:
    """Each stopped process gives the run up; the next worker takes it at once and repeats the step.

    Stopped more times than the crash-resume limit, the run still ends as it would have.
    """
    task_id = _evidence_search(engine)
    cleanup.append(task_id)
    release = threading.Event()
    entered = threading.Event()
    stopping: set[uuid.UUID] = set()
    stopped: list[Worker] = []
    deadline = time.monotonic() + 300
    with monkeypatch.context() as patched:
        patched.setattr(run_io, "ParkIO", runner_module.NullIO)
        original = getattr(runner_module, "run_harness")  # noqa: B009 - patched below

        def held_in_step(*args: Any, **kwargs: Any) -> Any:
            held = fencing.current()
            if (
                held is not None
                and held.worker_id in stopping
                and kwargs["config"].component == "screen"
            ):
                entered.set()
                release.wait(timeout=120)
            return original(*args, **kwargs)

        patched.setattr(runner_module, "run_harness", held_in_step)
        try:
            for _ in range(stops_in_step):
                first = _worker(engine)
                stopping.add(first.worker_id)
                stopped.append(first)
                entered.clear()
                assert first.scan()
                assert entered.wait(timeout=120)
                assert first.shutdown(step_end_s=0.0) == 1
            second = _worker(engine)
            try:
                _run_to_end(second, deadline)
            finally:
                second.stop()
        finally:
            release.set()
            for first in stopped:
                first.wait_idle(timeout=60)

    with engine.connect() as conn:
        root = conn.execute(
            select(capability_run.c.status, capability_run.c.crash_resumes).where(
                capability_run.c.task_id == task_id,
                capability_run.c.parent_capability_run_id.is_(None),
            )
        ).one()
        cut = conn.execute(
            select(runs.c.run_id).where(runs.c.task_id == task_id, runs.c.status == "cut")
        ).all()
    assert tuple(root) == ("succeeded", 0)
    assert len(cut) == stops_in_step
    assert "run.resumed" in _event_types(engine, task_id)


@pytest.mark.usefixtures("quiet_queue")
def test_a_worker_drains_when_a_newer_release_runs_and_takes_runs_again_after_a_rollback(
    engine: Engine, cleanup: list[uuid.UUID]
) -> None:
    task_id = _evidence_search(engine)
    cleanup.append(task_id)
    gate = threading.Event()
    clock = [1000.0]
    old = Worker(
        engine,
        WorkerConfig(cap=2, ceiling=100, release=1, drain_s=300.0),
        execute=lambda _w, _c: None if gate.wait(timeout=60) else None,
        clock=lambda: clock[0],
        heartbeat_engine=engine,
    )
    old.register()
    newer = uuid.uuid4()
    try:
        assert len(old.scan()) == 1
        with engine.begin() as conn:
            conn.execute(
                insert(worker).values(worker_id=newer, kind="worker", runs_walks=True, release=2)
            )
        old.check_drain()
        assert not old.claims_open
        with engine.connect() as conn:
            assert conn.execute(
                select(worker.c.draining).where(worker.c.worker_id == old.worker_id)
            ).scalar_one()

        def stop_flag() -> object:
            with engine.connect() as conn:
                return conn.execute(
                    select(capability_run.c.stop_reason).where(
                        capability_run.c.task_id == task_id
                    )
                ).scalar_one()

        clock[0] += 299
        old.check_drain()
        assert stop_flag() is None
        clock[0] += 1
        old.check_drain()
        assert stop_flag() == "deploy"

        # A rollback: the newer worker is gone.
        with engine.begin() as conn:
            conn.execute(worker.delete().where(worker.c.worker_id == newer))
        clock[0] += 59
        old.check_drain()
        assert not old.claims_open
        clock[0] += 1
        old.check_drain()
        assert old.claims_open
    finally:
        gate.set()
        old.stop()
        with engine.begin() as conn:
            conn.execute(worker.delete().where(worker.c.worker_id == newer))


def _until(holds: Any, deadline: float, why: str) -> None:
    while not holds():
        assert time.monotonic() < deadline, why
        time.sleep(0.02)


@pytest.mark.usefixtures("quiet_queue")
@pytest.mark.slow
def test_a_stop_while_a_walk_waits_in_its_join_hands_the_run_back_before_the_children_end(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, cleanup: list[uuid.UUID]
) -> None:
    """The longlist waits in its join while one option search is held inside a step."""
    clean_task = _longlist(engine)
    cleanup.append(clean_task)
    with monkeypatch.context() as patched:
        drive(engine, clean_task, _runner_backends(), patched)
    expected_rows = _rows(engine, clean_task)
    expected_walks = walk_statuses(engine, clean_task)

    task_id = _longlist(engine)
    cleanup.append(task_id)
    deadline = time.monotonic() + 300
    held_child: list[uuid.UUID] = []
    child_in_step, release_child, in_join = threading.Event(), threading.Event(), threading.Event()
    harness, join_look = step_harness.run_harness, stops.join_look

    def run_harness(*args: Any, **kwargs: Any) -> Any:
        walk_id = args[0].capability_run_id
        if kwargs["config"].component == "acquire" and not held_child:
            with engine.connect() as conn:
                parent = conn.execute(
                    select(capability_run.c.parent_capability_run_id).where(
                        capability_run.c.capability_run_id == walk_id
                    )
                ).scalar_one()
            if parent is not None:
                held_child.append(walk_id)
                child_in_step.set()
                assert release_child.wait(timeout=120)
        return harness(*args, **kwargs)

    def look(*args: Any, **kwargs: Any) -> Any:
        if child_in_step.is_set():
            in_join.set()
        return join_look(*args, **kwargs)

    def root() -> Any:
        with engine.connect() as conn:
            return conn.execute(
                select(capability_run.c.status, capability_run.c.stop_reason).where(
                    capability_run.c.task_id == task_id,
                    capability_run.c.parent_capability_run_id.is_(None),
                )
            ).one()

    with monkeypatch.context() as patched:
        patched.setattr(run_io, "ParkIO", runner_module.NullIO)
        patched.setattr(runner_module, "run_harness", run_harness)
        patched.setattr(stops, "join_look", look)
        first = _worker(engine)
        children = _children_of(first, patched)
        assert first.scan()
        assert in_join.wait(timeout=120), "the walk never waited in its join"
        stopped = threading.Event()

        def stop() -> None:
            first.shutdown(step_end_s=120.0)
            stopped.set()

        threading.Thread(target=stop, daemon=True).start()
        try:
            _until(lambda: root().status == "queued", deadline, "the run was not handed back")
            # Handed back at the join's next look: the held child is still inside its step.
            assert tuple(root()) == ("queued", "deploy")
            with engine.connect() as conn:
                child_status = conn.execute(
                    select(capability_run.c.status).where(
                        capability_run.c.capability_run_id == held_child[0]
                    )
                ).scalar_one()
            assert child_status == "running" and not release_child.is_set()
        finally:
            release_child.set()
        assert stopped.wait(timeout=120), "the stop did not end"
        _until(lambda: not children["n"], deadline, "a child of the stopped worker still runs")

        second = _worker(engine)
        try:
            _run_to_end(second, deadline)
        finally:
            second.stop()

    assert walk_statuses(engine, task_id) == expected_walks
    assert _rows(engine, task_id) == expected_rows


@pytest.mark.usefixtures("quiet_queue")
def test_a_running_child_walk_whose_run_was_taken_over_is_refused_its_next_write(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, cleanup: list[uuid.UUID]
) -> None:
    """An option search is held inside a step while the run's fence number is raised."""
    task_id = _longlist(engine)
    cleanup.append(task_id)
    held_child: list[uuid.UUID] = []
    ended: dict[str, BaseException | None] = {}
    child_in_step, release_child, child_ended = (threading.Event() for _ in range(3))
    harness, run_child = step_harness.run_harness, option_search._run_child

    def run_harness(*args: Any, **kwargs: Any) -> Any:
        walk_id = args[0].capability_run_id
        if kwargs["config"].component == "acquire" and not held_child:
            with engine.connect() as conn:
                parent = conn.execute(
                    select(capability_run.c.parent_capability_run_id).where(
                        capability_run.c.capability_run_id == walk_id
                    )
                ).scalar_one()
            if parent is not None:
                held_child.append(walk_id)
                child_in_step.set()
                assert release_child.wait(timeout=120)
        return harness(*args, **kwargs)

    def child(*args: Any, **kwargs: Any) -> None:
        try:
            run_child(*args, **kwargs)
        except BaseException as exc:
            ended.setdefault(str(kwargs["capability_run_id"]), exc)
            raise
        finally:
            ended.setdefault(str(kwargs["capability_run_id"]), None)
            if held_child and kwargs["capability_run_id"] == held_child[0]:
                child_ended.set()

    def child_rows() -> tuple[str, list[tuple[Any, ...]], int]:
        walk_id = held_child[0]
        with engine.connect() as conn:
            status = conn.execute(
                select(capability_run.c.status).where(
                    capability_run.c.capability_run_id == walk_id
                )
            ).scalar_one()
            attempts = [
                tuple(row)
                for row in conn.execute(
                    select(runs.c.run_id, runs.c.status, runs.c.ended_at)
                    .where(runs.c.capability_run_id == walk_id)
                    .order_by(runs.c.run_id)
                )
            ]
            written = conn.execute(
                select(event_log.c.event_id).where(
                    event_log.c.run_id.in_(
                        select(runs.c.run_id).where(runs.c.capability_run_id == walk_id)
                    )
                )
            ).all()
        return str(status), attempts, len(written)

    with monkeypatch.context() as patched:
        patched.setattr(run_io, "ParkIO", runner_module.NullIO)
        patched.setattr(runner_module, "run_harness", run_harness)
        patched.setattr(option_search, "_run_child", child)
        first = _worker(engine)
        try:
            assert first.scan()
            assert child_in_step.wait(timeout=120), "no option search reached its step"
            # Another worker takes the run over: the root's fence number moves on.
            with engine.begin() as conn:
                conn.execute(
                    update(capability_run)
                    .where(
                        capability_run.c.task_id == task_id,
                        capability_run.c.parent_capability_run_id.is_(None),
                    )
                    .values(fence=capability_run.c.fence + 1)
                )
            before = child_rows()
            assert before[0] == "running"
            release_child.set()
            assert child_ended.wait(timeout=120), "the held option search never stopped"
            assert isinstance(ended[str(held_child[0])], fencing.FenceLost)
            assert child_rows() == before
        finally:
            release_child.set()
            first.wait_idle(timeout=120)
            first.stop()
