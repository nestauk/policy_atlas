"""The revision that lets a model job be the lookup of a missing paper."""

from __future__ import annotations

import uuid

import pytest
from alembic import command
from sqlalchemy import insert, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from policy_atlas.core.schema import model_job
from tests.conftest import _alembic_cfg
from tests.helpers import delete_task_data, seed_task_and_run

pytestmark = pytest.mark.slow

_PARENT = "2a16b6fcd0fe"


def _job(engine: Engine, task_id: uuid.UUID, kind: str) -> uuid.UUID:
    job_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            insert(model_job).values(
                job_id=job_id, task_id=task_id, kind=kind, status="pending", caller="user-1"
            )
        )
    return job_id


def test_the_round_trip_drops_paper_lookups_and_keeps_the_other_jobs(engine: Engine) -> None:
    cfg = _alembic_cfg()
    task_id: uuid.UUID | None = None
    try:
        with engine.begin() as conn:
            task_id, _ = seed_task_and_run(conn)
        _job(engine, task_id, "paper_lookup")
        upload = _job(engine, task_id, "upload")

        command.downgrade(cfg, _PARENT)
        with engine.connect() as conn:
            left = set(
                conn.execute(
                    select(model_job.c.job_id).where(model_job.c.task_id == task_id)
                ).scalars()
            )
        assert left == {upload}
        with pytest.raises(IntegrityError, match="ck_model_job_kind"):
            _job(engine, task_id, "paper_lookup")

        command.upgrade(cfg, "head")
        _job(engine, task_id, "paper_lookup")
    finally:
        command.upgrade(cfg, "head")
        if task_id is not None:
            with engine.begin() as conn:
                delete_task_data(conn, task_id)
