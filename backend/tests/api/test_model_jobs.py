"""Routes that answer 202 at once and send a model call's result on the task's stream."""

from __future__ import annotations

import asyncio
import base64
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import openai
import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.engine import Engine

from policy_atlas.api import continuation, model_jobs, turn_lock
from policy_atlas.api.app import ApiConflict
from policy_atlas.api.deps import get_agent_backend, get_runner_backends, get_upload_store
from policy_atlas.api.routers import sse
from policy_atlas.core import events
from policy_atlas.core.schema import (
    FEATURE_KEYS,
    event_log,
    longlist_result,
    model_job,
    option,
    task,
    task_upload,
    worker,
)
from policy_atlas.core.uploads import LocalUploadStore
from policy_atlas.options_scoping.scoping_backend import StubLonglistBackend
from policy_atlas.options_scoping.shortlist.shortlist_note_prompt import ShortlistNoteWire
from policy_atlas.runtime.agent_backend import StubAgentBackend
from policy_atlas.runtime.agent_prompt import RouterCompileWire
from policy_atlas.runtime.option_design_prompt import OptionDesignWire
from policy_atlas.runtime.runner import RunnerBackends
from policy_atlas.theory_of_change.backend import StubTocBackend
from tests.api.org_support import make_task, seeded
from tests.api.resource_support import (
    api_client,
    create_task,
    delete_committed_tasks,
    task_agent_turn,
)
from tests.api.sweeper_support import sweeper
from tests.api.test_continuation_protocol import _park_walk
from tests.api.test_longlist_routes import _build, _design_backend
from tests.api.test_sse import _api_session, _caught_up, _cleanup
from tests.runtime.test_runner import _runner_backends

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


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


class _FailingAgent(StubAgentBackend):
    """A stub agent whose compile fails as a model call would."""

    def route(self, utterance: str, pause_context: dict[str, Any], **kwargs: Any) -> Any:
        """Fail the compile."""
        raise RuntimeError("the model gave no compile")


def test_a_compile_whose_model_call_fails_sends_the_failure_frame(
    engine: Engine, tmp_path: Path
) -> None:
    """``checkin.compile_failed`` names the job and the check-in and carries ``model_failed``."""
    agent = _FailingAgent()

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
                items = await stream.collect_until(
                    lambda item: item.event in ("checkin.compiled", "checkin.compile_failed")
                )
                await stream.aclose()
                assert items[-1].event == "checkin.compile_failed"
                assert items[-1].data is not None
                assert {
                    key: items[-1].data[key] for key in ("job_id", "check_in_id", "code", "message")
                } == {
                    "job_id": answered.json()["job_id"],
                    "check_in_id": str(check_in_id),
                    "code": "model_failed",
                    "message": None,
                }
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


_ROLE_ARN = "arn:aws:iam::123456789012:role/policy-atlas-task"


class _RefusedByProviderAgent(StubAgentBackend):
    """A stub agent whose compile the model provider refuses, naming the cloud role."""

    def route(self, utterance: str, pause_context: dict[str, Any], **kwargs: Any) -> Any:
        """Fail the compile as a provider authorisation failure does."""
        request = httpx.Request("POST", "https://bedrock.example.test/v1/responses")
        raise openai.PermissionDeniedError(
            f"User: {_ROLE_ARN} is not authorized to perform: bedrock:InvokeModel",
            response=httpx.Response(403, request=request),
            body={"code": "AccessDeniedException", "message": f"{_ROLE_ARN} denied"},
        )


