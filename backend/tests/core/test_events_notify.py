"""The notice an event append sends at commit, when the notify setting is on."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from sqlalchemy.engine import Engine

from policy_atlas.core import events
from policy_atlas.core.schema import task
from tests.helpers import delete_task_data, now, seed_run


@pytest.fixture
def listener(engine: Engine) -> Iterator[psycopg.Connection]:
    dsn = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(f"LISTEN {events.NOTIFY_CHANNEL}")
        yield conn


@pytest.fixture
def owned_task(engine: Engine) -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    task_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            task.insert().values(
                task_id=task_id,
                created_at=now(),
                name="Notice task",
                status="active",
                updated_at=now(),
                owner_user_id="owner-1",
            )
        )
        run_id = seed_run(conn, task_id)
    yield task_id, run_id
    with engine.begin() as conn:
        delete_task_data(conn, task_id)


def _notices(listener: psycopg.Connection) -> list[dict[str, object]]:
    return [
        json.loads(notice.payload)
        for notice in listener.notifies(timeout=0.5)
        if notice.channel == events.NOTIFY_CHANNEL
    ]


def test_with_notify_on_each_committed_event_sends_its_ids(
    engine: Engine,
    listener: psycopg.Connection,
    owned_task: tuple[uuid.UUID, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id, run_id = owned_task
    monkeypatch.setattr(events, "_notify", False)
    events.configure(notify=True)
    with engine.begin() as conn:
        events.append(conn, task_id=task_id, run_id=run_id, event_type="run.started", payload={})
        events.append(
            conn,
            task_id=task_id,
            run_id=None,
            event_type="run.finished",
            payload={"text": "x" * 10_000},
        )

    notices = _notices(listener)
    assert notices == [
        {"task_id": str(task_id), "sequence": 1},
        {"task_id": str(task_id), "sequence": 2, "user_id": "owner-1"},
    ]
    assert all(len(json.dumps(notice)) < 7_000 for notice in notices)


def test_a_rolled_back_event_sends_no_notice(
    engine: Engine,
    listener: psycopg.Connection,
    owned_task: tuple[uuid.UUID, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id, run_id = owned_task
    monkeypatch.setattr(events, "_notify", True)
    with engine.connect() as conn, conn.begin() as transaction:
        events.append(conn, task_id=task_id, run_id=run_id, event_type="run.started", payload={})
        transaction.rollback()

    assert _notices(listener) == []


def test_notify_is_off_by_default(
    engine: Engine, listener: psycopg.Connection, owned_task: tuple[uuid.UUID, uuid.UUID]
) -> None:
    task_id, run_id = owned_task
    with engine.begin() as conn:
        events.append(conn, task_id=task_id, run_id=run_id, event_type="run.started", payload={})

    assert _notices(listener) == []
