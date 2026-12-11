"""A Task Agent turn whose process died is ended ``lost`` by the sweep."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import insert, select
from sqlalchemy.engine import Engine

from policy_atlas.api import model_jobs
from policy_atlas.core.schema import event_log, task_agent_transcript, worker
from tests.api.org_support import make_task, seeded
from tests.helpers import delete_task_data


def _turn(task_id: uuid.UUID, index: int, owner_process: uuid.UUID) -> dict[str, object]:
    return {
        "id": uuid.uuid4(),
        "task_id": task_id,
        "client_turn_id": uuid.uuid4(),
        "turn_index": index,
        "user_message": "Narrow it to housing",
        "suggestions": [],
        "status": "pending",
        "created_at": datetime.now(UTC),
        "caller": "user-1",
        "owner_process": owner_process,
    }


def test_the_sweep_fails_a_pending_turn_whose_process_lost_its_heartbeat(engine: Engine) -> None:
    """The dead process's turn ends ``failed`` with ``agent_turn.failed`` code ``lost``."""
    dead, live = uuid.uuid4(), uuid.uuid4()
    with seeded(engine) as conn:
        task_id = make_task(conn, owner_user_id=f"owner-{uuid.uuid4()}")
        conn.execute(
            insert(worker),
            [
                {
                    "worker_id": process,
                    "kind": "api",
                    "runs_walks": False,
                    "release": 0,
                    "heartbeat_at": datetime.now(UTC) - age,
                }
                for process, age in ((dead, timedelta(minutes=5)), (live, timedelta(0)))
            ],
        )
        lost, kept = _turn(task_id, 0, dead), _turn(task_id, 1, live)
        conn.execute(insert(task_agent_transcript), [lost, kept])
    try:
        assert model_jobs.sweep_lost(engine, lease_s=60) >= 1
        with engine.connect() as conn:
            statuses: dict[int, str] = {
                row.turn_index: row.status
                for row in conn.execute(
                    select(task_agent_transcript.c.turn_index, task_agent_transcript.c.status)
                    .where(task_agent_transcript.c.task_id == task_id)
                )
            }
            failures = conn.execute(
                select(event_log.c.payload)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.event_type == "agent_turn.failed")
            ).scalars().all()
        assert statuses == {0: "failed", 1: "pending"}
        assert failures == [
            {
                "client_turn_id": str(lost["client_turn_id"]),
                "turn_index": 0,
                "code": "lost",
                "message": None,
            }
        ]
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)
            conn.execute(worker.delete().where(worker.c.worker_id.in_((dead, live))))