def test_a_provider_failure_sends_model_failed_and_none_of_the_providers_text(
    engine: Engine, tmp_path: Path
) -> None:
    """The failure frame and the stored event carry ``model_failed`` and no message."""
    agent = _RefusedByProviderAgent()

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
                items = await stream.collect_until(
                    lambda item: item.event in ("checkin.compiled", "checkin.compile_failed")
                )
                await stream.aclose()
                assert items[-1].data is not None
                assert (items[-1].data["code"], items[-1].data["message"]) == (
                    "model_failed",
                    None,
                )
                with engine.connect() as conn:
                    stored = conn.execute(
                        select(event_log.c.payload)
                        .where(event_log.c.task_id == task_id)
                        .where(event_log.c.event_type == "checkin.compile_failed")
                    ).scalar_one()
                assert (stored["code"], stored["message"]) == ("model_failed", None)
                assert "arn:aws" not in str(stored) and "arn:aws" not in str(items[-1].data)
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_a_job_that_raises_the_apis_own_error_carries_its_code_and_message(
    engine: Engine,
) -> None:
    """An ``ApiConflict`` is written for the person: its code and message reach the frame."""
    with seeded(engine) as conn:
        task_id = make_task(conn, owner_user_id=f"owner-{uuid.uuid4()}")
    try:
        job_id = model_jobs.create(
            engine, task_id=task_id, kind="compile", caller="user-1", owner_process=uuid.uuid4()
        )

        def work() -> None:
            raise ApiConflict("already_answered", "this check-in is already answered")

        model_jobs.run(engine, job_id, work)
        with engine.connect() as conn:
            stored = conn.execute(
                select(event_log.c.payload)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.event_type == "checkin.compile_failed")
            ).scalar_one()
        assert (stored["code"], stored["message"]) == (
            "already_answered",
            "this check-in is already answered",
        )
    finally:
        _cleanup(engine, task_id)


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
        with sweeper(engine) as own:
            model_jobs.sweep_lost(engine, own)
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
            {
                "job_id": str(lost),
                "check_in_id": str(check_in_id),
                "code": model_jobs.LOST,
                "message": None,
            }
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
                assert changes[-1] is not None and changes[-1]["code"] is None
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


class _HeldReview(StubTocBackend):
    """A stub Theory of change backend whose review waits until the test lets it go."""

    def __init__(self) -> None:
        super().__init__()
        self.called = threading.Event()
        self.release = threading.Event()

    def review(self, **kwargs: Any) -> Any:
        """Say the call started, wait for the test, then review as the stub does."""
        self.called.set()
        assert self.release.wait(timeout=30)
        return super().review(**kwargs)


