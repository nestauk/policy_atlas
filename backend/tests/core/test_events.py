"""The event log: buffered appends, numbering at commit, read-back and after-commit callbacks."""

import random
import re
import threading
import time
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import QueuePool

from policy_atlas.core import db, events
from policy_atlas.core.schema import event_log
from tests.helpers import delete_task_data, seed_task_and_run


@pytest.fixture
def stored_task(engine: Engine) -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    """A committed task with one running run; deleted afterwards."""
    with engine.begin() as conn:
        task_id, run_id = seed_task_and_run(conn)
    yield task_id, run_id
    with engine.begin() as conn:
        delete_task_data(conn, task_id)


def _types_and_numbers(engine: Engine, task_id: uuid.UUID) -> list[tuple[str, int]]:
    with engine.connect() as conn:
        return [(e["event_type"], e["sequence"]) for e in events.read(conn, task_id)]


def test_a_transaction_reads_its_own_unwritten_events_in_order(conn: Connection) -> None:
    pid, rid = seed_task_and_run(conn)

    events.append(conn, task_id=pid, run_id=rid, event_type="run.started", payload={})
    events.append(conn, task_id=pid, run_id=rid, event_type="plan.compiled", payload={"x": 1})

    log = events.read(conn, pid)
    assert [e["event_type"] for e in log] == ["run.started", "plan.compiled"]
    assert [e["sequence"] for e in log] == [None, None]
    assert [e["event_type"] for e in events.read_for_run(conn, pid, rid)] == [
        "run.started",
        "plan.compiled",
    ]


def test_a_flush_numbers_each_tasks_events_from_one_with_no_gap(conn: Connection) -> None:
    pid1, rid1 = seed_task_and_run(conn)
    pid2, rid2 = seed_task_and_run(conn)
    events.append(conn, task_id=pid1, run_id=rid1, event_type="a", payload={})
    events.append(conn, task_id=pid2, run_id=rid2, event_type="a", payload={})
    events.append(conn, task_id=pid1, run_id=rid1, event_type="b", payload={})

    events.flush(conn)
    events.append(conn, task_id=pid1, run_id=rid1, event_type="c", payload={})
    events.flush(conn)

    assert [(e["event_type"], e["sequence"]) for e in events.read(conn, pid1)] == [
        ("a", 1),
        ("b", 2),
        ("c", 3),
    ]
    assert [e["sequence"] for e in events.read(conn, pid2)] == [1]


def test_read_filters_by_event_types(conn: Connection) -> None:
    pid, rid = seed_task_and_run(conn)
    for event_type in ("run.started", "steering.pause", "plan.compiled", "steering.decision"):
        events.append(conn, task_id=pid, run_id=rid, event_type=event_type, payload={})
    events.flush(conn)

    filtered = events.read(conn, pid, event_types=["steering.pause", "steering.decision"])
    assert [(e["event_type"], e["sequence"]) for e in filtered] == [
        ("steering.pause", 2),
        ("steering.decision", 4),
    ]
    assert len(events.read(conn, pid)) == 4


def test_an_event_appended_in_a_rolled_back_savepoint_is_not_written(conn: Connection) -> None:
    pid, rid = seed_task_and_run(conn)
    events.append(conn, task_id=pid, run_id=rid, event_type="kept", payload={})
    savepoint = conn.begin_nested()
    events.append(conn, task_id=pid, run_id=rid, event_type="dropped", payload={})
    savepoint.rollback()
    with conn.begin_nested():
        events.append(conn, task_id=pid, run_id=rid, event_type="released", payload={})

    events.flush(conn)

    assert [(e["event_type"], e["sequence"]) for e in events.read(conn, pid)] == [
        ("kept", 1),
        ("released", 2),
    ]


def test_a_rolled_back_transaction_writes_no_event(
    engine: Engine, stored_task: tuple[uuid.UUID, uuid.UUID]
) -> None:
    task_id, run_id = stored_task
    with engine.connect() as conn, conn.begin() as transaction:
        events.append(conn, task_id=task_id, run_id=run_id, event_type="dropped", payload={})
        transaction.rollback()
    with engine.begin() as conn:
        events.append(conn, task_id=task_id, run_id=run_id, event_type="kept", payload={})

    assert _types_and_numbers(engine, task_id) == [("kept", 1)]


def test_an_event_of_another_tasks_run_is_refused_at_commit(
    engine: Engine, stored_task: tuple[uuid.UUID, uuid.UUID]
) -> None:
    task_id, _run_id = stored_task
    with engine.begin() as conn:
        other_task, other_run = seed_task_and_run(conn)
    try:
        conn = engine.connect()
        events.append(conn, task_id=task_id, run_id=other_run, event_type="poisoned", payload={})
        with pytest.raises(IntegrityError):
            conn.commit()
        conn.close()
        assert _types_and_numbers(engine, task_id) == []
    finally:
        with engine.begin() as cleanup:
            delete_task_data(cleanup, other_task)


