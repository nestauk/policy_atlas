"""Cancelling a run, and the one stop flag every stop is built on."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.engine import Engine

from policy_atlas.api.run_end import end_run
from policy_atlas.api.run_queue import (
    CRASH_RESUME_LIMIT,
    cancel_run,
    end_cancelled,
    execute_claim,
    queue_run,
)
from policy_atlas.core.liveness import tick_hub
from policy_atlas.core.schema import (
    capability_run,
    deploy_state,
    event_log,
    runs,
    task_plan,
    worker,
)
from policy_atlas.ops.takeover import take_over
from policy_atlas.runtime import option_search, runner, stops
from policy_atlas.runtime.worker import Worker, WorkerConfig
from tests.api.org_support import make_task, seeded, tenancy_client
from tests.helpers import (
    an_event_insert_waits,
    delete_task_data,
    now,
    run_queued,
    seed_scope,
    seed_walk,
)


@pytest.fixture(autouse=True)
def _quiet_queue(engine: Engine) -> Iterator[None]:
    """Other tests' waiting runs and worker rows set aside; claims open."""
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.status.in_(("queued", "running")))
            .values(status="interrupted", ended_at=now())
        )
        conn.execute(worker.delete())
        conn.execute(deploy_state.delete())
    yield


def _row(engine: Engine, walk_id: uuid.UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(capability_run).where(capability_run.c.capability_run_id == walk_id)
        ).mappings().one()


def _plan_status(engine: Engine, task_id: uuid.UUID) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(task_plan.c.status).where(task_plan.c.task_id == task_id)).scalars()
        )


def _finished(engine: Engine, task_id: uuid.UUID, walk_id: uuid.UUID) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(event_log.c.payload)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.event_type == "run.finished")
                .where(event_log.c.payload["capability_run_id"].astext == str(walk_id))
            ).scalars()
        )


def _owned_task_with_queued_run(engine: Engine, owner: str) -> tuple[uuid.UUID, uuid.UUID]:
    with seeded(engine) as conn:
        task_id = make_task(conn, owner_user_id=owner)
        scope_id = seed_scope(conn, task_id)
        plan_id = uuid.uuid4()
        conn.execute(
            task_plan.insert().values(
                plan_id=plan_id, task_id=task_id, evidence_scope_id=scope_id, version=1,
                status="approved", payload={}, created_at=now(), created_by="user",
                approved_at=now(),
            )
        )
        walk_id = queue_run(
            conn, task_id=task_id, evidence_scope_id=scope_id,
            plan_row={"plan_id": plan_id, "version": 1}, started_by=owner, start_surface="start",
        )
    return task_id, walk_id


# --- the route -------------------------------------------------------------------


def test_a_queued_run_is_cancelled_at_once_and_a_second_cancel_answers_the_same(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path, count=1) as (client, (a,)):
        task_id, walk_id = _owned_task_with_queued_run(engine, a.user_id)
        try:
            url = f"/api/v1/tasks/{task_id}/runs/{walk_id}/cancel"
            first = client.post(url, headers=a.headers)
            assert first.status_code == 202, first.text
            assert first.json()["status"] == "aborted" == _row(engine, walk_id)["status"]
            assert _finished(engine, task_id, walk_id) == [
                {"capability_run_id": str(walk_id), "status": "aborted"}
            ]
            # The plan goes where a check-in's abort puts it.
            assert _plan_status(engine, task_id) == ["abandoned"]
            again = client.post(url, headers=a.headers)
            assert again.status_code == 202 and again.json()["status"] == "aborted"
            assert len(_finished(engine, task_id, walk_id)) == 1
        finally:
            with engine.begin() as conn:
                delete_task_data(conn, task_id)


