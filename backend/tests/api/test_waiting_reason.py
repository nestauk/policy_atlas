"""Why a queued run waits: the day's token limit is named only for a run it holds back."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine

from policy_atlas.api.routers.common import task_outs
from policy_atlas.api.routers.runs import queued_run_out
from policy_atlas.core.schema import task
from tests.runtime.test_token_guard import _CAP, _today, capped
from tests.runtime.test_worker import _queue, _row, _worker, quiet_queue

__all__ = ["capped", "quiet_queue"]


@pytest.mark.usefixtures("capped")
def test_above_the_share_only_a_new_start_says_token_limit(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    made = _worker(engine)
    try:
        queued_again = _queue(engine, quiet_queue, payload={"v": 1, "continuation": {}})
        new_start = _queue(engine, quiet_queue)
        _today(engine, int(_CAP * 0.9))
        with engine.connect() as conn:
            reasons = [
                queued_run_out(
                    conn, task_id=_row(engine, run)["task_id"], capability_run_id=run
                ).waiting_reason
                for run in (queued_again, new_start)
            ]
        assert reasons == [None, "token_limit"]
    finally:
        made.stop()


@pytest.mark.usefixtures("capped")
def test_above_the_share_the_task_list_names_the_token_limit_only_for_a_new_start(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    made = _worker(engine)
    try:
        queued_again = _queue(engine, quiet_queue, payload={"v": 1, "continuation": {}})
        new_start = _queue(engine, quiet_queue)
        _today(engine, int(_CAP * 0.9))
        task_ids = [_row(engine, run)["task_id"] for run in (queued_again, new_start)]
        with engine.connect() as conn:
            rows = {
                row["task_id"]: row
                for row in conn.execute(select(task).where(task.c.task_id.in_(task_ids)))
                .mappings()
                .all()
            }
            listed = task_outs(
                conn,
                [rows[task_id] for task_id in task_ids],
                user_id="someone",
                owner_displays=dict.fromkeys(task_ids),
                project_ids={task_id: [] for task_id in task_ids},
                links={task_id: [] for task_id in task_ids},
            )
        reasons = [
            (out.active_run.waiting_reason if out.active_run else "none")
            for out in listed
        ]
        assert reasons == [None, "token_limit"]
    finally:
        made.stop()