def test_a_theory_review_answers_202_while_its_model_call_is_held(
    engine: Engine, tmp_path: Path
) -> None:
    """The 202 and the review's start frame come before the call ends; the end frame after."""
    from policy_atlas.runtime.agent import persist_approved_plan
    from tests.theory_of_change.test_walks import toc_plan

    toc = _HeldReview()

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(
                tmp_path,
                overrides={get_runner_backends: lambda: RunnerBackends(toc=toc)},
                features_on=frozenset(FEATURE_KEYS),
            ) as api:
                created = await api.client.post(
                    "/api/v1/tasks",
                    headers=api.owner_headers,
                    json={"name": "T", "question": "Q?", "capability": "theory_of_change"},
                )
                assert created.status_code == 201, created.text
                task_id = uuid.UUID(created.json()["task_id"])
                with engine.begin() as conn:
                    persist_approved_plan(conn, task_id=task_id, plan=toc_plan())
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                answered = await api.client.post(
                    f"/api/v1/tasks/{task_id}/toc/review", headers=api.owner_headers
                )
                assert answered.status_code == 202, answered.text
                started = await stream.collect_until(
                    lambda item: item.event == "toc.review_changed"
                )
                assert started[-1].data is not None and started[-1].data["reviewing"] is True
                assert await asyncio.to_thread(toc.called.wait, 30)
                toc.release.set()
                ended = await stream.collect_until(
                    lambda item: item.event == "toc.review_changed"
                )
                await stream.aclose()
                assert ended[-1].data is not None
                assert (ended[-1].data["reviewing"], ended[-1].data["code"]) == (False, None)
        finally:
            toc.release.set()
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_a_theory_review_that_fails_ends_with_its_code(engine: Engine, tmp_path: Path) -> None:
    """The review's end frame carries the failure's code, so the page can say it did not finish."""
    from policy_atlas.runtime.agent import persist_approved_plan
    from tests.theory_of_change.test_walks import toc_plan

    toc = StubTocBackend({"review": [RuntimeError("the model gave no review")]})

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(
                tmp_path,
                overrides={get_runner_backends: lambda: RunnerBackends(toc=toc)},
                features_on=frozenset(FEATURE_KEYS),
            ) as api:
                created = await api.client.post(
                    "/api/v1/tasks",
                    headers=api.owner_headers,
                    json={"name": "T", "question": "Q?", "capability": "theory_of_change"},
                )
                assert created.status_code == 201, created.text
                task_id = uuid.UUID(created.json()["task_id"])
                with engine.begin() as conn:
                    persist_approved_plan(conn, task_id=task_id, plan=toc_plan())
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                answered = await api.client.post(
                    f"/api/v1/tasks/{task_id}/toc/review", headers=api.owner_headers
                )
                assert answered.status_code == 202, answered.text
                items = await stream.collect_until(
                    lambda item: item.event == "toc.review_changed"
                    and item.data is not None
                    and item.data["reviewing"] is False
                )
                await stream.aclose()
                started, ended = [item.data for item in items if item.event == "toc.review_changed"]
                assert started is not None and ended is not None
                assert (started["code"], ended["code"]) == (None, "model_failed")
                assert ended["message"] is None
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_the_sweep_ends_a_lost_theory_review_with_lost(engine: Engine) -> None:
    """A lost review ends with the review's end event, carrying ``lost``."""
    task_id: uuid.UUID | None = None
    dead = uuid.uuid4()
    try:
        task_id, _scope, _run, _check_in = _park_walk(engine)
        with engine.begin() as conn:
            conn.execute(
                insert(worker).values(
                    worker_id=dead,
                    kind="api",
                    runs_walks=False,
                    release=0,
                    heartbeat_at=datetime.now(UTC) - timedelta(minutes=5),
                )
            )
        model_jobs.create(
            engine, task_id=task_id, kind="review", caller="user-1", owner_process=dead
        )
        with sweeper(engine) as own:
            model_jobs.sweep_lost(engine, own)
        with engine.connect() as conn:
            rows = sse._event_rows(conn, task_id=task_id, after=0, through=None)
            frames = sse._map_rows(conn, task_id=task_id, rows=rows, through=None)
        ended = [frame for frame in frames if frame["type"] == "toc.review_changed"]
        assert [(f["reviewing"], f["code"], f["message"]) for f in ended] == [
            (False, model_jobs.LOST, None)
        ]
    finally:
        with engine.begin() as conn:
            conn.execute(worker.delete().where(worker.c.worker_id == dead))
        _cleanup(engine, task_id)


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


def test_the_sweep_ends_a_lost_plan_patch_with_lost(engine: Engine) -> None:
    """A lost plan edit ends with ``plan.patch_failed`` carrying ``lost``."""
    task_id: uuid.UUID | None = None
    dead = uuid.uuid4()
    try:
        task_id, _scope, _run, _check_in = _park_walk(engine)
        with engine.begin() as conn:
            conn.execute(
                insert(worker).values(
                    worker_id=dead,
                    kind="api",
                    runs_walks=False,
                    release=0,
                    heartbeat_at=datetime.now(UTC) - timedelta(minutes=5),
                )
            )
        lost = model_jobs.create(
            engine, task_id=task_id, kind="plan_patch", caller="user-1", owner_process=dead
        )
        with sweeper(engine) as own:
            model_jobs.sweep_lost(engine, own)
        with engine.connect() as conn:
            rows = sse._event_rows(conn, task_id=task_id, after=0, through=None)
            frames = sse._map_rows(conn, task_id=task_id, rows=rows, through=None)
        failed = [frame for frame in frames if frame["type"] == "plan.patch_failed"]
        assert [(f["job_id"], f["code"], f["message"]) for f in failed] == [
            (str(lost), model_jobs.LOST, None)
        ]
    finally:
        with engine.begin() as conn:
            conn.execute(worker.delete().where(worker.c.worker_id == dead))
        _cleanup(engine, task_id)


class _HeldDesign(StubAgentBackend):
    """A stub agent whose option design waits until the test lets it go, or fails."""

    def __init__(self, *, fail: bool = False) -> None:
        super().__init__()
        self.designer = _design_backend()
        self.release = threading.Event()
        self.fail = fail

    def propose_option_design(self, words: str, **kwargs: Any) -> OptionDesignWire:
        """Wait for the test, then design as the stub does (or fail)."""
        assert self.release.wait(timeout=30)
        if self.fail:
            raise RuntimeError("the model gave no design")
        return self.designer.propose_option_design(words, **kwargs)