def test_a_child_walks_id_is_not_a_run(engine: Engine, tmp_path: Path) -> None:
    with tenancy_client(tmp_path, count=1) as (client, (a,)):
        task_id, walk_id = _owned_task_with_queued_run(engine, a.user_id)
        try:
            with engine.begin() as conn:
                child = seed_walk(conn, task_id, status="running", parent=walk_id).walk_id
            answer = client.post(
                f"/api/v1/tasks/{task_id}/runs/{child}/cancel", headers=a.headers
            )
            assert answer.status_code == 404
            assert _row(engine, child)["stop_reason"] is None
        finally:
            with engine.begin() as conn:
                conn.execute(
                    update(capability_run)
                    .where(capability_run.c.task_id == task_id)
                    .values(status="interrupted", ended_at=now())
                )
                delete_task_data(conn, task_id)


def test_a_paused_run_is_cancelled_at_once_as_a_check_in_abort_ends_it(engine: Engine) -> None:
    from tests.api.test_continuation_protocol import _park_walk
    from tests.runtime.test_runner import _cleanup

    task_id, _scope, walk_id, _check_in = _park_walk(engine)
    try:
        with engine.begin() as conn:
            assert cancel_run(engine, conn, task_id=task_id, run_id=walk_id, actor="u") == "paused"
        assert _row(engine, walk_id)["status"] == "aborted"
        assert _plan_status(engine, task_id) == ["abandoned"]
        with engine.connect() as conn:
            decisions = conn.execute(
                select(event_log.c.payload["response"].astext)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.event_type == "steering.decision")
            ).scalars().all()
        assert decisions[-1] == "abort"
    finally:
        _cleanup(engine, task_id)


# --- a running run: its step end, a join, its children -------------------------------


def _running_walk(engine: Engine, monkeypatch: pytest.MonkeyPatch, after_first_step: Any) -> Any:
    """A real stub walk, run by a worker; ``after_first_step(task_id, walk_id)`` runs once."""
    from policy_atlas.api import run_io
    from tests.runtime.test_runner import _base_plan, _runner_backends, _seed_task
    from tests.runtime.test_steering import _insert_plan_row

    task_id, scope_id = _seed_task(engine)
    plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=_base_plan())
    with engine.begin() as conn:
        walk_id = queue_run(
            conn, task_id=task_id, evidence_scope_id=scope_id,
            plan_row={"plan_id": plan_id, "version": 1}, started_by="u", start_surface="start",
        )
        child = seed_walk(conn, task_id, status="running", parent=walk_id).walk_id
    attempt = runner._run_step_attempt
    done: list[str] = []

    def step_then_stop(engine_: Engine, **kwargs: Any) -> Any:
        outcome = attempt(engine_, **kwargs)
        done.append(kwargs["step"].component)
        if len(done) == 1:
            after_first_step(task_id, walk_id)
        return outcome

    monkeypatch.setattr(runner, "_run_step_attempt", step_then_stop)
    monkeypatch.setattr(run_io, "ParkIO", runner.NullIO)
    taker = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=100),
        execute=lambda w, c: execute_claim(w, c, backends=_runner_backends(), run_resume=False),
        heartbeat_engine=engine,
    )
    taker.register()
    try:
        run_queued(taker, task_id)
    finally:
        taker.stop()
    with engine.connect() as conn:
        steps = conn.execute(
            select(runs.c.run_id).where(runs.c.capability_run_id == walk_id)
        ).scalars().all()
    return task_id, walk_id, child, done, len(steps)


def _cancel(engine: Engine, task_id: uuid.UUID, walk_id: uuid.UUID) -> None:
    with engine.begin() as conn:
        cancel_run(engine, conn, task_id=task_id, run_id=walk_id, actor="u")


def _deploy_stop(engine: Engine, walk_id: uuid.UUID) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.capability_run_id == walk_id)
            .values(stop_reason="deploy")
        )


def _end_children(engine: Engine, task_id: uuid.UUID) -> None:
    from tests.runtime.test_runner import _cleanup

    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.task_id == task_id)
            .where(capability_run.c.status.in_(("queued", "running", "paused")))
            .values(status="interrupted", ended_at=now())
        )
    _cleanup(engine, task_id)


