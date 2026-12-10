"""Routes that answer 202 at once and send a model call's result on the task's stream."""

from __future__ import annotations

import asyncio
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.engine import Engine

from policy_atlas.api import continuation, model_jobs, turn_lock
from policy_atlas.api.deps import get_agent_backend
from policy_atlas.core import events
from policy_atlas.core.schema import FEATURE_KEYS, model_job, task, worker
from policy_atlas.runtime.agent_backend import StubAgentBackend
from policy_atlas.runtime.agent_prompt import RouterCompileWire
from tests.api.resource_support import api_client, create_task, task_agent_turn
from tests.api.test_continuation_protocol import _park_walk
from tests.api.test_sse import _api_session, _caught_up, _cleanup


class _HeldAgent(StubAgentBackend):
    """A stub agent whose compile waits until the test lets it go."""

    def __init__(self) -> None:
        super().__init__(route_responses=RouterCompileWire(fragments=[], summary="Nothing."))
        self.release = threading.Event()

    def route(self, utterance: str, pause_context: dict[str, Any], **kwargs: Any) -> Any:
        """Wait for the test, then compile as the stub does."""
        assert self.release.wait(timeout=30)
        return super().route(utterance, pause_context, **kwargs)


def _own(engine: Engine, task_id: uuid.UUID, owner_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(update(task).where(task.c.task_id == task_id).values(owner_user_id=owner_id))


def test_a_free_text_compile_answers_202_before_the_model_and_its_frame_names_the_job(
    engine: Engine, tmp_path: Path
) -> None:
    """The route answers while the model call is held; ``checkin.compiled`` follows it."""
    agent = _HeldAgent()

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path, overrides={get_agent_backend: lambda: agent}) as api:
                parked, _scope, _run, check_in_id = await asyncio.to_thread(_park_walk, engine)
                task_id = parked
                _own(engine, parked, api.owner_id)
                stream = await api.open_stream(parked)
                await _caught_up(stream)
                answered = await api.client.post(
                    f"/api/v1/tasks/{task_id}/check-ins/{check_in_id}/response",
                    headers=api.owner_headers,
                    json={"kind": "free_text", "text": "search again"},
                )
                assert answered.status_code == 202, answered.text
                job_id = answered.json()["job_id"]
                agent.release.set()
                items = await stream.collect_until(lambda item: item.event == "checkin.compiled")
                await stream.aclose()
                assert items[-1].data is not None
                assert items[-1].data["job_id"] == job_id
                assert items[-1].data["check_in_id"] == str(check_in_id)
                assert "render" not in items[-1].data
        finally:
            agent.release.set()
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_the_compiled_answer_is_read_by_its_caller_only(engine: Engine, tmp_path: Path) -> None:
    """The owner-only ``GET …/compile/{job_id}`` returns the render and token; others get 404."""
    agent = _HeldAgent()
    agent.release.set()

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path, overrides={get_agent_backend: lambda: agent}) as api:
                parked, _scope, _run, check_in_id = await asyncio.to_thread(_park_walk, engine)
                task_id = parked
                _own(engine, parked, api.owner_id)
                stream = await api.open_stream(parked)
                await _caught_up(stream)
                answered = await api.client.post(
                    f"/api/v1/tasks/{task_id}/check-ins/{check_in_id}/response",
                    headers=api.owner_headers,
                    json={"kind": "free_text", "text": "search again"},
                )
                job_id = answered.json()["job_id"]
                await stream.collect_until(lambda item: item.event == "checkin.compiled")
                await stream.aclose()
                url = f"/api/v1/tasks/{task_id}/check-ins/{check_in_id}/compile/{job_id}"
                mine = await api.client.get(url, headers=api.owner_headers)
                theirs = await api.client.get(url, headers=api.other_headers)
                assert mine.status_code == 200, mine.text
                assert mine.json()["render"] and mine.json()["confirm_token"]
                assert theirs.status_code == 404
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_a_confirm_reads_the_compile_from_its_stored_job_and_uses_the_token_once(
    engine: Engine,
) -> None:
    """A confirm needs nothing from the process that compiled: the job row carries it all."""
    task_id: uuid.UUID | None = None
    try:
        task_id, _scope, _run, check_in_id = _park_walk(engine)
        job_id = model_jobs.create(
            engine,
            task_id=task_id,
            kind="compile",
            caller="user-1",
            owner_process=uuid.uuid4(),
            subject_id=check_in_id,
        )
        agent = _HeldAgent()
        agent.release.set()
        model_jobs.run(
            engine,
            job_id,
            lambda: continuation.compile_free_text(
                engine, agent, task_id=task_id, check_in_id=check_in_id, text="search again"
            ).stored,
        )
        with engine.connect() as conn:
            token = conn.execute(
                select(model_job.c.result).where(model_job.c.job_id == job_id)
            ).scalar_one()["confirm_token"]

        def confirm() -> object:
            assert task_id is not None
            return continuation.confirm_free_text(
                engine,
                task_id=task_id,
                check_in_id=check_in_id,
                confirm_token=token,
                apply=False,
                actor="user-1",
            )

        assert confirm() is None
        with pytest.raises(continuation.ConfirmTokenExpiredError):
            confirm()
    finally:
        _cleanup(engine, task_id)