class _HeldToc(StubTocBackend):
    """A stub Theory of change backend whose diagram read waits for the test."""

    def __init__(self, *, theory: bool = True) -> None:
        super().__init__()
        self.release = threading.Event()
        self.theory = theory

    def import_theory(self, *, pages: list[str]) -> Any:
        """Wait for the test, then read as the stub does (or see no theory)."""
        assert self.release.wait(timeout=30)
        response, usage = super().import_theory(pages=pages)
        return response.model_copy(update={"is_theory_of_change": self.theory}), usage


def test_an_option_add_answers_202_before_the_design_and_its_frame_names_the_option(
    engine: Engine, tmp_path: Path
) -> None:
    """The add answers while the design is held; ``option.designed`` names the stored option."""
    agent = _HeldDesign()
    overrides: dict[Callable[..., object], Callable[..., object]] = {
        get_agent_backend: lambda: agent,
        get_runner_backends: _runner_backends,
    }

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path, overrides=overrides) as api:
                built = await asyncio.to_thread(_build, engine, owner=api.owner_id, linked=False)
                task_id = built.task_id
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                answered = await api.client.post(
                    f"/api/v1/tasks/{task_id}/options",
                    headers=api.owner_headers,
                    json={"text": "pay employers to hire young people"},
                )
                assert answered.status_code == 202, answered.text
                job_id = answered.json()["job_id"]
                agent.release.set()
                items = await stream.collect_until(lambda item: item.event == "option.designed")
                await stream.aclose()
                frame = items[-1].data
                assert frame is not None and frame["job_id"] == job_id
                with engine.connect() as conn:
                    stored = conn.execute(
                        select(option.c.name, option.c.origin).where(
                            option.c.option_id == uuid.UUID(frame["option_id"])
                        )
                    ).one()
                assert tuple(stored) == ("Wage subsidy", "added_by_you")
        finally:
            agent.release.set()
            if task_id is not None:
                delete_committed_tasks(engine, [task_id])

    asyncio.run(exercise())


def test_an_option_whose_design_fails_sends_the_failure_frame_and_adds_nothing(
    engine: Engine, tmp_path: Path
) -> None:
    agent = _HeldDesign(fail=True)
    agent.release.set()
    overrides: dict[Callable[..., object], Callable[..., object]] = {
        get_agent_backend: lambda: agent,
        get_runner_backends: _runner_backends,
    }

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(tmp_path, overrides=overrides) as api:
                built = await asyncio.to_thread(_build, engine, owner=api.owner_id, linked=False)
                task_id = built.task_id
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                answered = await api.client.post(
                    f"/api/v1/tasks/{task_id}/options",
                    headers=api.owner_headers,
                    json={"text": "pay employers to hire young people"},
                )
                assert answered.status_code == 202, answered.text
                items = await stream.collect_until(
                    lambda item: item.event == "option.design_failed"
                )
                await stream.aclose()
                assert items[-1].data is not None
                assert items[-1].data["job_id"] == answered.json()["job_id"]
                assert items[-1].data["code"] == "model_failed"
                # The message the add's error answer gave before it answered 202.
                assert items[-1].data["message"] == (
                    "Policy Atlas could not read a design from those words; try again"
                )
                with engine.connect() as conn:
                    names = set(
                        conn.execute(
                            select(option.c.name).where(option.c.task_id == task_id)
                        ).scalars()
                    )
                assert names == set(built.options)
        finally:
            if task_id is not None:
                delete_committed_tasks(engine, [task_id])

    asyncio.run(exercise())


async def _toc_upload(api: Any) -> tuple[uuid.UUID, Any, Any]:
    created = await api.client.post(
        "/api/v1/tasks",
        headers=api.owner_headers,
        json={"name": "Mine", "question": "My own theory", "capability": "theory_of_change"},
    )
    assert created.status_code == 201, created.text
    task_id = uuid.UUID(created.json()["task_id"])
    stream = await api.open_stream(task_id)
    await _caught_up(stream)
    answered = await api.client.post(
        f"/api/v1/tasks/{task_id}/toc/uploads",
        headers=api.owner_headers,
        json={
            "file_name": "theory.png",
            "content_type": "image/png",
            "data_base64": base64.b64encode(PNG).decode(),
        },
    )
    return task_id, stream, answered