def test_a_running_run_cancelled_ends_aborted_at_its_step_end_and_its_children_get_the_flag(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, walk_id, child, done, attempts = _running_walk(
        engine, monkeypatch, lambda task_id, walk_id: _cancel(engine, task_id, walk_id)
    )
    try:
        assert len(done) == 1 and attempts == 1
        assert _row(engine, walk_id)["status"] == "aborted"
        assert _finished(engine, task_id, walk_id) == [
            {"capability_run_id": str(walk_id), "status": "aborted"}
        ]
        assert _row(engine, child)["stop_reason"] == "cancel"
        assert _plan_status(engine, task_id) == ["abandoned"]
    finally:
        _end_children(engine, task_id)


def test_with_a_deploy_stop_and_a_cancel_both_set_the_run_ends_aborted(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def both(task_id: uuid.UUID, walk_id: uuid.UUID) -> None:
        _deploy_stop(engine, walk_id)
        _cancel(engine, task_id, walk_id)

    task_id, walk_id, _child, done, _ = _running_walk(engine, monkeypatch, both)
    try:
        assert len(done) == 1
        assert _row(engine, walk_id)["status"] == "aborted"
    finally:
        _end_children(engine, task_id)


def test_a_deploy_stop_ends_the_run_at_its_step_end_interrupted_with_resume_off(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, walk_id, child, done, _ = _running_walk(
        engine, monkeypatch, lambda _task_id, walk_id: _deploy_stop(engine, walk_id)
    )
    try:
        assert len(done) == 1
        assert _row(engine, walk_id)["status"] == "interrupted"
        assert _row(engine, child)["status"] == "interrupted"
        # The plan stays: a deploy is no one's decision.
        assert _plan_status(engine, task_id) == ["approved"]
    finally:
        _end_children(engine, task_id)


def test_a_join_ends_at_once_when_its_run_is_cancelled(engine: Engine) -> None:
    task_id, walk_id = _owned_task_with_queued_run(engine, f"owner-{uuid.uuid4()}")
    try:
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == walk_id)
                .values(status="running")
            )
            children = [
                seed_walk(conn, task_id, status=status, parent=walk_id).walk_id
                for status in ("queued", "running")
            ]
        _cancel(engine, task_id, walk_id)
        started = time.monotonic()
        with pytest.raises(stops.WalkStopped) as stopped:
            option_search.join_option_searches(
                engine, task_id=task_id, parent_id=walk_id, child_ids=children, timeout=600
            )
        assert stopped.value.reason == "cancel"
        assert time.monotonic() - started < 5
        assert [_row(engine, child)["stop_reason"] for child in children] == ["cancel", "cancel"]
    finally:
        _end_children(engine, task_id)


# --- before a claim; no follow-on --------------------------------------------------


def test_a_cancelled_run_whose_worker_died_is_ended_at_the_next_claim_not_run(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    walked: list[uuid.UUID] = []
    monkeypatch.setattr(runner, "run_plan", lambda _e, **kw: walked.append(kw["capability_run_id"]))
    task_id, walk_id = _owned_task_with_queued_run(engine, f"owner-{uuid.uuid4()}")
    dead = uuid.uuid4()
    try:
        with engine.begin() as conn:
            conn.execute(
                worker.insert().values(
                    worker_id=dead, kind="worker", runs_walks=True, release=0,
                    heartbeat_at=text("now() - interval '120 seconds'"),
                )
            )
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == walk_id)
                .values(status="running", claimed_by=dead, fence=1, stop_reason="cancel")
            )
        clock = [1000.0]
        taker = Worker(
            engine,
            WorkerConfig(cap=1, ceiling=100),
            execute=lambda w, c: execute_claim(w, c, backends=None, run_resume=True),
            clock=lambda: clock[0],
            heartbeat_engine=engine,
        )
        taker.register()
        try:
            for _ in range(10):
                clock[0] += 10
                assert taker.heartbeat()
            assert len(taker.scan()) == 1
            taker.wait_idle()
        finally:
            taker.stop()
        assert walked == []
        assert _row(engine, walk_id)["status"] == "aborted"
        assert _finished(engine, task_id, walk_id) == [
            {"capability_run_id": str(walk_id), "status": "aborted"}
        ]
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_a_cancelled_run_starts_no_follow_on_and_an_unattended_plan_stays(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Theory of change draft cancelled while it runs: no check follows it."""
    from tests.theory_of_change.test_walks import seed_toc

    def cancelled_walk(engine_: Engine, **kwargs: Any) -> Any:
        _cancel(engine_, kwargs["task_id"], kwargs["capability_run_id"])
        return runner._finish_run(
            engine_, [], [], status="aborted",
            capability_run_id=kwargs["capability_run_id"], task_id=kwargs["task_id"],
        )

    monkeypatch.setattr(runner, "run_plan", cancelled_walk)
    task_id, plan_row = seed_toc(engine)
    try:
        with engine.begin() as conn:
            walk_id = queue_run(
                conn, task_id=task_id, evidence_scope_id=plan_row["evidence_scope_id"],
                plan_row=plan_row, started_by="u", start_surface="start",
            )
        taker = Worker(
            engine,
            WorkerConfig(cap=1, ceiling=100),
            execute=lambda w, c: execute_claim(w, c, backends=None, run_resume=False),
            heartbeat_engine=engine,
        )
        taker.register()
        try:
            run_queued(taker, task_id)
        finally:
            taker.stop()
        with engine.connect() as conn:
            rows = conn.execute(
                select(capability_run.c.capability_run_id, capability_run.c.status).where(
                    capability_run.c.task_id == task_id
                )
            ).all()
        assert [tuple(row) for row in rows] == [(walk_id, "aborted")]
        assert _plan_status(engine, task_id) == ["approved"]
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_a_run_a_deploy_hands_back_waits_again_and_the_claim_clears_its_flag(
    engine: Engine,
) -> None:
    """Resume on: the run goes back to ``queued``; the next claim clears ``deploy`` and
    raises the fence, and does not count a crash resume."""
    from policy_atlas.api.run_queue import release_for_deploy
    from policy_atlas.runtime import fencing

    task_id, walk_id = _owned_task_with_queued_run(engine, f"owner-{uuid.uuid4()}")
    holders = [
        Worker(engine, WorkerConfig(cap=1, ceiling=100), execute=lambda _w, _c: None,
               heartbeat_engine=engine)
        for _ in range(2)
    ]
    for each in holders:
        each.register()
    try:
        claim = holders[0].claim()
        assert claim is not None and claim.capability_run_id == walk_id
        _deploy_stop(engine, walk_id)
        with fencing.holding(claim.held):
            release_for_deploy(engine, claim, run_resume=True)
        handed_back = _row(engine, walk_id)
        assert (handed_back["status"], handed_back["stop_reason"]) == ("queued", "deploy")
        assert handed_back["queue_payload"]["resume"] is True

        again = holders[1].claim()
        assert again is not None and again.capability_run_id == walk_id
        assert again.stop_reason is None and again.queue_payload["resume"] is True
        taken = _row(engine, walk_id)
        assert (taken["status"], taken["stop_reason"]) == ("running", None)
        assert (taken["fence"], taken["crash_resumes"]) == (claim.fence + 1, 0)
        assert taken["claimed_by"] == holders[1].worker_id
    finally:
        for each in holders:
            each.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_a_walk_s_event_written_while_its_run_is_handed_back_lands_and_the_run_goes_back(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child step writes its event just as the hand-back holds the task row: neither fails.

    The hand-back locks the task row, then appends ``run.queued``. The child's
    event, written in between, takes the next event number first; the
    hand-back's append must then retry the number, not lock the child out.
    """
    from policy_atlas.api import run_queue
    from policy_atlas.core import events
    from policy_atlas.runtime import fencing

    task_id, walk_id = _owned_task_with_queued_run(engine, f"owner-{uuid.uuid4()}")
    holder = Worker(engine, WorkerConfig(cap=1, ceiling=100), execute=lambda _w, _c: None,
                    heartbeat_engine=engine)
    holder.register()
    locked, child_in = threading.Event(), threading.Event()
    child_errors: list[BaseException] = []
    original = events.append

    def append(conn: Any, **kwargs: Any) -> Any:
        if kwargs["event_type"] == "run.queued":
            locked.set()  # the task row is locked by now
            assert child_in.wait(timeout=60)
        return original(conn, **kwargs)

    monkeypatch.setattr(events, "append", append)
    try:
        claim = holder.claim()
        assert claim is not None and claim.capability_run_id == walk_id
        held = claim.held

        def child_step() -> None:
            assert locked.wait(timeout=60)
            try:
                with fencing.holding(held), fencing.fenced_begin(engine) as conn:
                    original(conn, task_id=task_id, run_id=None,
                             event_type="component.started", payload={})
            except BaseException as exc:  # noqa: BLE001 - recorded for the assertion
                child_errors.append(exc)

        _deploy_stop(engine, walk_id)
        child = threading.Thread(target=child_step)
        child.start()
        back = threading.Thread(
            target=lambda: run_queue.release_for_deploy(engine, claim, run_resume=True)
        )
        back.start()
        assert locked.wait(timeout=60)
        # The child's write has ended, or waits on a lock inside its insert.
        deadline = time.monotonic() + 60
        while child.is_alive() and not an_event_insert_waits(engine):
            assert time.monotonic() < deadline, "the child's write neither ended nor waited"
            time.sleep(0.01)
        child_in.set()
        child.join(timeout=60)
        back.join(timeout=60)
        assert child_errors == []
        assert _row(engine, walk_id)["status"] == "queued"
        with engine.connect() as conn:
            written = set(
                conn.execute(
                    select(event_log.c.event_type).where(event_log.c.task_id == task_id)
                ).scalars()
            )
        assert {"component.started", "run.queued"} <= written
    finally:
        child_in.set()
        holder.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


# --- what the run reads say --------------------------------------------------------


def test_a_run_cancelled_while_it_runs_reads_stop_requested_then_cancelled_once_ended(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path, count=1) as (client, (a,)):
        task_id, walk_id = _owned_task_with_queued_run(engine, a.user_id)
        try:
            with engine.begin() as conn:
                conn.execute(
                    update(capability_run)
                    .where(capability_run.c.capability_run_id == walk_id)
                    .values(status="running")
                )
            url = f"/api/v1/tasks/{task_id}/runs/{walk_id}"
            assert client.post(f"{url}/cancel", headers=a.headers).status_code == 202
            running = client.get(url, headers=a.headers).json()
            assert (running["stop_requested"], running["end_reason"]) == (True, None)
            with engine.begin() as conn:
                end_cancelled(conn, task_id=task_id, run_id=walk_id)
            ended = client.get(url, headers=a.headers).json()
            assert (ended["status"], ended["stop_requested"], ended["end_reason"]) == (
                "aborted",
                False,
                "cancelled",
            )
        finally:
            with engine.begin() as conn:
                delete_task_data(conn, task_id)


def test_a_run_past_the_resume_limit_reads_resumes_exhausted(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path, count=1) as (client, (a,)):
        task_id, walk_id = _owned_task_with_queued_run(engine, a.user_id)
        try:
            with engine.begin() as conn:
                conn.execute(
                    update(capability_run)
                    .where(capability_run.c.capability_run_id == walk_id)
                    .values(status="interrupted", ended_at=now(), crash_resumes=4)
                )
            run = client.get(f"/api/v1/tasks/{task_id}/runs/{walk_id}", headers=a.headers)
            assert run.json()["end_reason"] == "resumes_exhausted"
            task = client.get(f"/api/v1/tasks/{task_id}", headers=a.headers).json()
            assert task["latest_run"]["end_reason"] == "resumes_exhausted"
        finally:
            with engine.begin() as conn:
                delete_task_data(conn, task_id)


# --- every way a run ends ---------------------------------------------------------


def _take_lost_run(engine: Engine, walk_id: uuid.UUID, *, run_resume: bool, **values: Any) -> None:
    """Mark the run as held by a dead worker, then let a live worker take it."""
    dead = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            worker.insert().values(
                worker_id=dead, kind="worker", runs_walks=True, release=0,
                heartbeat_at=text("now() - interval '120 seconds'"),
            )
        )
        conn.execute(
            update(capability_run)
            .where(capability_run.c.capability_run_id == walk_id)
            .values(status="running", claimed_by=dead, fence=1, **values)
        )
    clock = [1000.0]
    taker = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=100),
        execute=lambda w, c: execute_claim(w, c, backends=None, run_resume=run_resume),
        clock=lambda: clock[0],
        heartbeat_engine=engine,
    )
    taker.register()
    try:
        for _ in range(10):
            clock[0] += 10
            assert taker.heartbeat()
        assert len(taker.scan()) == 1
        taker.wait_idle()
    finally:
        taker.stop()