def test_the_sweep_fails_a_job_whose_process_lost_its_heartbeat(engine: Engine) -> None:
    """A pending job of a process with an old heartbeat ends ``lost`` with its failure event."""
    task_id: uuid.UUID | None = None
    dead, live = uuid.uuid4(), uuid.uuid4()
    try:
        task_id, _scope, _run, check_in_id = _park_walk(engine)
        with engine.begin() as conn:
            conn.execute(
                insert(worker),
                [
                    {
                        "worker_id": dead,
                        "kind": "api",
                        "runs_walks": False,
                        "release": 0,
                        "heartbeat_at": datetime.now(UTC) - timedelta(minutes=5),
                    },
                    {
                        "worker_id": live,
                        "kind": "api",
                        "runs_walks": False,
                        "release": 0,
                        "heartbeat_at": datetime.now(UTC),
                    },
                ],
            )
        lost = model_jobs.create(
            engine,
            task_id=task_id,
            kind="compile",
            caller="user-1",
            owner_process=dead,
            subject_id=check_in_id,
        )
        running = model_jobs.create(
            engine,
            task_id=task_id,
            kind="compile",
            caller="user-1",
            owner_process=live,
            subject_id=check_in_id,
        )
        model_jobs.sweep_lost(engine, lease_s=60)
        with engine.connect() as conn:
            statuses = {
                row.job_id: row.status
                for row in conn.execute(
                    select(model_job.c.job_id, model_job.c.status).where(
                        model_job.c.task_id == task_id
                    )
                )
            }
            failed = [
                event["payload"]
                for event in events.read(conn, task_id)
                if event["event_type"] == "checkin.compile_failed"
            ]
        assert statuses == {lost: "failed", running: "pending"}
        assert failed == [
            {"job_id": str(lost), "check_in_id": str(check_in_id), "code": model_jobs.LOST}
        ]
    finally:
        with engine.begin() as conn:
            conn.execute(worker.delete().where(worker.c.worker_id.in_([dead, live])))
        _cleanup(engine, task_id)


def test_a_theory_review_answers_202_and_the_stream_shows_it_start_and_end(
    engine: Engine, tmp_path: Path
) -> None:
    """``toc.review_changed`` goes true when the review is accepted and false when it ends."""

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path, features_on=frozenset(FEATURE_KEYS)) as api:
                created = await api.client.post(
                    "/api/v1/tasks",
                    headers=api.owner_headers,
                    json={"name": "T", "question": "Q?", "capability": "theory_of_change"},
                )
                assert created.status_code == 201, created.text
                task_id = uuid.UUID(created.json()["task_id"])
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                answered = await api.client.post(
                    f"/api/v1/tasks/{task_id}/toc/review", headers=api.owner_headers
                )
                assert answered.status_code == 202, answered.text
                assert answered.json()["job_id"]
                items = await stream.collect_until(
                    lambda item: item.event == "toc.review_changed"
                    and item.data is not None
                    and item.data["reviewing"] is False
                )
                await stream.aclose()
                changes = [item.data for item in items if item.event == "toc.review_changed"]
                assert [change["reviewing"] for change in changes if change] == [True, False]
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_a_turn_is_refused_while_another_process_holds_the_tasks_turn_lock(
    tmp_path: Path,
) -> None:
    """The turn lock lives in the database, so a turn running elsewhere refuses this one."""
    with api_client(tmp_path) as (client, owner, _other):
        task_id = create_task(client, owner)
        held = turn_lock.try_hold(cast(Any, client.app).state.engine, uuid.UUID(task_id))
        assert held is not None
        try:
            refused = task_agent_turn(client, owner, task_id, "Hello")
        finally:
            held.release()
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "task_agent_turn_in_progress"