def _toc_overrides(toc: StubTocBackend, folder: Path) -> dict[Any, Any]:
    return {
        get_runner_backends: lambda: RunnerBackends(toc=toc),
        get_upload_store: lambda: LocalUploadStore(folder),
    }


def test_an_upload_answers_202_before_the_read_and_its_frame_carries_the_counts(
    engine: Engine, tmp_path: Path
) -> None:
    """The upload answers while the read is held; ``toc.upload_read`` follows with the counts."""
    toc = _HeldToc()

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(
                tmp_path,
                overrides=_toc_overrides(toc, tmp_path / "store"),
                features_on=frozenset(FEATURE_KEYS),
            ) as api:
                task_id, stream, answered = await _toc_upload(api)
                assert answered.status_code == 202, answered.text
                accepted = answered.json()
                toc.release.set()
                items = await stream.collect_until(lambda item: item.event == "toc.upload_read")
                await stream.aclose()
                assert items[-1].data is not None
                frame = {key: items[-1].data[key] for key in ("job_id", "upload_id", "answered")}
                assert frame == {**accepted, "answered": False}
                assert items[-1].data["counts"]["boxes"] == 3
                listed = await api.client.get(
                    f"/api/v1/tasks/{task_id}/toc/uploads", headers=api.owner_headers
                )
                assert listed.json() == [
                    {"upload_id": accepted["upload_id"], "file_name": "theory.png"}
                ]
        finally:
            toc.release.set()
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_an_upload_that_is_not_a_theory_sends_the_failure_frame_and_is_removed(
    engine: Engine, tmp_path: Path
) -> None:
    toc = _HeldToc(theory=False)
    toc.release.set()

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(
                tmp_path,
                overrides=_toc_overrides(toc, tmp_path / "store"),
                features_on=frozenset(FEATURE_KEYS),
            ) as api:
                task_id, stream, answered = await _toc_upload(api)
                assert answered.status_code == 202, answered.text
                items = await stream.collect_until(lambda item: item.event == "toc.upload_failed")
                await stream.aclose()
                assert items[-1].data is not None
                assert items[-1].data == {
                    **answered.json(),
                    "code": "upload_not_theory",
                    "message": "This does not look like a theory of change diagram.",
                    "sequence": items[-1].data["sequence"],
                    "occurred_at": items[-1].data["occurred_at"],
                    "type": "toc.upload_failed",
                }
                with engine.connect() as conn:
                    left = conn.execute(
                        select(task_upload.c.upload_id).where(task_upload.c.task_id == task_id)
                    ).all()
                assert left == []
        finally:
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_the_sweep_fails_a_lost_option_design_and_a_lost_upload_read(engine: Engine) -> None:
    """Each new kind ends ``lost`` with its own failure event, naming what the frame needs."""
    task_id: uuid.UUID | None = None
    dead = uuid.uuid4()
    upload_id = uuid.uuid4()
    try:
        task_id, _scope, _run, _check_in = _park_walk(engine)
        with engine.begin() as conn:
            conn.execute(
                insert(worker).values(
                    worker_id=dead,
                    kind="api",
                    runs_walks=False,
                    release=0,
                    heartbeat_at=datetime.now(UTC) - timedelta(minutes=5),
                )
            )
        design = model_jobs.create(
            engine, task_id=task_id, kind="option_design", caller="user-1", owner_process=dead
        )
        read = model_jobs.create(
            engine,
            task_id=task_id,
            kind="upload",
            caller="user-1",
            owner_process=dead,
            subject_id=upload_id,
        )
        with sweeper(engine) as own:
            model_jobs.sweep_lost(engine, own)
        with engine.connect() as conn:
            failed = {
                event["event_type"]: event["payload"]
                for event in events.read(conn, task_id)
                if event["event_type"] in ("option.design_failed", "toc.upload_failed")
            }
        assert failed == {
            "option.design_failed": {
                "job_id": str(design),
                "code": model_jobs.LOST,
                "message": None,
            },
            "toc.upload_failed": {
                "job_id": str(read),
                "upload_id": str(upload_id),
                "code": model_jobs.LOST,
                "message": None,
            },
        }
    finally:
        with engine.begin() as conn:
            conn.execute(worker.delete().where(worker.c.worker_id == dead))
        _cleanup(engine, task_id)


