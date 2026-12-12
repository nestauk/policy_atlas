"""A Task Agent turn whose process died is ended ``lost`` by the sweep, and stays ended."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from fastapi import FastAPI
from sqlalchemy import insert, select, update
from sqlalchemy.engine import Engine

from policy_atlas.api import model_jobs, turn_lock
from policy_atlas.api.deps import get_task_agent_backend
from policy_atlas.core.schema import event_log, task_agent_transcript, worker
from tests.api.org_support import make_task, seeded
from tests.api.resource_support import api_client, create_task
from tests.api.sweeper_support import sweeper
from tests.api.test_task_agent_stream import GatedTaskAgent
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
        with sweeper(engine) as own:
            assert model_jobs.sweep_lost(engine, own) >= 1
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


def test_a_process_whose_own_heartbeat_streak_is_broken_sweeps_nothing(engine: Engine) -> None:
    """After an outage the sweeper renews its own heartbeat before it judges any other process."""
    dead = uuid.uuid4()
    with seeded(engine) as conn:
        task_id = make_task(conn, owner_user_id=f"owner-{uuid.uuid4()}")
        conn.execute(
            insert(worker).values(
                worker_id=dead,
                kind="api",
                runs_walks=False,
                release=0,
                heartbeat_at=datetime.now(UTC) - timedelta(minutes=5),
            )
        )
        conn.execute(insert(task_agent_transcript).values(_turn(task_id, 0, dead)))
    try:
        with sweeper(engine, streak=False) as own:
            assert model_jobs.sweep_lost(engine, own) == 0
        with engine.connect() as conn:
            status = conn.execute(
                select(task_agent_transcript.c.status)
                .where(task_agent_transcript.c.task_id == task_id)
            ).scalar_one()
        assert status == "pending"
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)
            conn.execute(worker.delete().where(worker.c.worker_id == dead))


def _wait_for(check: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def test_a_turn_the_sweep_failed_is_not_completed_by_its_late_reply(
    engine: Engine, tmp_path: Path
) -> None:
    """The turn's process is judged dead while its planner still runs: the failure stands."""
    agent = GatedTaskAgent()
    with api_client(tmp_path, {get_task_agent_backend: lambda: agent}) as (client, owner, _):
        task_id = uuid.UUID(create_task(client, owner))
        turn = uuid.uuid4()
        try:
            accepted = client.post(
                f"/api/v1/tasks/{task_id}/task-agent-turns",
                headers=owner,
                json={"message": "How can cities reduce heat risk?", "client_turn_id": str(turn)},
            )
            assert accepted.status_code == 202, accepted.text

            def reply_started() -> bool:
                with engine.connect() as conn:
                    return bool(
                        conn.execute(
                            select(task_agent_transcript.c.reply)
                            .where(task_agent_transcript.c.task_id == task_id)
                        ).scalar_one_or_none()
                    )

            _wait_for(reply_started)
            # The process running the turn looks dead, as after a database outage.
            with engine.begin() as conn:
                conn.execute(
                    update(worker)
                    .where(worker.c.worker_id == cast(FastAPI, client.app).state.worker.worker_id)
                    .values(heartbeat_at=datetime.now(UTC) - timedelta(minutes=5))
                )
            with sweeper(engine) as own:
                assert model_jobs.sweep_lost(engine, own) >= 1
            agent.release.set()

            def turn_lock_free() -> bool:
                lock = turn_lock.try_hold(engine, task_id)
                if lock is not None:
                    lock.release()
                return lock is not None

            _wait_for(turn_lock_free)
        finally:
            agent.release.set()
        with engine.connect() as conn:
            status = conn.execute(
                select(task_agent_transcript.c.status)
                .where(task_agent_transcript.c.task_id == task_id)
            ).scalar_one()
            ends = conn.execute(
                select(event_log.c.event_type, event_log.c.payload)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.event_type.like("agent_turn.%"))
            ).all()
    assert status == "failed"
    assert [(event, payload["code"]) for event, payload in ends] == [("agent_turn.failed", "lost")]
