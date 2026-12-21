"""The worker: heartbeat, lease, claim, ceiling and fencing, driven by hand.

Apart from the notice listener's test, no test waits on real time: a lease
runs out because a test sets ``heartbeat_at`` in the past, and a worker's own
clock is a list the test moves. A dead worker is a worker object that stops renewing.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

from policy_atlas.api.settings import load_worker_settings
from policy_atlas.api.streams import ACCESS_CHANNEL
from policy_atlas.core import events, tracing
from policy_atlas.core.schema import capability_run, deploy_state, event_log, runs, worker
from policy_atlas.runtime import fencing
from policy_atlas.runtime.worker import Claim, Worker, WorkerConfig
from tests.api.org_support import make_task
from tests.helpers import delete_task_data, now, seed_walk


class Clock:
    """A monotonic clock the test moves by hand."""

    def __init__(self, start: float = 1000.0) -> None:
        self.at = start

    def __call__(self) -> float:
        return self.at


@pytest.fixture
def quiet_queue(engine: Engine) -> Iterator[list[uuid.UUID]]:
    """An empty queue: other tests' waiting runs set aside, no worker rows, claims open.

    Yields the task ids the test creates, for cleanup.
    """
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.status.in_(("queued", "running")))
            .values(status="interrupted", ended_at=now())
        )
        conn.execute(worker.delete())
        conn.execute(deploy_state.delete())
    created: list[uuid.UUID] = []
    yield created
    with engine.begin() as conn:
        for task_id in created:
            delete_task_data(conn, task_id)
        conn.execute(worker.delete())
        conn.execute(deploy_state.delete())


def _queue(
    engine: Engine,
    created: list[uuid.UUID],
    *,
    status: str = "queued",
    payload: dict[str, Any] | None = None,
    started_at: Any = None,
) -> uuid.UUID:
    with engine.begin() as conn:
        task_id = make_task(conn, owner_user_id=f"owner-{uuid.uuid4()}")
        created.append(task_id)
        walk = seed_walk(
            conn, task_id, capability="evidence_search", status=status, started_at=started_at
        )
        if payload is not None:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == walk.walk_id)
                .values(queue_payload=payload)
            )
    return walk.walk_id


def _worker(
    engine: Engine,
    *,
    cap: int = 4,
    ceiling: int = 100,
    clock: Clock | None = None,
    heartbeat_engine: Any = None,
) -> Worker:
    made = Worker(
        engine,
        WorkerConfig(cap=cap, ceiling=ceiling),
        execute=lambda _w, _c: None,
        clock=clock or Clock(),
        heartbeat_engine=heartbeat_engine or engine,
    )
    made.register()
    return made


def _row(engine: Engine, walk_id: uuid.UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(capability_run).where(capability_run.c.capability_run_id == walk_id)
        ).mappings().one()


def _age_heartbeat(engine: Engine, worker_id: uuid.UUID, seconds: float) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(worker)
            .where(worker.c.worker_id == worker_id)
            .values(heartbeat_at=text(f"now() - interval '{seconds} seconds'"))
        )


def _streak(made: Worker, clock: Clock) -> None:
    """Give ``made`` 90 s of unbroken heartbeats on its own clock."""
    for _ in range(10):
        clock.at += 10
        assert made.heartbeat()


def test_a_worker_registers_a_row_and_its_heartbeat_uses_the_database_clock(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    made = _worker(engine)
    _age_heartbeat(engine, made.worker_id, 500)
    assert made.heartbeat()
    with engine.connect() as conn:
        age = conn.execute(
            text(
                "SELECT extract(epoch FROM now() - heartbeat_at) FROM worker WHERE worker_id = :w"
            ),
            {"w": made.worker_id},
        ).scalar_one()
    assert age < 5
    made.stop()
    with engine.connect() as conn:
        left = conn.execute(select(worker).where(worker.c.worker_id == made.worker_id)).first()
    assert left is None


def test_two_workers_claim_different_runs_and_leave_a_live_lease_alone(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    first_run = _queue(engine, quiet_queue)
    second_run = _queue(engine, quiet_queue)
    clock_a, clock_b = Clock(), Clock()
    a = _worker(engine, clock=clock_a)
    b = _worker(engine, clock=clock_b)
    try:
        taken_a = a.claim()
        taken_b = b.claim()
        assert taken_a is not None and taken_b is not None
        assert {taken_a.capability_run_id, taken_b.capability_run_id} == {first_run, second_run}
        # B has a full heartbeat streak, and A's lease is live: B takes nothing.
        _streak(b, clock_b)
        assert b.claim() is None
        assert _row(engine, taken_a.capability_run_id)["claimed_by"] == a.worker_id
    finally:
        a.stop()
        b.stop()


def test_a_run_whose_lease_ran_out_is_taken_only_after_the_takers_own_streak(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    walk_id = _queue(engine, quiet_queue)
    dead = _worker(engine)
    clock = Clock()
    taker = _worker(engine, clock=clock)
    try:
        claimed = dead.claim()
        assert claimed is not None and claimed.fence == 1
        _age_heartbeat(engine, dead.worker_id, 120)
        # A worker that has just started waits its first streak.
        assert taker.claim() is None
        _streak(taker, clock)
        taken = taker.claim()
        assert taken is not None and taken.capability_run_id == walk_id
        assert taken.lease_ran_out
        row = _row(engine, walk_id)
        assert (row["claimed_by"], row["fence"], row["crash_resumes"]) == (taker.worker_id, 2, 1)
    finally:
        dead.stop()
        taker.stop()


def test_the_lease_setting_decides_when_a_silent_workers_run_may_be_taken(
    engine: Engine, quiet_queue: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With ``LEASE_SECONDS`` 200 a heartbeat 120 s old still holds its run; 210 s old does not."""
    monkeypatch.setenv("LEASE_SECONDS", "200")
    config = WorkerConfig.from_settings(load_worker_settings())
    walk_id = _queue(engine, quiet_queue)
    clock = Clock()
    dead = Worker(engine, config, execute=lambda _w, _c: None, heartbeat_engine=engine)
    taker = Worker(
        engine, config, execute=lambda _w, _c: None, clock=clock, heartbeat_engine=engine
    )
    dead.register()
    taker.register()
    try:
        assert dead.claim() is not None
        _streak(taker, clock)
        _age_heartbeat(engine, dead.worker_id, 120)
        assert taker.claim() is None
        _age_heartbeat(engine, dead.worker_id, 210)
        taken = taker.claim()
        assert taken is not None and taken.capability_run_id == walk_id
    finally:
        dead.stop()
        taker.stop()