def test_the_sweep_fails_a_lost_paper_lookup(engine: Engine) -> None:
    """A lost lookup of a missing paper ends ``lost``, naming its record for the frame."""
    task_id: uuid.UUID | None = None
    dead = uuid.uuid4()
    feedback_event_id = uuid.uuid4()
    try:
        task_id, _scope, _run, _check_in = _park_walk(engine)
        with engine.begin() as conn:
            conn.execute(
                insert(worker).values(
                    worker_id=dead,
                    kind="api",
                    runs_walks=False,
                    release=0,
                    heartbeat_at=datetime.now(UTC) - timedelta(minutes=5),
                )
            )
        lookup = model_jobs.create(
            engine,
            task_id=task_id,
            kind="paper_lookup",
            caller="user-1",
            owner_process=dead,
            subject_id=feedback_event_id,
        )
        with sweeper(engine) as own:
            model_jobs.sweep_lost(engine, own)
        with engine.connect() as conn:
            failed = [
                event["payload"]
                for event in events.read(conn, task_id)
                if event["event_type"] == "feedback.paper_failed"
            ]
        assert failed == [
            {
                "job_id": str(lookup),
                "feedback_event_id": str(feedback_event_id),
                "code": model_jobs.LOST,
                "message": None,
            }
        ]
    finally:
        with engine.begin() as conn:
            conn.execute(worker.delete().where(worker.c.worker_id == dead))
        _cleanup(engine, task_id)


class _HeldNote(StubLonglistBackend):
    """A stub longlist writer whose shortlist note waits until the test lets it go, or fails."""

    def __init__(self, *, fail: bool = False) -> None:
        super().__init__()
        self.release = threading.Event()
        self.called = threading.Event()
        self.fail = fail

    def shortlist_note(self, **kwargs: Any) -> Any:
        """Say the call started, wait for the test, then write as the stub does (or fail)."""
        self.called.set()
        assert self.release.wait(timeout=30)
        if self.fail:
            raise RuntimeError("the model gave no note")
        return ShortlistNoteWire(note="stub note"), None


def _stale_note_with_a_place(engine: Engine, task_id: uuid.UUID, place: uuid.UUID) -> None:
    """Give the shortlist one place and a note written against none, so a refresh writes."""
    with engine.begin() as conn:
        conn.execute(
            option.update()
            .where(option.c.option_id == place)
            .values(shortlist_state="added_by_you")
        )
        conn.execute(
            longlist_result.update()
            .where(longlist_result.c.task_id == task_id)
            .values(shortlist={"note": "Old note.", "places_at": []})
        )


def _stored_note(engine: Engine, task_id: uuid.UUID) -> Any:
    with engine.connect() as conn:
        shortlist = conn.execute(
            select(longlist_result.c.shortlist).where(longlist_result.c.task_id == task_id)
        ).scalar_one()
    return shortlist["note"]


def _note_session(tmp_path: Path, writer: StubLonglistBackend) -> Any:
    return _api_session(
        tmp_path, overrides={get_runner_backends: lambda: RunnerBackends(longlist=writer)}
    )


def test_a_note_refresh_answers_202_before_the_model_and_its_frame_says_it_was_written(
    engine: Engine, tmp_path: Path
) -> None:
    """The refresh answers while the note call is held; ``shortlist.note_written`` follows it."""
    writer = _HeldNote()

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _note_session(tmp_path, writer) as api:
                built = await asyncio.to_thread(_build, engine, owner=api.owner_id, linked=False)
                task_id = built.task_id
                _stale_note_with_a_place(engine, task_id, built.options["Youth guarantee"])
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                answered = await api.client.post(
                    f"/api/v1/tasks/{task_id}/shortlist/note", headers=api.owner_headers
                )
                assert answered.status_code == 202, answered.text
                job_id = answered.json()["job_id"]
                assert _stored_note(engine, task_id) == "Old note."
                writer.release.set()
                items = await stream.collect_until(
                    lambda item: item.event == "shortlist.note_written"
                )
                await stream.aclose()
                frame = items[-1].data
                assert frame is not None
                assert (frame["job_id"], frame["written"]) == (job_id, True)
                assert _stored_note(engine, task_id) == "stub note"
        finally:
            writer.release.set()
            if task_id is not None:
                delete_committed_tasks(engine, [task_id])

    asyncio.run(exercise())


