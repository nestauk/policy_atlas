"""A walk's write is tried again after a passing database failure, by the kind of failure."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg.errors
import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError

from policy_atlas.core import events
from policy_atlas.core.schema import event_log
from policy_atlas.runtime import fencing, step_io
from tests.helpers import delete_task_data, seed_task_and_run


def _raised_by_postgres(engine: Engine, sqlstate: str) -> DBAPIError:
    with engine.connect() as conn:
        try:
            conn.exec_driver_sql(
                f"DO $$ BEGIN RAISE EXCEPTION 'raised' USING ERRCODE = '{sqlstate}'; END $$"
            )
        except DBAPIError as exc:
            return exc
    raise AssertionError("Postgres raised nothing")


@pytest.mark.parametrize(
    ("sqlstate", "kind"),
    [
        ("40P01", "conflict"),
        ("40001", "conflict"),
        ("57P01", "unreachable"),
        ("57P03", "unreachable"),
        ("08006", "unreachable"),
        ("23505", "other"),
        ("22012", "other"),
    ],
)
def test_a_database_error_is_classed_by_its_sqlstate(
    engine: Engine, sqlstate: str, kind: str
) -> None:
    assert fencing.classify(_raised_by_postgres(engine, sqlstate)) == kind


def test_a_statement_that_waits_too_long_for_a_lock_is_a_lock_time_out(engine: Engine) -> None:
    task_id: uuid.UUID | None = None
    try:
        with engine.begin() as conn:
            task_id, _run_id = seed_task_and_run(conn)
        with engine.connect() as holder, engine.connect() as waiter:
            holder.begin()
            holder.execute(text("SELECT 1 FROM task WHERE task_id = :t FOR UPDATE"), {"t": task_id})
            waiter.begin()
            waiter.execute(text("SET LOCAL lock_timeout = '50ms'"))
            with pytest.raises(OperationalError) as raised:
                waiter.execute(
                    text("SELECT 1 FROM task WHERE task_id = :t FOR UPDATE"), {"t": task_id}
                )
            holder.rollback()
        assert fencing.classify(raised.value) == "lock_timeout"
    finally:
        if task_id is not None:
            with engine.begin() as conn:
                delete_task_data(conn, task_id)


def test_an_error_with_no_sqlstate_is_classed_by_its_class() -> None:
    assert fencing.classify(OperationalError("connect", {}, Exception("refused"))) == "unreachable"
    assert fencing.classify(IntegrityError("INSERT", {}, Exception("no code"))) == "other"
    assert fencing.classify(ValueError("not the database")) == "other"


def test_a_connection_the_driver_dropped_is_unreachable() -> None:
    dropped = DBAPIError("SELECT 1", {}, Exception("gone"), connection_invalidated=True)
    assert fencing.classify(dropped) == "unreachable"


def _with(orig: Exception) -> OperationalError:
    return OperationalError("UPDATE ...", {}, orig)


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waits: list[float] = []
    monkeypatch.setattr(fencing, "_sleep", waits.append)
    return waits


@pytest.mark.parametrize(
    ("error", "tries"),
    [
        (psycopg.errors.DeadlockDetected(), fencing.CONFLICT_TRIES),
        (psycopg.errors.SerializationFailure(), fencing.CONFLICT_TRIES),
        (psycopg.errors.LockNotAvailable(), fencing.LOCK_TIMEOUT_TRIES),
    ],
)
def test_a_conflict_is_tried_again_after_a_short_pause_and_no_more_than_its_tries(
    pauses: list[float], error: Exception, tries: int
) -> None:
    made: list[int] = []

    def write() -> None:
        made.append(1)
        raise _with(error)

    with pytest.raises(OperationalError):
        fencing.retry_write(write, name="test")
    assert len(made) == tries
    assert len(pauses) == tries - 1
    for attempt, pause in enumerate(pauses, start=1):
        assert 0.0 <= pause <= fencing.CONFLICT_RETRY_WAIT_S * attempt


def test_a_deadlock_does_not_wait_as_for_an_unreachable_database(
    pauses: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fencing, "_write_wait_s", 3600.0)
    made: list[int] = []

    def write() -> str:
        made.append(1)
        if len(made) == 1:
            raise _with(psycopg.errors.DeadlockDetected())
        return "landed"

    assert fencing.retry_write(write, name="test") == "landed"
    # The pause after an unreachable database is at least 0.5 s.
    assert len(pauses) == 1 and pauses[0] <= fencing.CONFLICT_RETRY_WAIT_S < 0.5


def test_an_unreachable_database_is_waited_for_up_to_the_wait_and_no_longer(
    pauses: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [0.0]
    monkeypatch.setattr(fencing, "_clock", lambda: now[0])
    monkeypatch.setattr(fencing, "_write_wait_s", 60.0)

    def sleep(seconds: float) -> None:
        pauses.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(fencing, "_sleep", sleep)
    made: list[float] = []

    def write() -> None:
        made.append(now[0])
        raise OperationalError("connect", {}, Exception("the database is down"))

    with pytest.raises(OperationalError):
        fencing.retry_write(write, name="test")
    assert all(0.5 <= pause <= fencing.CONNECTION_RETRY_WAIT_S for pause in pauses)
    assert made[-2] < 60.0 <= made[-1]
    assert made[-1] < 60.0 + fencing.CONNECTION_RETRY_WAIT_S


def test_any_other_error_is_raised_at_once(pauses: list[float]) -> None:
    made: list[int] = []

    def write() -> None:
        made.append(1)
        raise _with(psycopg.errors.UniqueViolation())

    with pytest.raises(OperationalError):
        fencing.retry_write(write, name="test")
    assert made == [1]
    assert pauses == []


@pytest.fixture
def seeded(engine: Engine) -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    with engine.begin() as conn:
        task_id, run_id = seed_task_and_run(conn)
    try:
        yield task_id, run_id
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_an_item_write_that_loses_a_deadlock_runs_again_and_its_rows_land_once(
    engine: Engine, seeded: tuple[uuid.UUID, uuid.UUID], pauses: list[float]
) -> None:
    task_id, run_id = seeded
    io = step_io.StepIO(engine=engine, task_id=task_id, run_id=run_id)
    tries: list[int] = []

    def write(conn: Connection) -> Any:
        events.append(conn, task_id=task_id, run_id=run_id, event_type="item.saved", payload={})
        tries.append(1)
        if len(tries) == 1:
            conn.exec_driver_sql(
                "DO $$ BEGIN RAISE EXCEPTION 'deadlock detected' USING ERRCODE = '40P01'; END $$"
            )
        return len(tries)

    assert io.write_item(write) == 2
    with engine.connect() as conn:
        saved = conn.execute(
            select(event_log.c.event_id)
            .where(event_log.c.task_id == task_id)
            .where(event_log.c.event_type == "item.saved")
        ).all()
    assert len(saved) == 1


def test_two_writers_that_deadlock_both_land(
    engine: Engine, seeded: tuple[uuid.UUID, uuid.UUID], pauses: list[float]
) -> None:
    """Postgres picks one of two writers that lock in opposite orders; it runs again and lands."""
    task_id, _run_id = seeded
    both_hold_one = threading.Barrier(2, timeout=10)
    done: list[str] = []
    errors: list[BaseException] = []

    def writer(first: str, second: str, name: str) -> None:
        held: list[int] = []

        def write(conn: Connection) -> None:
            lock = "SELECT 1 FROM {} WHERE task_id = :t FOR UPDATE"
            conn.execute(text(lock.format(first)), {"t": task_id})
            if not held:
                held.append(1)
                both_hold_one.wait()
            conn.execute(text(lock.format(second)), {"t": task_id})

        try:
            fencing.fenced_write(engine, write, name=name)
            done.append(name)
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [
        threading.Thread(target=writer, args=("task", "runs", "a")),
        threading.Thread(target=writer, args=("runs", "task", "b")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == []
    assert sorted(done) == ["a", "b"]
