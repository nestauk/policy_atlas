"""Starts store a ``queued`` run; workers take and run it.

The start answer and the stored row agree; the API process in ``service``
mode runs no walk; a process start touches no run; a run whose worker died is
interrupted (resume off) by the claim, never by a process start.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from sqlalchemy.engine import Engine
from structlog.testing import capture_logs

from policy_atlas.api.routers import runs as runs_router
from policy_atlas.api.run_queue import RunRefused, check_user_capacity, execute_claim, queue_run
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import capability_run, deploy_state, event_log, worker
from policy_atlas.runtime import capability_registry, option_search, runner
from policy_atlas.runtime.process import WalkRuntime, build_worker
from policy_atlas.runtime.worker import Worker, WorkerConfig
from tests.api.org_support import make_task, seeded, tenancy_client
from tests.helpers import (
    a_session_waits_on_a_lock,
    delete_task_data,
    now,
    run_queued,
    seed_run,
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
    with engine.begin() as conn:
        conn.execute(deploy_state.delete())


@pytest.fixture
def stub_walk(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    """A walk that only marks its run succeeded; the ids it walked, in order."""
    walked: list[uuid.UUID] = []

    def walk(engine: Engine, **kwargs: Any) -> SimpleNamespace:
        walked.append(kwargs["capability_run_id"])
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == kwargs["capability_run_id"])
                .values(status="succeeded", ended_at=now())
            )
        return SimpleNamespace(
            follow_on=None, status="succeeded", capability_run_id=kwargs["capability_run_id"]
        )

    monkeypatch.setattr(
        runs_router, "validate_plan", lambda *_a: SimpleNamespace(source_turn_index=None)
    )
    monkeypatch.setattr(option_search, "walk_plan", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "run_plan", walk)
    return walked


def _task_with_plan(engine: Engine, owner: str) -> uuid.UUID:
    from policy_atlas.core.schema import task_plan

    with seeded(engine) as conn:
        task_id = make_task(conn, owner_user_id=owner)
        conn.execute(
            task_plan.insert().values(
                plan_id=uuid.uuid4(),
                task_id=task_id,
                evidence_scope_id=seed_scope(conn, task_id),
                version=1,
                status="approved",
                payload={},
                created_at=now(),
                created_by="user",
                approved_at=now(),
            )
        )
    return task_id


def _row(engine: Engine, walk_id: uuid.UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(capability_run).where(capability_run.c.capability_run_id == walk_id)
        ).mappings().one()


def _app_worker(client: TestClient) -> Worker:
    return cast(Worker, cast(Any, client.app).state.worker)


def _start(client: TestClient, headers: dict[str, str], task_id: uuid.UUID) -> Any:
    return client.post(f"/api/v1/tasks/{task_id}/runs", headers=headers, json={})


def test_a_start_answers_with_the_queued_run_it_stored(
    engine: Engine, tmp_path: Path, stub_walk: list[uuid.UUID]
) -> None:
    with tenancy_client(tmp_path, count=1) as (client, (a,)):
        task_id = _task_with_plan(engine, a.user_id)
        try:
            answer = _start(client, a.headers, task_id)
            assert answer.status_code == 201, answer.text
            body = answer.json()
            walk_id = uuid.UUID(body["capability_run_id"])
            stored = _row(engine, walk_id)
            assert body["status"] == stored["status"] == "queued"
            assert body["started_at"] is not None
            assert body["first_claimed_at"] is None and stored["first_claimed_at"] is None
            assert body["waiting_reason"] is None
            assert (stored["started_by"], stored["start_surface"]) == (a.user_id, "start")
            assert stored["queue_payload"]["v"] == 1
            with engine.connect() as conn:
                queued_events = conn.execute(
                    select(event_log.c.payload)
                    .where(event_log.c.task_id == task_id)
                    .where(event_log.c.event_type == "run.queued")
                ).scalars().all()
            assert queued_events == [{"capability_run_id": str(walk_id), "status": "queued"}]

            run_queued(_app_worker(client), task_id)
            assert stub_walk == [walk_id]
            ran = _row(engine, walk_id)
            assert ran["status"] == "succeeded" and ran["first_claimed_at"] is not None
            assert ran["claimed_by"] == _app_worker(client).worker_id
        finally:
            with engine.begin() as conn:
                delete_task_data(conn, task_id)


def test_a_second_start_for_a_task_is_refused_by_the_database(engine: Engine) -> None:
    """The unique rule, not a read, refuses it: no 500 when two starts race."""
    task_id = _task_with_plan(engine, f"owner-{uuid.uuid4()}")
    try:
        with engine.begin() as conn:
            plan_row = capability_registry.latest_approved_plan_row(conn, task_id)
            scope = seed_scope(conn, task_id)
            queue_run(
                conn,
                task_id=task_id,
                evidence_scope_id=scope,
                plan_row=plan_row,
                started_by="a",
                start_surface="start",
            )
            with pytest.raises(RunRefused) as refused:
                queue_run(
                    conn,
                    task_id=task_id,
                    evidence_scope_id=scope,
                    plan_row=plan_row,
                    started_by="b",
                    start_surface="start",
                )
            assert refused.value.reason == "run_active"
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_a_start_over_the_ceiling_waits_and_says_why(
    engine: Engine, tmp_path: Path, stub_walk: list[uuid.UUID]
) -> None:
    """No start route answers 409 ``capacity``: a start past the ceiling waits."""
    with tenancy_client(tmp_path, count=1) as (client, (a,)):
        live = _app_worker(client).worker_id
        busy = [_task_with_plan(engine, f"other-{uuid.uuid4()}") for _ in range(2)]
        task_id = _task_with_plan(engine, a.user_id)
        try:
            with engine.begin() as conn:
                for other in busy:
                    walk = seed_walk(conn, other, capability="evidence_search", status="running")
                    conn.execute(
                        update(capability_run)
                        .where(capability_run.c.capability_run_id == walk.walk_id)
                        .values(claimed_by=live, fence=1)
                    )
            answer = _start(client, a.headers, task_id)
            assert answer.status_code == 201, answer.text
            assert answer.json()["waiting_reason"] == "ceiling"
            assert _app_worker(client).scan() == []
        finally:
            with engine.begin() as conn:
                for each in (*busy, task_id):
                    delete_task_data(conn, each)


def test_while_deploys_hold_claims_a_waiting_run_says_deploy(
    engine: Engine, tmp_path: Path, stub_walk: list[uuid.UUID]
) -> None:
    with tenancy_client(tmp_path, count=1) as (client, (a,)):
        task_id = _task_with_plan(engine, a.user_id)
        try:
            with engine.begin() as conn:
                conn.execute(deploy_state.insert().values(id=1, no_claims=True))
            answer = _start(client, a.headers, task_id)
            assert answer.json()["waiting_reason"] == "deploy"
            listed = client.get(f"/api/v1/tasks/{task_id}/runs", headers=a.headers)
            assert listed.json()["data"][0]["waiting_reason"] == "deploy"
        finally:
            with engine.begin() as conn:
                delete_task_data(conn, task_id)


def test_in_service_mode_the_api_runs_no_walk_and_a_worker_does(
    engine: Engine, tmp_path: Path, stub_walk: list[uuid.UUID]
) -> None:
    with tenancy_client(tmp_path, count=1, worker_mode="service") as (client, (a,)):
        task_id = _task_with_plan(engine, a.user_id)
        settings = cast(Settings, cast(Any, client.app).state.settings)
        try:
            answer = _start(client, a.headers, task_id)
            walk_id = uuid.UUID(answer.json()["capability_run_id"])
            assert answer.json()["waiting_reason"] == "no_worker"
            # The worker the app's own start-up built takes nothing.
            assert _app_worker(client).scan() == []
            stored = _row(engine, walk_id)
            assert (stored["status"], stored["claimed_by"]) == ("queued", None)
            separate = build_worker(
                WalkRuntime(engine, cast(Any, None), threading.Event()),
                settings,
                kind="worker",
                runs_walks=True,
            )
            separate.register()
            try:
                run_queued(separate, task_id)
            finally:
                separate.stop()
            assert stub_walk == [walk_id]
            assert _row(engine, walk_id)["claimed_by"] == separate.worker_id
        finally:
            with engine.begin() as conn:
                delete_task_data(conn, task_id)


def test_a_process_that_starts_touches_no_run_and_a_queued_run_survives_a_restart(
    engine: Engine, tmp_path: Path, stub_walk: list[uuid.UUID]
) -> None:
    holder = Worker(engine, WorkerConfig(cap=2, ceiling=10), execute=lambda _w, _c: None)
    holder.register()
    owner = f"owner-{uuid.uuid4()}"
    running_task = _task_with_plan(engine, owner)
    try:
        with engine.begin() as conn:
            live = seed_walk(conn, running_task, capability="evidence_search", status="running")
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == live.walk_id)
                .values(claimed_by=holder.worker_id, fence=1)
            )
        with tenancy_client(tmp_path, count=1) as (client, (a,)):
            waiting_task = _task_with_plan(engine, a.user_id)
            walk_id = uuid.UUID(_start(client, a.headers, waiting_task).json()["capability_run_id"])
        # A second process starts on the same database.
        with tenancy_client(tmp_path, count=1):
            assert _row(engine, live.walk_id)["status"] == "running"
            assert _row(engine, walk_id)["status"] == "queued"
        with engine.begin() as conn:
            delete_task_data(conn, waiting_task)
    finally:
        holder.stop()
        with engine.begin() as conn:
            delete_task_data(conn, running_task)


def test_a_refused_start_logs_its_reason(engine: Engine, tmp_path: Path) -> None:
    with tenancy_client(tmp_path, count=1) as (client, (a,)):
        tasks = [_task_with_plan(engine, a.user_id) for _ in range(4)]
        try:
            with engine.begin() as conn:
                for task_id in tasks[:3]:
                    seed_walk(conn, task_id, capability="evidence_search", status="queued")
            with capture_logs() as logs:
                refused = _start(client, a.headers, tasks[3])
            assert refused.json()["error"]["code"] == "user_capacity"
            assert {"event": "run.refused", "reason": "user_capacity"}.items() <= next(
                entry for entry in logs if entry["event"] == "run.refused"
            ).items()
        finally:
            with engine.begin() as conn:
                for task_id in tasks:
                    delete_task_data(conn, task_id)


def _lost_run(engine: Engine) -> tuple[uuid.UUID, uuid.UUID, Worker, list[float]]:
    """A run whose worker's heartbeat is two minutes old, and a worker with a full streak."""
    task_id = _task_with_plan(engine, f"owner-{uuid.uuid4()}")
    dead = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            worker.insert().values(
                worker_id=dead,
                kind="worker",
                runs_walks=True,
                release=0,
                heartbeat_at=text("now() - interval '120 seconds'"),
            )
        )
        walk = seed_walk(conn, task_id, capability="evidence_search", status="running")
        conn.execute(
            update(capability_run)
            .where(capability_run.c.capability_run_id == walk.walk_id)
            .values(claimed_by=dead, fence=1, first_claimed_at=now() - timedelta(minutes=5))
        )
        seed_walk(
            conn, task_id, capability="evidence_search", status="running", parent=walk.walk_id
        )
    clock = [1000.0]
    return task_id, walk.walk_id, Worker(
        engine,
        WorkerConfig(cap=2, ceiling=10),
        execute=lambda _w, _c: None,
        clock=lambda: clock[0],
    ), clock