def test_a_note_written_while_the_places_changed_is_not_stored(
    engine: Engine, tmp_path: Path
) -> None:
    """A place that moves during the call ends the job well, with ``written`` false."""
    writer = _HeldNote()

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _note_session(tmp_path, writer) as api:
                built = await asyncio.to_thread(_build, engine, owner=api.owner_id, linked=False)
                task_id = built.task_id
                _stale_note_with_a_place(engine, task_id, built.options["Youth guarantee"])
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                answered = await api.client.post(
                    f"/api/v1/tasks/{task_id}/shortlist/note", headers=api.owner_headers
                )
                assert answered.status_code == 202, answered.text
                assert await asyncio.to_thread(writer.called.wait, 30)
                with engine.begin() as conn:
                    conn.execute(
                        option.update()
                        .where(option.c.option_id == built.options["Youth guarantee"])
                        .values(shortlist_state=None)
                    )
                writer.release.set()
                items = await stream.collect_until(
                    lambda item: item.event == "shortlist.note_written"
                )
                await stream.aclose()
                assert items[-1].data is not None
                assert items[-1].data["written"] is False
                assert _stored_note(engine, task_id) == "Old note."
        finally:
            writer.release.set()
            if task_id is not None:
                delete_committed_tasks(engine, [task_id])

    asyncio.run(exercise())


def test_a_note_whose_call_fails_sends_the_failure_frame_and_stores_nothing(
    engine: Engine, tmp_path: Path
) -> None:
    writer = _HeldNote(fail=True)
    writer.release.set()

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _note_session(tmp_path, writer) as api:
                built = await asyncio.to_thread(_build, engine, owner=api.owner_id, linked=False)
                task_id = built.task_id
                _stale_note_with_a_place(engine, task_id, built.options["Youth guarantee"])
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                answered = await api.client.post(
                    f"/api/v1/tasks/{task_id}/shortlist/note", headers=api.owner_headers
                )
                assert answered.status_code == 202, answered.text
                items = await stream.collect_until(
                    lambda item: item.event == "shortlist.note_failed"
                )
                await stream.aclose()
                frame = items[-1].data
                assert frame is not None
                assert (frame["job_id"], frame["code"], frame["message"]) == (
                    answered.json()["job_id"],
                    "model_failed",
                    "The note could not be updated. Try again.",
                )
                assert _stored_note(engine, task_id) == "Old note."
        finally:
            if task_id is not None:
                delete_committed_tasks(engine, [task_id])

    asyncio.run(exercise())


def test_the_sweep_fails_a_lost_shortlist_note(engine: Engine) -> None:
    """A lost note rewrite ends ``lost`` with its failure event, naming its job."""
    task_id: uuid.UUID | None = None
    dead = uuid.uuid4()
    try:
        task_id, _scope, _run, _check_in = _park_walk(engine)
        with engine.begin() as conn:
            conn.execute(
                insert(worker).values(
                    worker_id=dead,
                    kind="api",
                    runs_walks=False,
                    release=0,
                    heartbeat_at=datetime.now(UTC) - timedelta(minutes=5),
                )
            )
        note = model_jobs.create(
            engine, task_id=task_id, kind="shortlist_note", caller="user-1", owner_process=dead
        )
        with sweeper(engine) as own:
            model_jobs.sweep_lost(engine, own)
        with engine.connect() as conn:
            failed = [
                event["payload"]
                for event in events.read(conn, task_id)
                if event["event_type"] == "shortlist.note_failed"
            ]
        assert failed == [{"job_id": str(note), "code": model_jobs.LOST, "message": None}]
    finally:
        with engine.begin() as conn:
            conn.execute(worker.delete().where(worker.c.worker_id == dead))
        _cleanup(engine, task_id)
