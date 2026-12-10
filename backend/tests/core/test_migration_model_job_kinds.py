"""The revision that lets a model job be an option's design or the read of an upload."""

from __future__ import annotations

import uuid

import pytest
from alembic import command
from sqlalchemy import insert, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from policy_atlas.core.schema import model_job
from tests.conftest import _alembic_cfg
from tests.helpers import delete_task_data, seed_task_and_run

_PARENT = "b7d41e0c9a15"


def _job(engine: Engine, task_id: uuid.UUID, kind: str) -> uuid.UUID:
    job_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            insert(model_job).values(
                job_id=job_id, task_id=task_id, kind=kind, status="pending", caller="user-1"
            )
        )
    return job_id


def test_the_round_trip_refuses_a_pending_new_job_then_drops_ended_ones(engine: Engine) -> None:
    cfg = _alembic_cfg()
    task_id: uuid.UUID | None = None
    try:
        with engine.begin() as conn:
            task_id, _ = seed_task_and_run(conn)
        upload = _job(engine, task_id, "upload")
        design = _job(engine, task_id, "option_design")
        review = _job(engine, task_id, "review")

        with pytest.raises(RuntimeError, match="still running"):
            command.downgrade(cfg, _PARENT)

        with engine.begin() as conn:
            conn.execute(
                update(model_job)
                .where(model_job.c.job_id.in_([upload, design]))
                .values(status="completed")
            )
        command.downgrade(cfg, _PARENT)
        with engine.connect() as conn:
            left = set(
                conn.execute(
                    select(model_job.c.job_id).where(model_job.c.task_id == task_id)
                ).scalars()
            )
        assert left == {review}
        with pytest.raises(IntegrityError, match="ck_model_job_kind"):
            _job(engine, task_id, "upload")

        command.upgrade(cfg, "head")
        _job(engine, task_id, "upload")
        _job(engine, task_id, "option_design")
    finally:
        command.upgrade(cfg, "head")
        if task_id is not None:
            with engine.begin() as conn:
                delete_task_data(conn, task_id)