def test_with_resume_off_a_run_whose_worker_died_is_interrupted_by_the_claim(
    engine: Engine,
) -> None:
    task_id, walk_id, taker, clock = _lost_run(engine)
    taker.execute = lambda w, c: execute_claim(
        w, c, backends=None, run_resume=False
    )
    taker.register()
    try:
        for _ in range(10):
            clock[0] += 10
            assert taker.heartbeat()
        assert len(taker.scan()) == 1
        taker.wait_idle()
        row = _row(engine, walk_id)
        assert (row["status"], row["crash_resumes"], row["fence"]) == ("interrupted", 1, 2)
        # The child walk it left running ends with it.
        with engine.connect() as conn:
            children = conn.execute(
                select(capability_run.c.status).where(
                    capability_run.c.parent_capability_run_id == walk_id
                )
            ).scalars().all()
        assert children == ["interrupted"]
        with engine.connect() as conn:
            assert conn.execute(
                select(event_log.c.event_id)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.event_type == "run.interrupted")
            ).first() is not None
    finally:
        taker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_the_fourth_take_over_after_a_lost_worker_ends_the_run_interrupted_and_says_why(
    engine: Engine,
) -> None:
    task_id, walk_id, taker, clock = _lost_run(engine)
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.capability_run_id == walk_id)
            .values(crash_resumes=3)
        )
    taker.execute = lambda w, c: execute_claim(w, c, backends=None, run_resume=True)
    taker.register()
    try:
        for _ in range(10):
            clock[0] += 10
            assert taker.heartbeat()
        assert len(taker.scan()) == 1
        taker.wait_idle()
        row = _row(engine, walk_id)
        assert (row["status"], row["crash_resumes"]) == ("interrupted", 4)
        with engine.connect() as conn:
            interrupted = conn.execute(
                select(event_log.c.payload)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.event_type == "run.interrupted")
            ).scalars().all()
            children = conn.execute(
                select(capability_run.c.status).where(
                    capability_run.c.parent_capability_run_id == walk_id
                )
            ).scalars().all()
        assert {"capability_run_id": str(walk_id), "reason": "resume_limit"} in interrupted
        assert children == ["interrupted"]
    finally:
        taker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_a_take_over_says_it_resumed_at_the_stage_of_the_attempt_it_cut(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from policy_atlas.api import run_queue
    from policy_atlas.core import events
    from policy_atlas.runtime import option_search

    task_id, walk_id, taker, clock = _lost_run(engine)
    with engine.begin() as conn:
        attempt = seed_run(conn, task_id, capability_run_id=walk_id)
        events.append(
            conn,
            task_id=task_id,
            run_id=attempt,
            event_type="run.started",
            payload={"stage": "screen"},
        )
    # The walk itself does not go on here; with no stored state the next step is the first.
    monkeypatch.setattr(run_queue, "_walk", lambda *_a, **_k: None)
    monkeypatch.setattr(run_queue, "_first_step", lambda *_a: "acquire")
    monkeypatch.setattr(option_search, "take_children_as_found", lambda *_a, **_k: None)
    taker.execute = lambda w, c: execute_claim(w, c, backends=None, run_resume=True)
    taker.register()
    try:
        for _ in range(10):
            clock[0] += 10
            assert taker.heartbeat()
        assert len(taker.scan()) == 1
        taker.wait_idle()
        with engine.connect() as conn:
            resumed = events.read(conn, task_id, event_types=["run.resumed"])
        assert [entry["payload"]["stage"] for entry in resumed] == ["screen"]
    finally:
        taker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_with_resume_on_a_run_with_a_pause_snapshot_carries_on(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from policy_atlas.api import continuation

    task_id, walk_id, taker, clock = _lost_run(engine)
    carried: list[uuid.UUID] = []
    monkeypatch.setattr(continuation, "has_pause_snapshot", lambda *_a, **_k: True)
    monkeypatch.setattr(
        continuation,
        "execute_continuation",
        lambda _e, *, capability_run_id, **_k: carried.append(capability_run_id),
    )
    taker.execute = lambda w, c: execute_claim(
        w, c, backends=None, run_resume=True
    )
    taker.register()
    try:
        for _ in range(10):
            clock[0] += 10
            assert taker.heartbeat()
        taker.scan()
        taker.wait_idle()
        assert carried == [walk_id]
        assert _row(engine, walk_id)["status"] == "running"
    finally:
        taker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


@pytest.mark.slow
def test_nothing_updates_a_run_row_between_its_claim_and_its_end(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real stub walk: the row at the end is the one the claim wrote, apart from two writes.

    The walk's stored state (``run_state``) changes only inside the walk's own
    fenced transactions (its step ends); a waiting Theory of change check may be
    added to the run's payload (``queue_payload``). No other column changes, and
    no renewal touches the row: the lease is the worker's own heartbeat row.
    """
    from policy_atlas.api import toc_start
    from policy_atlas.runtime import fencing
    from tests.runtime.test_runner import _base_plan, _runner_backends, _seed_task
    from tests.runtime.test_steering import _insert_plan_row

    task_id, scope_id = _seed_task(engine)
    plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=_base_plan())
    with engine.begin() as conn:
        walk_id = queue_run(
            conn,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan_row={"plan_id": plan_id, "version": 1},
            started_by="user-1",
            start_surface="start",
        )
    versions: list[str] = []
    #: The claim's stored state and every one a fenced transaction of the walk wrote.
    fenced_states: list[str] = []
    #: The stored state outside any fenced transaction, read at each fence check and at the end.
    states_between: list[str] = []
    state_sql = text(
        "SELECT run_state::text FROM capability_run WHERE capability_run_id = :id"
    )

    def row_version() -> str:
        with engine.connect() as conn:
            return str(
                conn.execute(
                    text(
                        "SELECT (to_jsonb(r) - 'run_state' - 'queue_payload' || jsonb_build_object("
                        "'queue_payload', r.queue_payload - :held))::text "
                        "FROM capability_run r WHERE capability_run_id = :id"
                    ),
                    {"id": walk_id, "held": toc_start.PENDING_CHECKS_KEY},
                ).scalar_one()
            )

    def committed_state() -> str:
        with engine.connect() as conn:
            return str(conn.execute(state_sql, {"id": walk_id}).scalar_one())

    check = fencing.check

    def check_noting_state(conn: Any, fence: Any = None) -> None:
        before = committed_state()
        written = str(conn.execute(state_sql, {"id": walk_id}).scalar_one())
        states_between.append(before)
        if written != before:
            fenced_states.append(written)
        check(conn, fence)

    monkeypatch.setattr(fencing, "check", check_noting_state)
    finish = runner._finish_run

    held: list[list[str]] = []

    def finish_after_reading(*args: Any, **kwargs: Any) -> Any:
        versions.append(row_version())
        states_between.append(committed_state())
        with engine.begin() as conn:
            held.extend(entry["links"] for entry in toc_start._pending(conn, walk_id))
            # The stub walk is no draft, so the waiting check is not started at its end.
            toc_start.clear_queue(conn, task_id)
        return finish(*args, **kwargs)

    monkeypatch.setattr(runner, "_finish_run", finish_after_reading)

    def read_then_walk(taker: Worker, claim: Any) -> None:
        versions.append(row_version())
        fenced_states.append(committed_state())
        with engine.begin() as conn:
            toc_start.queue_check(
                conn,
                task_id=task_id,
                walk_id=walk_id,
                link_ids=["link-1"],
                mode="links",
                studies=None,
                user_id="user-1",
            )
        execute_claim(taker, claim, backends=_runner_backends(), run_resume=False)
    # Walk past every check-in, so the run reaches its end.
    from policy_atlas.api import run_io

    monkeypatch.setattr(run_io, "ParkIO", runner.NullIO)
    taker = Worker(
        engine,
        WorkerConfig(cap=2, ceiling=100),
        execute=read_then_walk,
        heartbeat_engine=engine,
    )
    taker.register()
    try:
        run_queued(taker, task_id)
        assert _row(engine, walk_id)["status"] == "succeeded"
        assert len(versions) == 2 and versions[0] == versions[1]
        assert len(set(fenced_states)) > 1, "the stub walk's step ends store its state"
        assert set(states_between) <= set(fenced_states)
        assert held == [["link-1"]]
    finally:
        taker.stop()
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_a_persons_child_walks_do_not_count_toward_their_run_limit(engine: Engine) -> None:
    """A run's child walks run inside it: only top-level runs count toward the limit."""
    owner = f"owner-{uuid.uuid4()}"
    with seeded(engine) as conn:
        busy = make_task(conn, owner_user_id=owner)
        parent = seed_walk(conn, busy, capability="options_scoping", status="running").walk_id
        for _ in range(4):
            seed_walk(conn, busy, capability="evidence_search", status="running", parent=parent)
        second = make_task(conn, owner_user_id=owner)
    try:
        with engine.begin() as conn:
            check_user_capacity(conn, owner_user_id=owner, cap=2)
            seed_walk(conn, second, capability="evidence_search", status="queued")
        with engine.begin() as conn, pytest.raises(RunRefused) as refused:
            check_user_capacity(conn, owner_user_id=owner, cap=2)
        assert refused.value.reason == "user_capacity"
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, busy)
            delete_task_data(conn, second)


def test_two_starts_by_one_person_one_place_below_their_limit_admit_exactly_one(
    engine: Engine,
) -> None:
    """The count and the insert share one transaction: the second start waits, then counts."""
    owner = f"owner-{uuid.uuid4()}"
    with seeded(engine) as conn:
        busy = make_task(conn, owner_user_id=owner)
        seed_walk(conn, busy, capability="evidence_search", status="running")
        first_task, second_task = (make_task(conn, owner_user_id=owner) for _ in range(2))
    outcome: dict[str, str] = {}

    def second_start() -> None:
        with engine.begin() as conn:
            try:
                check_user_capacity(conn, owner_user_id=owner, cap=2)
            except RunRefused as refused:
                outcome["second"] = refused.reason
                return
            seed_walk(conn, second_task, capability="evidence_search", status="queued")
            outcome["second"] = "accepted"

    try:
        with engine.connect() as first, first.begin():
            check_user_capacity(first, owner_user_id=owner, cap=2)
            seed_walk(first, first_task, capability="evidence_search", status="queued")
            racer = threading.Thread(target=second_start, daemon=True)
            racer.start()
            deadline = time.monotonic() + 30
            while not a_session_waits_on_a_lock(engine):
                assert time.monotonic() < deadline, "the second start never waited"
                time.sleep(0.02)
            assert "second" not in outcome
        racer.join(timeout=30)
        assert outcome == {"second": "user_capacity"}
        with engine.connect() as conn:
            held = conn.execute(
                select(capability_run.c.task_id).where(
                    capability_run.c.task_id.in_((busy, first_task, second_task)),
                    capability_run.c.status.in_(("queued", "running")),
                )
            ).scalars().all()
        assert sorted(map(str, held)) == sorted(map(str, (busy, first_task)))
    finally:
        with engine.begin() as conn:
            for each in (busy, first_task, second_task):
                delete_task_data(conn, each)