def test_an_open_transaction_with_events_blocks_no_other_append_or_commit(
    engine: Engine, stored_task: tuple[uuid.UUID, uuid.UUID]
) -> None:
    task_id, run_id = stored_task
    with engine.connect() as holder:
        events.append(holder, task_id=task_id, run_id=run_id, event_type="held", payload={})
        with engine.connect() as other:
            # A wait here fails in one second instead of hanging the test.
            other.execute(text("SET lock_timeout = '1s'"))
            events.append(other, task_id=task_id, run_id=run_id, event_type="other", payload={})
            other.commit()
        holder.commit()

    # Numbers follow commit order, not append order.
    assert _types_and_numbers(engine, task_id) == [("other", 1), ("held", 2)]


def test_an_after_commit_callback_runs_once_the_event_is_visible_to_others(
    engine: Engine, stored_task: tuple[uuid.UUID, uuid.UUID]
) -> None:
    task_id, run_id = stored_task
    seen: list[list[tuple[str, int]]] = []
    with engine.begin() as conn:
        events.append(conn, task_id=task_id, run_id=run_id, event_type="done", payload={})
        events.on_commit(conn, lambda: seen.append(_types_and_numbers(engine, task_id)))

    assert seen == [[("done", 1)]]


def test_an_after_commit_callback_does_not_run_when_the_flush_fails(
    engine: Engine, stored_task: tuple[uuid.UUID, uuid.UUID]
) -> None:
    task_id, _run_id = stored_task
    one = db.create(engine.url, poolclass=QueuePool, pool_size=1, max_overflow=0)
    called: list[str] = []
    try:
        with pytest.raises(IntegrityError), one.begin() as conn:
            events.on_commit(conn, lambda: called.append("failed"))
            # No such run: the foreign key refuses the event inside the flush.
            events.append(conn, task_id=task_id, run_id=uuid.uuid4(), event_type="x", payload={})
        # The same pooled connection commits again: nothing is left over to publish.
        with one.begin() as conn:
            conn.execute(text("SELECT 1"))
    finally:
        one.dispose()

    assert called == []


def test_an_after_commit_callback_registered_in_a_rolled_back_savepoint_does_not_run(
    engine: Engine,
) -> None:
    called: list[str] = []
    with engine.begin() as conn:
        events.on_commit(conn, lambda: called.append("outer"))
        savepoint = conn.begin_nested()
        events.on_commit(conn, lambda: called.append("dropped"))
        savepoint.rollback()

    assert called == ["outer"]


def test_an_append_on_an_autocommit_connection_raises(
    engine: Engine, stored_task: tuple[uuid.UUID, uuid.UUID]
) -> None:
    task_id, run_id = stored_task
    with (
        engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn,
        pytest.raises(RuntimeError, match="AUTOCOMMIT"),
    ):
        events.append(conn, task_id=task_id, run_id=run_id, event_type="x", payload={})


@pytest.mark.slow
def test_many_writers_give_gap_free_numbers_that_a_polling_reader_never_skips(
    engine: Engine, stored_task: tuple[uuid.UUID, uuid.UUID]
) -> None:
    task_id, _run_id = stored_task
    writers = db.create(engine.url, pool_size=8, max_overflow=0)
    problems: list[str] = []
    written = 0
    count = threading.Lock()
    done = threading.Event()

    def write(seed: int) -> None:
        nonlocal written
        rnd = random.Random(seed)
        for _ in range(10):
            with writers.begin() as conn:
                kept = rnd.randint(1, 3)
                for _ in range(kept):
                    events.append(conn, task_id=task_id, run_id=None, event_type="kept", payload={})
                if rnd.random() < 0.3:
                    savepoint = conn.begin_nested()
                    events.append(
                        conn, task_id=task_id, run_id=None, event_type="dropped", payload={}
                    )
                    savepoint.rollback()
                time.sleep(rnd.uniform(0, 0.02))
            with count:
                written += kept

    def read() -> None:
        cursor = 0
        while not (done.is_set() and cursor >= written):
            with engine.connect() as conn:
                numbers = list(
                    conn.execute(
                        select(event_log.c.sequence)
                        .where(event_log.c.task_id == task_id, event_log.c.sequence > cursor)
                        .order_by(event_log.c.sequence)
                    ).scalars()
                )
            if numbers:
                if numbers != list(range(cursor + 1, cursor + 1 + len(numbers))):
                    problems.append(f"after {cursor} read {numbers[:5]}")
                cursor = numbers[-1]
            time.sleep(0.002)

    reader = threading.Thread(target=read)
    threads = [threading.Thread(target=write, args=(seed,)) for seed in range(8)]
    try:
        reader.start()
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        done.set()
        reader.join(timeout=30)
    finally:
        writers.dispose()

    log = _types_and_numbers(engine, task_id)
    assert [number for _type, number in log] == list(range(1, written + 1))
    assert all(event_type == "kept" for event_type, _number in log)
    assert problems == []


def test_the_run_status_index_holds_exactly_the_events_the_user_stream_reads() -> None:
    (index,) = [i for i in event_log.indexes if i.name == "ix_event_log_run_status"]
    predicate = str(index.dialect_options["postgresql"]["where"])
    assert set(re.findall(r"'([^']+)'", predicate)) == events.USER_STATUS_EVENTS
