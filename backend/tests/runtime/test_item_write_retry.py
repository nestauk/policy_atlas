"""A step's item write that loses a deadlock is tried again, up to three times."""

from __future__ import annotations

import uuid
from typing import Any

import psycopg.errors
import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import OperationalError

from policy_atlas.runtime import step_io


def _lost(orig: Exception) -> OperationalError:
    return OperationalError("UPDATE ...", {}, orig)


@pytest.fixture
def io(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> step_io.StepIO:
    waits: list[float] = []
    monkeypatch.setattr(step_io, "_sleep", waits.append)
    return step_io.StepIO(engine=engine, task_id=uuid.uuid4(), run_id=uuid.uuid4())


@pytest.mark.parametrize(
    "error", [psycopg.errors.DeadlockDetected(), psycopg.errors.SerializationFailure()]
)
def test_an_item_write_that_loses_a_conflict_is_tried_again_and_lands(
    io: step_io.StepIO, error: Exception
) -> None:
    tries: list[int] = []

    def write(conn: Connection) -> Any:
        tries.append(1)
        if len(tries) < 3:
            raise _lost(error)
        return conn.execute(text("SELECT 7")).scalar_one()

    assert io.write_item(write) == 7
    assert len(tries) == 3


def test_an_item_write_gives_up_after_three_lost_deadlocks(io: step_io.StepIO) -> None:
    tries: list[int] = []

    def write(conn: Connection) -> None:
        del conn
        tries.append(1)
        raise _lost(psycopg.errors.DeadlockDetected())

    with pytest.raises(OperationalError):
        io.write_item(write)
    assert len(tries) == 3


def test_an_item_write_that_fails_another_way_is_not_tried_again(io: step_io.StepIO) -> None:
    tries: list[int] = []

    def write(conn: Connection) -> None:
        del conn
        tries.append(1)
        raise _lost(psycopg.errors.UniqueViolation())

    with pytest.raises(OperationalError):
        io.write_item(write)
    assert len(tries) == 1