def test_claims_after_four_pauses_raise_the_fence_and_never_the_crash_count(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    """Past the resume limit in claims, the run still goes on: only a lost worker counts."""
    walk_id = _queue(engine, quiet_queue)
    made = _worker(engine)
    try:
        assert made.claim() is not None
        for pause in range(1, 5):
            with engine.begin() as conn:
                # A check-in paused the run, and the answer queued it again.
                conn.execute(
                    update(capability_run)
                    .where(capability_run.c.capability_run_id == walk_id)
                    .values(status="queued", queue_payload={"v": 1, "continuation": {}})
                )
            assert made.claim() is not None
            row = _row(engine, walk_id)
            assert (row["status"], row["fence"], row["crash_resumes"]) == (
                "running",
                pause + 1,
                0,
            )
    finally:
        made.stop()


def test_lease_expiry_reads_the_database_clock_when_a_worker_clock_is_wrong(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    _queue(engine, quiet_queue)
    skewed = _worker(engine, clock=Clock(start=9e9))
    clock = Clock()
    other = _worker(engine, clock=clock)
    try:
        assert skewed.claim() is not None
        assert skewed.heartbeat()
        _streak(other, clock)
        assert other.claim() is None
    finally:
        skewed.stop()
        other.stop()


def test_a_claim_withdrawn_when_the_takers_streak_breaks_before_commit(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    walk_id = _queue(engine, quiet_queue)
    dead = _worker(engine)
    taker = _worker(engine)
    try:
        assert dead.claim() is not None
        _age_heartbeat(engine, dead.worker_id, 120)
        # The streak holds when the statement is sent, and has broken by the
        # time it returns (the statement waited out a database outage).
        answers = iter([True, False])
        taker.may_claim_expired = lambda: next(answers)  # type: ignore[method-assign]
        assert taker.claim() is None
        row = _row(engine, walk_id)
        assert (row["claimed_by"], row["fence"]) == (dead.worker_id, 1)
    finally:
        dead.stop()
        taker.stop()


def test_a_worker_claims_no_run_over_its_cap(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    _queue(engine, quiet_queue)
    _queue(engine, quiet_queue)
    release = threading.Event()
    started: list[Claim] = []

    def hold(_w: Worker, claim: Claim) -> None:
        started.append(claim)
        release.wait(10)

    made = Worker(
        engine, WorkerConfig(cap=1, ceiling=100), execute=hold, heartbeat_engine=engine
    )
    made.register()
    try:
        assert len(made.scan()) == 1
        assert made.claim() is None
    finally:
        release.set()
        made.stop()


def test_child_walks_do_not_count_toward_the_ceiling(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    made = _worker(engine, ceiling=2)
    try:
        parent = _queue(engine, quiet_queue, status="running")
        with engine.begin() as conn:
            task_id = conn.execute(
                select(capability_run.c.task_id).where(capability_run.c.capability_run_id == parent)
            ).scalar_one()
            for _ in range(4):
                seed_walk(
                    conn, task_id, capability="evidence_search", status="running", parent=parent
                )
            conn.execute(
                update(capability_run)
                .where(capability_run.c.task_id == task_id)
                .values(claimed_by=made.worker_id)
            )
        _queue(engine, quiet_queue)
        _queue(engine, quiet_queue)
        assert made.claim() is not None
        assert made.claim() is None
    finally:
        made.stop()


@pytest.mark.slow
def test_workers_claiming_at_once_never_pass_the_ceiling_or_share_a_run(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    workers = [_worker(engine, ceiling=2) for _ in range(4)]
    # The same three runs are queued again for every round: a race needs a
    # fresh claim, not a fresh task.
    waiting = [_queue(engine, quiet_queue) for _ in range(3)]
    try:
        for _ in range(100):
            # Each worker stays live however long the loop takes under load: a
            # lapsed lease would stop its claims counting toward the ceiling.
            for each in workers:
                each.heartbeat()
            barrier = threading.Barrier(len(workers))
            taken: list[Claim | None] = [None] * len(workers)

            def claim(
                index: int,
                barrier: threading.Barrier = barrier,
                taken: list[Claim | None] = taken,
            ) -> None:
                barrier.wait()
                taken[index] = workers[index].claim()

            threads = [threading.Thread(target=claim, args=(i,)) for i in range(len(workers))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            ids = [c.capability_run_id for c in taken if c is not None]
            assert len(ids) == 2
            assert len(set(ids)) == len(ids)
            with engine.begin() as conn:
                conn.execute(
                    update(capability_run)
                    .where(capability_run.c.capability_run_id.in_(waiting))
                    .values(status="queued", claimed_by=None)
                )
    finally:
        for each in workers:
            each.stop()


def test_no_run_is_claimed_while_deploys_hold_claims(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    _queue(engine, quiet_queue)
    with engine.begin() as conn:
        conn.execute(deploy_state.insert().values(id=1, no_claims=True))
    made = _worker(engine)
    try:
        assert made.claim() is None
    finally:
        made.stop()


def test_a_run_of_an_unknown_payload_version_is_left_for_a_newer_worker(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    _queue(engine, quiet_queue, payload={"v": 99})
    made = _worker(engine)
    try:
        assert made.claim() is None
    finally:
        made.stop()


def test_a_continued_run_is_claimed_before_older_new_starts(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    oldest = _queue(engine, quiet_queue, started_at=now() - timedelta(hours=2))
    _queue(engine, quiet_queue, started_at=now() - timedelta(hours=1))
    continued = _queue(engine, quiet_queue, payload={"v": 1, "continuation": {}})
    made = _worker(engine)
    try:
        order = [made.claim(), made.claim()]
        assert [c.capability_run_id for c in order if c is not None] == [continued, oldest]
    finally:
        made.stop()


# --- fencing -----------------------------------------------------------------


def _taken_over(engine: Engine, quiet_queue: list[uuid.UUID]) -> tuple[Claim, Worker, Worker]:
    _queue(engine, quiet_queue)
    old = _worker(engine)
    clock = Clock()
    new = _worker(engine, clock=clock)
    stale = old.claim()
    assert stale is not None
    _age_heartbeat(engine, old.worker_id, 120)
    _streak(new, clock)
    assert new.claim() is not None
    return stale, old, new


def test_a_worker_whose_run_was_taken_over_cannot_write_its_state_rows(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    stale, old, new = _taken_over(engine, quiet_queue)
    step_id = uuid.uuid4()
    try:
        with (
            fencing.holding(stale.held),
            pytest.raises(fencing.FenceLost),
            fencing.fenced_begin(engine) as conn,
        ):
                conn.execute(
                    runs.insert().values(
                        run_id=step_id,
                        task_id=stale.task_id,
                        status="running",
                        started_at=now(),
                        capability_run_id=stale.capability_run_id,
                    )
                )
        with engine.connect() as conn:
            assert conn.execute(select(runs).where(runs.c.run_id == step_id)).first() is None
    finally:
        old.stop()
        new.stop()


def test_a_worker_whose_run_was_taken_over_cannot_append_its_events(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    stale, old, new = _taken_over(engine, quiet_queue)
    try:
        with (
            fencing.holding(stale.held),
            pytest.raises(fencing.FenceLost),
            fencing.fenced_begin(engine) as conn,
        ):
                events.append(
                    conn,
                    task_id=stale.task_id,
                    run_id=None,
                    event_type="stale.write",
                    payload={},
                )
        with engine.connect() as conn:
            assert (
                conn.execute(
                    select(event_log).where(event_log.c.event_type == "stale.write")
                    .where(event_log.c.task_id == stale.task_id)
                ).first()
                is None
            )
    finally:
        old.stop()
        new.stop()


def test_a_worker_whose_run_was_taken_over_cannot_end_the_run(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    from policy_atlas.api.run_queue import _interrupt_tree

    stale, old, new = _taken_over(engine, quiet_queue)
    try:
        with fencing.holding(stale.held), pytest.raises(fencing.FenceLost):
            _interrupt_tree(engine, stale, children=False)
        row = _row(engine, stale.capability_run_id)
        assert (row["status"], row["claimed_by"]) == ("running", new.worker_id)
    finally:
        old.stop()
        new.stop()


def test_a_worker_whose_run_was_taken_over_cannot_fail_its_option_assessments(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    from policy_atlas.runtime import assessment

    stale, old, new = _taken_over(engine, quiet_queue)
    try:
        with fencing.holding(stale.held), pytest.raises(fencing.FenceLost):
            assessment._fail_rows_of_walks(
                engine,
                task_id=stale.task_id,
                walk_ids=[stale.capability_run_id],
                reason="a stale worker's cut",
            )
    finally:
        old.stop()
        new.stop()


def _root(engine: Engine, task_id: uuid.UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(capability_run).where(
                capability_run.c.task_id == task_id,
                capability_run.c.parent_capability_run_id.is_(None),
            )
        ).mappings().one()


def _event_count(engine: Engine, task_id: uuid.UUID, event_type: str | None = None) -> int:
    query = select(event_log.c.event_id).where(event_log.c.task_id == task_id)
    if event_type is not None:
        query = query.where(event_log.c.event_type == event_type)
    with engine.connect() as conn:
        return len(conn.execute(query).all())


@pytest.mark.parametrize("fault", ["step_error", "fence_lost"])
def test_a_worker_stops_a_run_only_when_a_fence_check_fails(
    engine: Engine,
    quiet_queue: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    """A step that fails ends the run as the runner's own failure handling leaves it;
    a lost fence stops the walk with nothing more written."""
    from policy_atlas.api import run_io
    from policy_atlas.api.run_queue import execute_claim
    from policy_atlas.runtime import runner as runner_module
    from tests.runtime.test_resume_parity import _evidence_search
    from tests.runtime.test_runner import _runner_backends

    task_id = _evidence_search(engine)
    quiet_queue.append(task_id)
    events_at_loss: list[int] = []
    original = getattr(runner_module, "run_harness")  # noqa: B009 - patched below

    def screen(*args: Any, **kwargs: Any) -> Any:
        if kwargs["config"].component == "screen" and fault == "step_error":
            events_at_loss.append(-1)
            raise ValueError("a step failed")
        if kwargs["config"].component == "screen" and not events_at_loss:
            # Another worker takes the run while this one is inside the step.
            with engine.begin() as conn:
                conn.execute(
                    update(capability_run)
                    .where(capability_run.c.task_id == task_id)
                    .where(capability_run.c.parent_capability_run_id.is_(None))
                    .values(fence=99)
                )
            events_at_loss.append(_event_count(engine, task_id))
        return original(*args, **kwargs)

    monkeypatch.setattr(run_io, "ParkIO", runner_module.NullIO)
    monkeypatch.setattr(runner_module, "run_harness", screen)
    made = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=100),
        execute=lambda w, c: execute_claim(w, c, backends=_runner_backends(), run_resume=True),
        heartbeat_engine=engine,
    )
    made.register()
    try:
        assert len(made.scan()) == 1
        made.wait_idle()
        assert events_at_loss
        root = _root(engine, task_id)
        assert made.held == 0
        assert root["stop_reason"] is None
        assert _event_count(engine, task_id, "run.interrupted") == 0
        if fault == "step_error":
            assert (root["status"], root["fence"]) == ("failed", 1)
        else:
            assert (root["status"], root["fence"]) == ("running", 99)
            assert _event_count(engine, task_id) == events_at_loss[0]
    finally:
        made.stop()


# --- the threads that drive it ------------------------------------------------


class _CountingWake(threading.Event):
    """The worker's wake event, counting the loop's waits (one a pass)."""

    def __init__(self) -> None:
        super().__init__()
        self.waits = 0

    def wait(self, timeout: float | None = None) -> bool:
        self.waits += 1
        return super().wait(timeout)


@pytest.mark.parametrize("idle", ["service_mode", "heartbeat_fails"])
def test_the_worker_loop_sleeps_until_its_next_look_when_it_cannot_scan(
    engine: Engine, quiet_queue: list[uuid.UUID], idle: str
) -> None:
    outage = Outage(engine)
    made = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=100),
        execute=lambda _w, _c: None,
        runs_walks=idle != "service_mode",
        clock=Clock(),
        heartbeat_engine=outage,  # type: ignore[arg-type]
    )
    made.register()
    beats = threading.Event()
    beat = made.heartbeat

    def counted() -> bool:
        try:
            return beat()
        finally:
            beats.set()

    made.heartbeat = counted  # type: ignore[method-assign]
    made._wake = wake = _CountingWake()
    outage.down = idle == "heartbeat_fails"
    made.start()
    try:
        assert beats.wait(5)
        threading.Event().wait(0.3)
        assert wake.waits <= 3
    finally:
        made.stop()


@pytest.mark.parametrize("blocked", ["check_drain", "scan"])
def test_heartbeats_go_out_while_the_drain_check_or_the_scan_is_blocked(
    engine: Engine, quiet_queue: list[uuid.UUID], blocked: str
) -> None:
    made = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=100, heartbeat_s=0.01, scan_s=0.01),
        execute=lambda _w, _c: None,
        heartbeat_engine=engine,
    )
    made.register()
    entered, release = threading.Event(), threading.Event()

    def stuck() -> None:
        entered.set()
        release.wait(10)

    setattr(made, blocked, stuck)
    cv = threading.Condition()
    beats = [0]
    beat = made.heartbeat

    def counted() -> bool:
        written = beat()
        with cv:
            beats[0] += 1
            cv.notify_all()
        return written

    made.heartbeat = counted  # type: ignore[method-assign]
    made.start()
    try:
        assert entered.wait(5)
        with cv:
            at_block = beats[0]
            assert cv.wait_for(lambda: beats[0] >= at_block + 3, 5)
    finally:
        release.set()
        made.stop()


def test_a_drain_flag_that_failed_is_tried_again_at_the_next_check(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    _queue(engine, quiet_queue)
    release = threading.Event()
    made = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=100, drain_s=0.0),
        execute=lambda _w, _c: None if release.wait(10) else None,
        heartbeat_engine=engine,
    )
    made.register()
    flags: list[int] = []

    def flag() -> int:
        flags.append(1)
        if len(flags) == 1:
            raise OperationalError("flag", {}, Exception("the database is down"))
        return 1

    made.flag_held_runs = flag  # type: ignore[method-assign]
    try:
        assert len(made.scan()) == 1
        with engine.begin() as conn:
            conn.execute(
                worker.insert().values(
                    worker_id=uuid.uuid4(), kind="worker", runs_walks=True, release=1
                )
            )
        with pytest.raises(OperationalError):
            made.check_drain()
        made.check_drain()
        assert len(flags) == 2
    finally:
        release.set()
        made.stop()


def test_a_walk_given_up_at_the_stop_signal_is_refused_its_next_model_call(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    _queue(engine, quiet_queue)
    entered, release, refused = threading.Event(), threading.Event(), threading.Event()
    sent: list[str] = []

    def in_step(_w: Worker, _c: Claim) -> None:
        entered.set()
        release.wait(10)
        try:
            tracing.traced_attempts(None, name="t", step="t", call=lambda: sent.append("walk"))
        except fencing.FenceLost:
            refused.set()

    made = Worker(
        engine, WorkerConfig(cap=1, ceiling=100), execute=in_step, heartbeat_engine=engine
    )
    made.register()
    assert len(made.scan()) == 1
    assert entered.wait(5)
    assert made.shutdown(step_end_s=0.0) == 1
    release.set()
    assert refused.wait(5)
    # A call made by no walk of this worker still goes out.
    tracing.traced_attempts(None, name="t", step="t", call=lambda: sent.append("other"))
    assert sent == ["other"]


# --- the database cannot be reached ------------------------------------------


class Outage:
    """An engine whose new connections raise while ``down`` is set."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self.down = False

    def _check(self) -> None:
        if self.down:
            raise OperationalError("connect", {}, Exception("the database is down"))

    def connect(self) -> Any:
        self._check()
        return _OutageConnection(self, self._engine.connect())

    def begin(self) -> Any:
        self._check()
        return self._engine.begin()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._engine, name)


class _OutageConnection:
    """A connection whose statements raise while its outage is on."""

    def __init__(self, outage: Outage, conn: Any) -> None:
        self._outage = outage
        self._conn = conn

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        self._outage._check()
        return self._conn.execute(*args, **kwargs)

    def execution_options(self, **options: Any) -> _OutageConnection:
        self._conn = self._conn.execution_options(**options)
        return self

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def test_a_worker_cut_off_longer_than_its_lease_starts_no_new_model_call(
    engine: Engine, quiet_queue: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    outage = Outage(engine)
    clock = Clock()
    made = _worker(engine, clock=clock, heartbeat_engine=outage)
    calls: list[str] = []
    polled = threading.Event()

    def poll(_seconds: float) -> None:
        polled.set()
        threading.Event().wait(0.01)

    monkeypatch.setattr(tracing, "_gate_sleep", poll)
    try:
        outage.down = True
        assert not made.heartbeat()
        clock.at += 61
        caller = threading.Thread(
            target=lambda: tracing.traced_attempts(
                None, name="t", step="t", call=lambda: calls.append("sent")
            )
        )
        caller.start()
        assert polled.wait(5)
        assert calls == []
        outage.down = False
        assert made.heartbeat()
        caller.join(5)
        assert calls == ["sent"]
    finally:
        made.stop()


def test_an_outage_longer_than_the_lease_resumes_nothing_and_waiting_writes_land(
    engine: Engine, quiet_queue: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    walk_id = _queue(engine, quiet_queue)
    outage = Outage(engine)
    clock_a, clock_b = Clock(), Clock()
    a = _worker(engine, clock=clock_a, heartbeat_engine=outage)
    b = _worker(engine, clock=clock_b, heartbeat_engine=outage)
    _streak(b, clock_b)
    claimed = a.claim()
    assert claimed is not None
    tries: list[int] = []

    def the_database_returns(_seconds: float) -> None:
        tries.append(1)
        if len(tries) == 3:
            # Three minutes on: every heartbeat failed meanwhile, and A's
            # lease has run out on the database's clock.
            clock_a.at += 180
            clock_b.at += 180
            assert not a.heartbeat()
            assert not b.heartbeat()
            _age_heartbeat(engine, a.worker_id, 180)
            outage.down = False

    monkeypatch.setattr(fencing, "_sleep", the_database_returns)
    try:
        outage.down = True
        with fencing.holding(claimed.held):
            fencing.fenced_write(
                outage,  # type: ignore[arg-type]
                lambda conn: events.append(
                    conn,
                    task_id=claimed.task_id,
                    run_id=None,
                    event_type="step.waited",
                    payload={},
                ),
                name="step end",
            )
        # The database answers again. B's own streak broke in the outage, so
        # it may not take A's run, and A renews first.
        assert b.heartbeat()
        assert b.claim() is None
        assert a.heartbeat()
        row = _row(engine, walk_id)
        assert (row["status"], row["claimed_by"], row["fence"]) == ("running", a.worker_id, 1)
        with engine.connect() as conn:
            assert conn.execute(
                select(event_log.c.event_id)
                .where(event_log.c.task_id == claimed.task_id)
                .where(event_log.c.event_type == "step.waited")
            ).first() is not None
    finally:
        a.stop()
        b.stop()


def test_the_health_check_passes_only_while_this_hosts_heartbeat_is_fresh(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    import policy_atlas.worker as entry

    made = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=1),
        execute=lambda _w, _c: None,
        heartbeat_engine=engine,
        worker_id=entry.host_worker_id(),
    )
    assert entry.main(["--healthy"]) == 1
    made.register()
    try:
        assert entry.main(["--healthy"]) == 0
        _age_heartbeat(engine, made.worker_id, 120)
        assert entry.main(["--healthy"]) == 1
    finally:
        made.stop()


def test_a_worker_process_claims_a_run_at_once_on_its_queued_notice(
    engine: Engine, quiet_queue: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    import policy_atlas.worker as entry

    monkeypatch.setattr(events, "_notify", True)
    claimed = threading.Event()
    # The timed scan is ten minutes away: only the notice can explain a claim.
    made = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=100, scan_s=600.0),
        execute=lambda _w, _c: claimed.set(),
        heartbeat_engine=engine,
    )
    made.register()
    made.start()
    database_url = engine.url.render_as_string(hide_password=False)
    stop_listener = entry.start_run_notice_listener(database_url, made.wake)
    try:
        # Queue only once the listener listens (a notice before that is lost).
        # A new transaction each look: one transaction sees one fixed snapshot.
        deadline = time.monotonic() + 10
        while not _listening(engine):
            assert time.monotonic() < deadline, "the listener never connected"
            time.sleep(0.05)
        with engine.begin() as conn:
            task_id = make_task(conn, owner_user_id=f"owner-{uuid.uuid4()}")
            quiet_queue.append(task_id)
            walk = seed_walk(conn, task_id, capability="evidence_search", status="queued")
            events.append(
                conn,
                task_id=task_id,
                run_id=None,
                event_type="run.queued",
                payload={"capability_run_id": str(walk.walk_id), "status": "queued"},
            )

        assert claimed.wait(timeout=5.0)
    finally:
        stop_listener()
        made.stop()


def _listening(engine: Engine) -> bool:
    with engine.connect() as conn:
        return (
            conn.execute(
                text(
                    "SELECT 1 FROM pg_stat_activity WHERE datname = current_database()"
                    f" AND query = 'LISTEN {ACCESS_CHANNEL}'"
                )
            ).first()
            is not None
        )
