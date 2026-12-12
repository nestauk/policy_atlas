"""A run whose end could not be written is given back, and the stop signal flags runs first.

A worker that stays alive keeps its lease, so a run it could not end would
otherwise stay ``running`` under it for ever. And on the stop signal the held
runs are told to stop before the process waits for its model jobs.
"""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from policy_atlas.api import continuation, run_queue
from policy_atlas.api.app import create_app
from policy_atlas.api.run_queue import cancel_run, execute_claim, queue_run
from policy_atlas.core.schema import capability_run, event_log
from policy_atlas.runtime.capability_registry import latest_approved_plan_row
from policy_atlas.runtime.worker import Worker, WorkerConfig
from tests.api.test_run_queue import _quiet_queue, _row, _task_with_plan
from tests.api.test_streams import _settings
from tests.helpers import delete_task_data, seed_walk

__all__ = ["_quiet_queue"]


def _queued_run(engine: Engine) -> tuple[uuid.UUID, uuid.UUID]:
    task_id = _task_with_plan(engine, f"owner-{uuid.uuid4()}")
    with engine.begin() as conn:
        plan_row = latest_approved_plan_row(conn, task_id)
        assert plan_row is not None
        run_id = queue_run(
            conn,
            task_id=task_id,
            evidence_scope_id=plan_row["evidence_scope_id"],
            plan_row=plan_row,
            started_by="owner-1",
            start_surface="start",
        )
    return task_id, run_id


#: Set by ``_run_once`` after its scan returns: until then the run's thread stays
#: inside ``execute``, so the scan (cap 1) cannot take the run a second time.
_SCAN_DONE = threading.Event()


def _execute_then_wait(worker: Worker, claim: Any) -> None:
    execute_claim(worker, claim, backends=None, run_resume=False)
    assert _SCAN_DONE.wait(30)


def _worker(engine: Engine) -> Worker:
    taker = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=10, streak_s=0.0),
        execute=_execute_then_wait,
        heartbeat_engine=engine,
    )
    taker.register()
    assert taker.heartbeat()
    return taker


@pytest.fixture
def walk_raises_and_its_end_fails_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """The walk raises; the first write that ends the run fails, later ones land."""

    def walk(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("the walk broke")

    original = continuation.end_walk_tree
    calls = {"n": 0}

    def end_walk_tree(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("the end write broke")
        return original(*args, **kwargs)

    monkeypatch.setattr(run_queue, "_walk", walk)
    monkeypatch.setattr(continuation, "end_walk_tree", end_walk_tree)


def _run_once(taker: Worker) -> None:
    _SCAN_DONE.clear()
    try:
        assert len(taker.scan()) == 1
    finally:
        _SCAN_DONE.set()
    taker.wait_idle()


@pytest.mark.usefixtures("walk_raises_and_its_end_fails_once")
def test_a_run_whose_end_write_failed_is_given_back_and_the_next_claim_ends_it(
    engine: Engine,
) -> None:
    task_id, run_id = _queued_run(engine)
    taker = _worker(engine)
    try:
        _run_once(taker)
        row = _row(engine, run_id)
        assert (row["status"], row["claimed_by"]) == ("running", None)
        _run_once(taker)
        assert _row(engine, run_id)["status"] == "interrupted"
    finally:
        taker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_a_run_whose_end_write_fails_every_time_is_given_back_only_up_to_the_resume_limit(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("it broke")

    monkeypatch.setattr(run_queue, "_walk", broken)
    monkeypatch.setattr(continuation, "end_walk_tree", broken)
    task_id, run_id = _queued_run(engine)
    taker = _worker(engine)
    try:
        for _ in range(run_queue.CRASH_RESUME_LIMIT + 1):
            _run_once(taker)
            assert _row(engine, run_id)["claimed_by"] is None
        _run_once(taker)
        row = _row(engine, run_id)
        assert (row["status"], row["claimed_by"]) == ("running", taker.worker_id)
        assert taker.scan() == []
    finally:
        taker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


@pytest.mark.usefixtures("walk_raises_and_its_end_fails_once")
def test_a_cancel_of_a_run_given_back_ends_it_aborted(engine: Engine) -> None:
    task_id, run_id = _queued_run(engine)
    taker = _worker(engine)
    try:
        _run_once(taker)
        with engine.begin() as conn:
            assert (
                cancel_run(engine, conn, task_id=task_id, run_id=run_id, actor="owner-1")
                == "running"
            )
        _run_once(taker)
        assert _row(engine, run_id)["status"] == "aborted"
    finally:
        taker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_on_the_stop_signal_a_held_run_is_flagged_before_the_model_jobs_end(
    engine: Engine, tmp_path: Path
) -> None:
    task_id = _task_with_plan(engine, f"owner-{uuid.uuid4()}")
    flagged_while_job_ran = threading.Event()
    app = create_app(settings=_settings(tmp_path))
    try:
        with TestClient(app):
            held_by = app.state.worker.worker_id
            with engine.begin() as conn:
                walk_id = seed_walk(
                    conn, task_id, capability="evidence_search", status="running"
                ).walk_id
                conn.execute(
                    update(capability_run)
                    .where(capability_run.c.capability_run_id == walk_id)
                    .values(claimed_by=held_by, fence=1)
                )

            def model_job() -> None:
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    with engine.connect() as conn:
                        flag = conn.execute(
                            select(capability_run.c.stop_reason).where(
                                capability_run.c.capability_run_id == walk_id
                            )
                        ).scalar_one()
                    if flag == "deploy":
                        flagged_while_job_ran.set()
                        return
                    time.sleep(0.05)

            app.state.job_executor.submit(model_job)
        assert flagged_while_job_ran.is_set()
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_a_handed_back_run_that_goes_on_from_its_pause_says_it_resumed(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The user stream reads ``run.resumed`` as ``running``; the pause path writes it too."""
    monkeypatch.setattr(continuation, "has_pause_snapshot", lambda *_a, **_k: True)
    monkeypatch.setattr(continuation, "execute_continuation", lambda *_a, **_k: None)
    task_id, run_id = _queued_run(engine)
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.capability_run_id == run_id)
            .values(queue_payload={"v": 1, "resume": True})
        )
    taker = _worker(engine)
    taker.execute = lambda w, c: execute_claim(w, c, backends=None, run_resume=True)
    try:
        _run_once(taker)
        with engine.connect() as conn:
            resumed = conn.execute(
                select(event_log.c.payload)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.event_type == "run.resumed")
            ).scalars().all()
        assert resumed == [{"capability_run_id": str(run_id), "stage": None}]
    finally:
        taker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)
