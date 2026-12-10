"""Durable steering check-in reads and response dispatch routes."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api import continuation, model_jobs
from policy_atlas.api.analytics import capture_event
from policy_atlas.api.app import ApiConflict
from policy_atlas.api.auth import AuthenticatedUser
from policy_atlas.api.check_ins_read import _check_in
from policy_atlas.api.contract import (
    CheckInOut,
    CheckInResponse,
    FreeTextCompileOut,
    JobAcceptedOut,
)
from policy_atlas.api.contract.common import PAGE_SIZE_DEFAULT, PAGE_SIZE_MAX, Page, PageMeta
from policy_atlas.api.deps import (
    get_agent_backend,
    get_current_user,
    get_engine,
    get_job_executor,
    get_process_id,
    get_settings,
)
from policy_atlas.api.longlist_start import (
    LonglistRefused,
    open_longlist_walk,
    plan_row_of_walk,
)
from policy_atlas.api.routers.access import accessible_task
from policy_atlas.api.routers.common import effective_limits
from policy_atlas.api.run_queue import wake
from policy_atlas.api.settings import Settings
from policy_atlas.core import events, tracing
from policy_atlas.core.schema import capability_run, model_job, task
from policy_atlas.runtime.agent_backend import AgentBackend
from policy_atlas.runtime.scoping_plan import LONGLIST_PURPOSE
from policy_atlas.runtime.steering_history import steering_history

log = structlog.get_logger()

router = APIRouter(
    prefix="/api/v1/tasks",
    tags=["check-ins"],
    dependencies=[Depends(get_current_user)],
)


def _walk_pause_rows(conn: Connection, task_id: uuid.UUID) -> list[dict[str, Any]]:
    """Read pauses through the steering-history projection with event identities attached."""
    history = steering_history(conn, task_id)
    walk_ids = {str(story["capability_run_id"]) for story in history}
    return [
        event
        for event in events.read(conn, task_id)
        if event["event_type"] == "steering.pause"
        and isinstance(event["payload"], dict)
        and event["payload"].get("capability_run_id") in walk_ids
    ]


@router.get("/{task_id}/check-ins", response_model=Page[CheckInOut])
def list_check_ins(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    status_filter: Annotated[Literal["pending", "all"], Query(alias="status")] = "pending",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=PAGE_SIZE_MAX)] = PAGE_SIZE_DEFAULT,
) -> Page[CheckInOut]:
    """Return a latest pending card or the durable steering history projection.

    Paginated (rubric item 17 — check-ins accumulate over a task's life);
    the pending view is at most one card by construction.
    """
    with engine.connect() as connection:
        accessible_task(connection, task_id=task_id, user_id=user.user_id, write=False)
        pauses = _walk_pause_rows(connection, task_id)
        all_events = events.read(connection, task_id)
        latest_walk = next(
            (
                story["capability_run_id"]
                for story in reversed(steering_history(connection, task_id))
            ),
            None,
        )
        # Pending means answerable: the walk must actually be parked. A death
        # between pause-emit and park leaves an undecided pause on a walk the
        # sweep marks interrupted — rendering that as pending shows a card
        # whose answer always 404s (the answer path's _pending_pause requires
        # paused status too).
        latest_walk_paused = latest_walk is not None and (
            connection.execute(
                select(capability_run.c.status)
                .where(capability_run.c.task_id == task_id)
                .where(capability_run.c.capability_run_id == latest_walk)
            ).scalar_one_or_none()
            == "paused"
        )
    def decided(pause: dict[str, Any]) -> bool:
        """Whether the pause has its later decision in the same capability walk."""
        payload = pause["payload"]
        return any(
            event["event_type"] == "steering.decision"
            and event["sequence"] > pause["sequence"]
            and isinstance(event["payload"], dict)
            and event["payload"].get("capability_run_id") == payload.get("capability_run_id")
            for event in all_events
        )

    def _page(items: list[CheckInOut], total: int) -> Page[CheckInOut]:
        return Page(
            data=items,
            pagination=PageMeta(page=page, page_size=page_size, total_items=total),
        )

    if status_filter == "pending":
        if not latest_walk_paused:
            return _page([], 0)
        candidates = [
            pause
            for pause in pauses
            if pause["payload"].get("capability_run_id") == str(latest_walk)
            and not decided(pause)
        ]
        if not candidates:
            return _page([], 0)
        return _page([_check_in(candidates[-1], decided=False)], 1)
    window = pauses[(page - 1) * page_size : page * page_size]
    return _page(
        [_check_in(pause, decided=decided(pause)) for pause in window],
        len(pauses),
    )


#: What answering a check-in may raise that the person is told about.
_ANSWER_ERRORS = (
    continuation.AlreadyAnsweredError,
    continuation.ConfirmTokenExpiredError,
    continuation.InvalidResponseError,
    LookupError,
)


def _api_error(exc: Exception) -> Exception:
    """The error answer for one of :data:`_ANSWER_ERRORS`."""
    if isinstance(exc, continuation.AlreadyAnsweredError):
        return ApiConflict("already_answered", str(exc))
    if isinstance(exc, continuation.ConfirmTokenExpiredError):
        # 409, not an opaque 404: the recovery action (recompile) must reach the user.
        return ApiConflict("confirm_expired", str(exc))
    if isinstance(exc, continuation.InvalidResponseError):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=404, detail="resource not found")


@router.post(
    "/{task_id}/check-ins/{check_in_id}/response",
    response_model=JobAcceptedOut,
    status_code=202,
    responses={204: {"description": "The answer is stored (every kind but `free_text`)."}},
)
def respond_to_check_in(
    task_id: uuid.UUID,
    check_in_id: uuid.UUID,
    response: CheckInResponse,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    agent: Annotated[AgentBackend, Depends(get_agent_backend)],
    settings: Annotated[Settings, Depends(get_settings)],
    executor: Annotated[ThreadPoolExecutor, Depends(get_job_executor)],
    process_id: Annotated[uuid.UUID, Depends(get_process_id)],
) -> JobAcceptedOut | Response:
    """Compile or durably answer one check-in; an answer queues the paused run again.

    A ``free_text`` answer is compiled by a model after the route answers: 202
    with the job's id, then a ``checkin.compiled`` (or ``checkin.compile_failed``)
    frame on the task's stream; the person who asked reads the preview from
    ``GET …/compile/{job_id}``. Every other kind answers 204.
    """
    with engine.connect() as conn:
        accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True)
    try:
        if response.kind == "free_text":
            text = response.text
            continuation.check_compilable(
                engine, task_id=task_id, check_in_id=check_in_id, text=text
            )
            job_id = model_jobs.create(
                engine,
                task_id=task_id,
                kind="compile",
                caller=user.user_id,
                owner_process=process_id,
                subject_id=check_in_id,
            )

            def compile_answer() -> dict[str, Any]:
                try:
                    with tracing.trace_scope(user_id=user.user_id):
                        return continuation.compile_free_text(
                            engine, agent, task_id=task_id, check_in_id=check_in_id, text=text
                        ).stored
                except _ANSWER_ERRORS as exc:
                    raise _api_error(exc) from None

            model_jobs.submit(engine, executor, job_id, compile_answer)
            return JobAcceptedOut(job_id=job_id)
        if response.kind == "free_text_confirm":
            result = continuation.confirm_free_text(
                engine,
                task_id=task_id,
                check_in_id=check_in_id,
                confirm_token=response.confirm_token,
                apply=response.apply,
                actor=user.user_id,
            )
            if result is None:
                return Response(status_code=204)
        else:
            result = continuation.answer_check_in(
                engine,
                task_id=task_id,
                check_in_id=check_in_id,
                response=response,
                actor=user.user_id,
            )
    except _ANSWER_ERRORS as exc:
        raise _api_error(exc) from None

    capture_event(request, "check_in_answered", properties={"response_kind": response.kind})

    if result.follow_on == LONGLIST_PURPOSE:
        # "Confirm plan and build longlist" (S3): the decision has
        # committed; open the second walk without waiting for its row — the
        # card route stays 204 and the thread learns of the walk from
        # the run stream. A refusal leaves the durable decision standing and
        # is logged, as on the chat path; the plan document's confirm action
        # opens the walk later. It opens on the version the gate's walk ran —
        # the one this decision confirmed — or not at all.
        try:
            with engine.connect() as conn:
                owner = conn.execute(
                    select(task.c.owner_user_id).where(task.c.task_id == task_id)
                ).scalar_one()
                cap = effective_limits(conn, owner, settings=settings).runs
            open_longlist_walk(
                engine,
                task_id=task_id,
                plan_row=plan_row_of_walk(
                    engine, task_id=task_id, capability_run_id=result.capability_run_id
                ),
                user_id=user.user_id,
                user_cap=cap,
                start_surface="check_in",
            )
        except LonglistRefused as exc:
            log.warning("check_in_longlist_refused", task_id=str(task_id), reason=exc.reason)
    if result.continuation_requested:
        # The answer put the paused run back in the queue; a worker continues it.
        wake()
    return Response(status_code=204)


@router.get(
    "/{task_id}/check-ins/{check_in_id}/compile/{job_id}", response_model=FreeTextCompileOut
)
def get_compiled_answer(
    task_id: uuid.UUID,
    check_in_id: uuid.UUID,
    job_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
) -> FreeTextCompileOut:
    """Return a compiled free-text answer to the person who asked for it.

    Raises:
        ApiConflict: ``compile_pending`` while the compile still runs.
        HTTPException: 404 for a job that is not this caller's compile of this
            check-in, that failed, or whose token was already used.
    """
    with engine.connect() as conn:
        accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True)
        job = conn.execute(
            select(model_job.c.status, model_job.c.result)
            .where(model_job.c.job_id == job_id)
            .where(model_job.c.task_id == task_id)
            .where(model_job.c.kind == "compile")
            .where(model_job.c.subject_id == check_in_id)
            .where(model_job.c.caller == user.user_id)
        ).one_or_none()
    if job is not None and job.status == "pending":
        raise ApiConflict("compile_pending", "the answer is still being compiled")
    stored = job.result if job is not None and job.status == "completed" else None
    if not stored or "confirm_token" not in stored:
        raise HTTPException(status_code=404, detail="resource not found")
    return FreeTextCompileOut(render=stored["render"], confirm_token=stored["confirm_token"])