def _cancel_queued(engine: Engine, task_id: uuid.UUID, walk_id: uuid.UUID) -> None:
    with engine.begin() as conn:
        cancel_run(engine, conn, task_id=task_id, run_id=walk_id, actor="test")


def _lose_worker(engine: Engine, task_id: uuid.UUID, walk_id: uuid.UUID) -> None:
    del task_id
    _take_lost_run(engine, walk_id, run_resume=False)


def _pass_resume_limit(engine: Engine, task_id: uuid.UUID, walk_id: uuid.UUID) -> None:
    del task_id
    _take_lost_run(engine, walk_id, run_resume=True, crash_resumes=CRASH_RESUME_LIMIT + 1)


def _take_over(engine: Engine, task_id: uuid.UUID, walk_id: uuid.UUID) -> None:
    del task_id
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.capability_run_id == walk_id)
            .values(status="running")
        )
    take_over(engine)


@pytest.mark.parametrize(
    ("end", "status"),
    [
        (_cancel_queued, "aborted"),
        (_lose_worker, "interrupted"),
        (_pass_resume_limit, "interrupted"),
        (_take_over, "interrupted"),
    ],
)
def test_a_run_that_ends_without_finishing_ends_its_live_progress_at_once(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, end: Any, status: str
) -> None:
    monkeypatch.setattr(runner, "run_plan", lambda _e, **_kw: None)
    task_id, walk_id = _owned_task_with_queued_run(engine, f"owner-{uuid.uuid4()}")
    ended: list[tuple[uuid.UUID, uuid.UUID]] = []
    end_live_progress = tick_hub.end_run

    def record(task: uuid.UUID, run: uuid.UUID) -> None:
        ended.append((task, run))
        end_live_progress(task, run)

    monkeypatch.setattr(tick_hub, "end_run", record)
    tick_hub.begin_run(task_id, walk_id)
    try:
        end(engine, task_id, walk_id)
        assert _row(engine, walk_id)["status"] == status
        assert ended == [(task_id, walk_id)]
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_two_enders_at_once_end_a_run_once(engine: Engine) -> None:
    task_id, walk_id = _owned_task_with_queued_run(engine, f"owner-{uuid.uuid4()}")
    both_ready = threading.Barrier(2, timeout=10)
    results: list[bool] = []
    errors: list[BaseException] = []

    def ender(status: str) -> None:
        try:
            with engine.begin() as conn:
                both_ready.wait()
                results.append(
                    end_run(conn, task_id=task_id, walk_id=walk_id, status=status)
                )
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    try:
        threads = [
            threading.Thread(target=ender, args=(status,)) for status in ("aborted", "interrupted")
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        assert errors == []
        assert sorted(results) == [False, True]
        with engine.connect() as conn:
            ends = conn.execute(
                select(event_log.c.event_type)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.event_type.in_(("run.finished", "run.interrupted")))
            ).all()
        assert len(ends) == 1
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)
