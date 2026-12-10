"""Event-log append/read-back — ordering and per-task isolation."""

from typing import Any, cast

import pytest
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql import Select
from structlog.testing import capture_logs

from policy_atlas.core import events
from tests.helpers import seed_task_and_run


def test_append_and_read_ordered_by_sequence(conn: Connection) -> None:
    pid, rid = seed_task_and_run(conn)

    events.append(conn, task_id=pid, run_id=rid, event_type="run.started", payload={})
    events.append(conn, task_id=pid, run_id=rid, event_type="plan.compiled", payload={"x": 1})
    events.append(conn, task_id=pid, run_id=rid, event_type="run.completed", payload={})

    log = events.read(conn, pid)
    assert [e["event_type"] for e in log] == ["run.started", "plan.compiled", "run.completed"]
    assert [e["sequence"] for e in log] == [1, 2, 3]


def test_cross_task_event_append_rejected(conn: Connection) -> None:
    """DB must reject appending run B into task A's event log (composite FK)."""
    pid1, _rid1 = seed_task_and_run(conn)
    _pid2, rid2 = seed_task_and_run(conn)  # rid2 belongs to pid2, not pid1

    with pytest.raises(IntegrityError):
        events.append(conn, task_id=pid1, run_id=rid2, event_type="poisoned", payload={})


def test_read_filters_by_event_types(conn: Connection) -> None:
    """``event_types`` restricts the read to those event_type values, in the SQL
    WHERE (sequence ordering preserved); ``None`` (default) is unchanged."""
    pid, rid = seed_task_and_run(conn)

    events.append(conn, task_id=pid, run_id=rid, event_type="run.started", payload={})
    events.append(conn, task_id=pid, run_id=rid, event_type="steering.pause", payload={})
    events.append(conn, task_id=pid, run_id=rid, event_type="plan.compiled", payload={})
    events.append(conn, task_id=pid, run_id=rid, event_type="steering.decision", payload={})

    filtered = events.read(conn, pid, event_types=["steering.pause", "steering.decision"])
    assert [e["event_type"] for e in filtered] == ["steering.pause", "steering.decision"]
    assert [e["sequence"] for e in filtered] == [2, 4]

    unfiltered = events.read(conn, pid)
    assert len(unfiltered) == 4


def test_sequence_is_per_task(conn: Connection) -> None:
    """Two tasks have independent sequence counters."""
    pid1, rid1 = seed_task_and_run(conn)
    pid2, rid2 = seed_task_and_run(conn)

    events.append(conn, task_id=pid1, run_id=rid1, event_type="a", payload={})
    events.append(conn, task_id=pid1, run_id=rid1, event_type="b", payload={})
    events.append(conn, task_id=pid2, run_id=rid2, event_type="a", payload={})

    log1 = events.read(conn, pid1)
    log2 = events.read(conn, pid2)
    assert [e["sequence"] for e in log1] == [1, 2]
    assert [e["sequence"] for e in log2] == [1]


class _StaleFirstMax:
    """A connection whose first sequence read is one behind, as when a competing
    writer commits between the read and the insert."""

    def __init__(self, conn: Connection) -> None:
        self._conn = conn
        self._stale = True

    def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = self._conn.execute(statement, *args, **kwargs)
        if self._stale and isinstance(statement, Select):
            self._stale = False
            behind = int(result.scalar_one()) - 1

            class _Behind:
                def scalar_one(self) -> int:
                    return behind

            return _Behind()
        return result

    def begin_nested(self) -> Any:
        return self._conn.begin_nested()


def test_an_append_that_collides_once_logs_one_retry_and_a_clean_one_logs_nothing(
    conn: Connection,
) -> None:
    pid, rid = seed_task_and_run(conn)
    with capture_logs() as clean:
        events.append(conn, task_id=pid, run_id=rid, event_type="run.started", payload={})
    with capture_logs() as retried:
        events.append(
            cast("Connection", _StaleFirstMax(conn)),
            task_id=pid,
            run_id=rid,
            event_type="run.completed",
            payload={"secret": "x"},
        )

    assert [e["event"] for e in clean] == []
    assert retried == [
        {
            "event": "event_log.append_retried",
            "log_level": "info",
            "retries": 1,
            "task_id": str(pid),
            "event_type": "run.completed",
        }
    ]
    assert [e["sequence"] for e in events.read(conn, pid)] == [1, 2]


class _AlwaysBehindMax:
    """A connection whose sequence read always lags: every insert collides."""

    def __init__(self, conn: Connection) -> None:
        self._conn = conn

    def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = self._conn.execute(statement, *args, **kwargs)
        if isinstance(statement, Select):
            behind = int(result.scalar_one()) - 1

            class _Behind:
                def scalar_one(self) -> int:
                    return behind

            return _Behind()
        return result

    def begin_nested(self) -> Any:
        return self._conn.begin_nested()


def test_an_append_that_keeps_colliding_waits_a_random_time_then_raises(
    conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid, rid = seed_task_and_run(conn)
    events.append(conn, task_id=pid, run_id=rid, event_type="run.started", payload={})
    waits: list[float] = []
    monkeypatch.setattr(events, "_sleep", waits.append)

    with pytest.raises(IntegrityError):
        events.append(
            cast("Connection", _AlwaysBehindMax(conn)),
            task_id=pid,
            run_id=rid,
            event_type="run.completed",
            payload={},
        )

    assert len(waits) == events.APPEND_ATTEMPTS - 1
    assert all(0.0 <= wait <= events.APPEND_RETRY_WAIT_S for wait in waits)
    assert len(set(waits)) > 1
    # The failed append rolled back to its savepoint; the next one takes max + 1.
    events.append(conn, task_id=pid, run_id=rid, event_type="run.failed", payload={})
    assert [e["sequence"] for e in events.read(conn, pid)] == [1, 2]
