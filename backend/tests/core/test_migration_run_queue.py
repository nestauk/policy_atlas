"""The run-queue revision: one active walk for each task, its data step, the access notices
and the round trip."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from alembic import command
from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from policy_atlas.core.schema import app_user, capability_run, task
from tests.conftest import _alembic_cfg
from tests.helpers import delete_task_data, now, seed_task_and_run, seed_walk

_PARENT = "9c5cdd050525"
_ACCESS_CHANNEL = "policy_atlas_access"
_NEW_TABLES = ("worker", "live_tick", "model_job", "token_day", "deploy_state")


def _status(conn: Connection, walk_id: uuid.UUID) -> tuple[str, Any]:
    row = conn.execute(
        select(capability_run.c.status, capability_run.c.ended_at).where(
            capability_run.c.capability_run_id == walk_id
        )
    ).one()
    return row.status, row.ended_at


def test_a_second_active_parentless_walk_is_refused_but_a_child_and_an_ended_walk_are_not(
    conn: Connection,
) -> None:
    task_id, _ = seed_task_and_run(conn)
    first = seed_walk(conn, task_id, status="running").walk_id

    seed_walk(conn, task_id, status="running", parent=first)
    seed_walk(conn, task_id, status="succeeded")
    for status in ("queued", "running", "paused"):
        with pytest.raises(IntegrityError, match="uq_capr_one_active"), conn.begin_nested():
            seed_walk(conn, task_id, status=status)


@pytest.mark.slow
def test_the_upgrade_ends_all_but_the_newest_active_walk_of_a_task(engine: Engine) -> None:
    cfg = _alembic_cfg()
    command.downgrade(cfg, _PARENT)
    task_ids: list[uuid.UUID] = []
    try:
        started = now()
        with engine.begin() as conn:
            crowded, _ = seed_task_and_run(conn)
            single, _ = seed_task_and_run(conn)
            task_ids += [crowded, single]
            oldest = seed_walk(
                conn, crowded, status="paused", started_at=started - timedelta(hours=2)
            ).walk_id
            older = seed_walk(
                conn, crowded, status="running", started_at=started - timedelta(hours=1)
            ).walk_id
            newest = seed_walk(conn, crowded, status="running", started_at=started).walk_id
            child = seed_walk(conn, crowded, status="running", parent=older).walk_id
            alone = seed_walk(
                conn, single, status="running", started_at=started - timedelta(hours=3)
            ).walk_id

        command.upgrade(cfg, "head")

        with engine.connect() as conn:
            for walk_id in (oldest, older):
                status, ended_at = _status(conn, walk_id)
                assert status == "interrupted"
                assert ended_at is not None
            assert _status(conn, newest) == ("running", None)
            assert _status(conn, child) == ("running", None)
            assert _status(conn, alone) == ("running", None)
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            for task_id in task_ids:
                delete_task_data(conn, task_id)


def _catalogue(conn: Connection) -> dict[str, Any]:
    inspector = inspect(conn)
    return {
        table: (
            sorted(column["name"] for column in inspector.get_columns(table)),
            sorted(str(index["name"]) for index in inspector.get_indexes(table)),
            sorted(str(check["name"]) for check in inspector.get_check_constraints(table)),
        )
        for table in ("capability_run", "runs", "task_agent_transcript", *_NEW_TABLES)
    }


def _triggers(conn: Connection) -> set[str]:
    return set(
        conn.execute(
            text("SELECT tgname FROM pg_trigger WHERE tgname LIKE 'trg_%_access_notify'")
        ).scalars()
    )


@pytest.mark.slow
def test_the_round_trip_drops_everything_and_ends_queued_walks(engine: Engine) -> None:
    cfg = _alembic_cfg()
    task_ids: list[uuid.UUID] = []
    try:
        with engine.begin() as conn:
            task_id, _ = seed_task_and_run(conn)
            task_ids.append(task_id)
            queued = seed_walk(conn, task_id, status="queued").walk_id
            before = _catalogue(conn)
            assert _triggers(conn) == {"trg_task_access_notify", "trg_app_user_access_notify"}

        command.downgrade(cfg, _PARENT)
        with engine.connect() as conn:
            assert not set(inspect(conn).get_table_names()) & set(_NEW_TABLES)
            columns = {c["name"] for c in inspect(conn).get_columns("capability_run")}
            assert not columns & {"queue_payload", "claimed_by", "fence", "run_state"}
            assert _triggers(conn) == set()
            status = conn.execute(
                text("SELECT status, ended_at FROM capability_run WHERE capability_run_id = :id"),
                {"id": queued},
            ).one()
            assert status.status == "interrupted"
            assert status.ended_at is not None

        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            assert _catalogue(conn) == before
            assert _triggers(conn) == {"trg_task_access_notify", "trg_app_user_access_notify"}
            # The take-over writes the row, not the migration.
            assert conn.execute(text("SELECT count(*) FROM deploy_state")).scalar_one() == 0
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            for task_id in task_ids:
                delete_task_data(conn, task_id)


@pytest.fixture
def listener(engine: Engine) -> Iterator[psycopg.Connection]:
    dsn = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(f"LISTEN {_ACCESS_CHANNEL}")
        yield conn


def _notices(listener: psycopg.Connection) -> list[dict[str, object]]:
    return [
        json.loads(notice.payload)
        for notice in listener.notifies(timeout=0.5)
        if notice.channel == _ACCESS_CHANNEL
    ]


@pytest.mark.slow
def test_a_task_access_change_sends_a_notice_and_a_rename_does_not(
    engine: Engine, listener: psycopg.Connection
) -> None:
    with engine.begin() as conn:
        task_id, _ = seed_task_and_run(conn)
    try:
        with engine.begin() as conn:
            conn.execute(task.update().where(task.c.task_id == task_id).values(name="Renamed"))
        assert _notices(listener) == []

        with engine.begin() as conn:
            conn.execute(task.update().where(task.c.task_id == task_id).values(visibility="org"))
        assert _notices(listener) == [{"task_id": str(task_id)}]
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


@pytest.mark.slow
def test_a_person_access_change_sends_a_notice_and_a_name_change_does_not(
    engine: Engine, listener: psycopg.Connection
) -> None:
    user_id = f"access-notice-{uuid.uuid4()}"
    with engine.begin() as conn:
        conn.execute(
            app_user.insert().values(user_id=user_id, display_name="Person", created_at=now())
        )
    try:
        with engine.begin() as conn:
            conn.execute(
                app_user.update()
                .where(app_user.c.user_id == user_id)
                .values(display_name="Renamed")
            )
        assert _notices(listener) == []

        with engine.begin() as conn:
            conn.execute(
                app_user.update().where(app_user.c.user_id == user_id).values(is_admin=True)
            )
        assert _notices(listener) == [{"user_id": user_id}]
    finally:
        with engine.begin() as conn:
            conn.execute(app_user.delete().where(app_user.c.user_id == user_id))
