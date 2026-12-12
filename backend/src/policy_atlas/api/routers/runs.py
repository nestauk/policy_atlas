"""Capability-run dispatch and read resource routes."""

from __future__ import annotations

import uuid
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.analytics import capture_event
from policy_atlas.api.app import ApiConflict
from policy_atlas.api.auth import AuthenticatedUser
from policy_atlas.api.contract import RunCreate, RunOut, RunStageOut
from policy_atlas.api.contract.common import PAGE_SIZE_DEFAULT, PAGE_SIZE_MAX, Page, PageMeta
from policy_atlas.api.deps import (
    get_current_user,
    get_engine,
    get_settings,
    get_title_backend,
)
from policy_atlas.api.locks import task_lock
from policy_atlas.api.routers.access import accessible_task
from policy_atlas.api.routers.common import (
    active_parentless_walk,
    effective_limits,
    executor_walk,
    run_artefact_id_column,
    run_out,
    run_purpose_column,
    run_scope_context_column,
    walk_pauses,
)
from policy_atlas.api.run_queue import (
    RunRefused,
    cancel_run,
    check_user_capacity,
    queue_run,
    token_guard_holds,
    waiting_reason,
)
from policy_atlas.api.settings import Settings
from policy_atlas.api.titles import TitleWriter, in_background, name_task_from_question
from policy_atlas.core import tracing
from policy_atlas.core.run_status import parentless_walk
from policy_atlas.core.schema import capability_run, task_agent_transcript
from policy_atlas.runtime.capability_registry import (
    THEORY_OF_CHANGE,
    expect_toc_plan,
    latest_approved_plan_row,
    validate_plan,
)
from policy_atlas.runtime.worker import wake_local_workers
from policy_atlas.theory_of_change.store import has_graph

log = structlog.get_logger()

router = APIRouter(
    prefix="/api/v1/tasks",
    tags=["runs"],
    dependencies=[Depends(get_current_user)],
)

@router.post("/{task_id}/runs", response_model=RunOut, status_code=status.HTTP_201_CREATED)
def create_run(
    task_id: uuid.UUID,
    _: RunCreate,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
    titles: Annotated[TitleWriter, Depends(get_title_backend)],
) -> RunOut:
    """Store the approved plan's walk as a ``queued`` run and return it.

    A worker takes the run from the queue; the answer is the stored row, so
    what it says and what is stored agree.

    Starting a theory of change also names the task from the plan's question,
    unless the user has named it (task 058, round 14, as Evidence search and
    options scoping name theirs when the question part is confirmed). Its
    Task Agent has no question part: Start is where the user confirms the
    question, and the plan is fixed once the draft exists (S7).
    """
    toc_question: str | None = None
    with engine.begin() as conn:
        access = accessible_task(
            conn, task_id=task_id, user_id=user.user_id, write=True, for_update=True
        )
        # Parentless walks only: a longlist walk's option searches never fence
        # a user action; their parent does.
        if active_parentless_walk(conn, task_id) is not None:
            raise ApiConflict("run_active", "the task already has an active run")
        cap = effective_limits(conn, access.row["owner_user_id"], settings=settings).runs
        try:
            check_user_capacity(conn, owner_user_id=access.row["owner_user_id"], cap=cap)
        except RunRefused as exc:
            raise ApiConflict(exc.reason, exc.message) from None
        plan_row = latest_approved_plan_row(conn, task_id)
        if plan_row is None:
            raise HTTPException(status_code=400, detail="no approved plan")
        # Only ``source_turn_index`` is read here, and both plan models
        # carry it; the staleness rule is capability-neutral.
        approved_plan = validate_plan(access.row["capability"], plan_row["payload"])
        latest_completed_turn = conn.execute(
            select(func.max(task_agent_transcript.c.turn_index))
            .where(task_agent_transcript.c.task_id == task_id)
            .where(task_agent_transcript.c.status == "completed")
        ).scalar_one()
        # Once a theory of change has a graph, no turn changes its plan
        # , so a later turn does not make it stale.
        if (
            approved_plan.source_turn_index is not None
            and latest_completed_turn is not None
            and approved_plan.source_turn_index < latest_completed_turn
            and not (
                access.row["capability"] == THEORY_OF_CHANGE and has_graph(conn, task_id)
            )
        ):
            raise ApiConflict(
                "plan_stale",
                "the plan predates your latest Task Agent message — review it, then start",
            )
        scope_id = plan_row["evidence_scope_id"]
        if access.row["capability"] == THEORY_OF_CHANGE:
            toc_question = expect_toc_plan(approved_plan).question
            # Imported here: the opener imports this module.
            from policy_atlas.api.toc_start import start_scope

            # Start drafts, or (a graph already on the canvas) checks it
            # again in full: the restart rule.
            scope_id = start_scope(conn, task_id=task_id, plan_row=plan_row)
        try:
            walk_id = queue_run(
                conn,
                task_id=task_id,
                evidence_scope_id=scope_id,
                plan_row=plan_row,
                started_by=user.user_id,
                start_surface="start",
            )
        except RunRefused as exc:
            raise ApiConflict(exc.reason, exc.message) from None
        created = queued_run_out(conn, task_id=task_id, capability_run_id=walk_id)
    wake_local_workers()
    if toc_question is not None:
        question = toc_question

        def _name_task() -> None:
            # Under the user's scope, opened in the new thread as the Task
            # Agent turn's naming does (context variables do not cross a
            # thread start). A restart with the same question makes no call.
            with tracing.trace_scope(user_id=user.user_id):
                name_task_from_question(engine, titles, task_id=task_id, question=question)

        # Only once the walk is stored: a Start that fails names nothing.
        in_background(_name_task, name=f"policy-atlas-task-title-{task_id}")
    # Only once the run exists. The app has no separate approval step: "Start
    # the search" approves the plan and starts the run, so the two go together.
    for event in ("taskplan_approved", "run_started"):
        capture_event(
            request,
            event,
            properties={"capability": access.row["capability"], "task_id": str(task_id)},
        )
    return created


@router.get("/{task_id}/runs", response_model=Page[RunOut])
def list_runs(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=PAGE_SIZE_MAX)] = PAGE_SIZE_DEFAULT,
    parentless: bool = False,
) -> Page[RunOut]:
    """List a task's walks from newest to oldest (paginated — runs accumulate).

    ``parentless`` (task 045, A13) keeps only the walks with no parent that
    are not option searches — the baseline and longlist walks — so a reader
    looking for the baseline never pages through option searches.
    """
    where = [capability_run.c.task_id == task_id]
    if parentless:
        where += [parentless_walk(), executor_walk()]
    with engine.connect() as conn:
        accessible_task(conn, task_id=task_id, user_id=user.user_id, write=False)
        total = conn.execute(
            select(func.count()).select_from(capability_run).where(*where)
        ).scalar_one()
        rows = conn.execute(
            select(
                capability_run,
                run_artefact_id_column(),
                run_purpose_column(),
                run_scope_context_column(),
            )
            .where(*where)
            .order_by(capability_run.c.started_at.desc(), capability_run.c.capability_run_id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).mappings().all()
        walk_ids = [row["capability_run_id"] for row in rows]
        stages = _walk_stages(conn, task_id, walk_ids)
        pauses = walk_pauses(conn, task_id=task_id, walk_ids=walk_ids)
        waiting = {
            row["capability_run_id"]: waiting_reason(
                conn,
                status=row["status"],
                stop_reason=row["stop_reason"],
                token_held=token_guard_holds(row),
            )
            for row in rows
            if row["status"] == "queued"
        }
    return Page(
        data=[
            run_out(row).model_copy(
                update={
                    "stages": stages.get(row["capability_run_id"], []),
                    "paused_seconds": pauses.get(row["capability_run_id"], 0),
                    "waiting_reason": waiting.get(row["capability_run_id"]),
                }
            )
            for row in rows
        ],
        pagination=PageMeta(page=page, page_size=page_size, total_items=int(total)),
    )


@router.get("/{task_id}/runs/{run_id}", response_model=RunOut)
def get_run(
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
) -> RunOut:
    """Return one readable task's capability run, or the opaque 404."""
    with engine.connect() as conn:
        accessible_task(conn, task_id=task_id, user_id=user.user_id, write=False)
        row = conn.execute(
            select(
                capability_run,
                run_artefact_id_column(),
                run_purpose_column(),
                run_scope_context_column(),
            )
            .where(capability_run.c.task_id == task_id)
            .where(capability_run.c.capability_run_id == run_id)
        ).mappings().one_or_none()
        stages = _walk_stages(conn, task_id, [run_id]) if row is not None else {}
        pauses = walk_pauses(conn, task_id=task_id, walk_ids=[run_id]) if row is not None else {}
        waiting = (
            waiting_reason(
                conn,
                status=row["status"],
                stop_reason=row["stop_reason"],
                token_held=token_guard_holds(row),
            )
            if row is not None
            else None
        )
    if row is None:
        raise HTTPException(status_code=404, detail="resource not found")
    return run_out(row).model_copy(
        update={
            "stages": stages.get(run_id, []),
            "paused_seconds": pauses.get(run_id, 0),
            "waiting_reason": waiting,
        }
    )


@router.post(
    "/{task_id}/runs/{run_id}/cancel",
    response_model=RunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def cancel_task_run(
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
) -> RunOut:
    """Cancel a run (the task owner only) and return it as it is now.

    A waiting or paused run ends ``aborted`` at once. A running run ends
    ``aborted`` at its next step end (a wait for its child walks ends at
    once), so the answer may still say ``running``. The cancel reaches the
    run's child walks, and the run starts nothing after it. A run that has
    already ended, or a second cancel, answers with the run as it is. The id
    of a child walk is not a run: it answers 404.
    """
    with engine.begin() as conn:
        accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True, for_update=True)
        if cancel_run(engine, conn, task_id=task_id, run_id=run_id, actor=user.user_id) is None:
            raise HTTPException(status_code=404, detail="resource not found")
        out = queued_run_out(conn, task_id=task_id, capability_run_id=run_id)
    # The checks that waited behind the run may be queued now.
    wake_local_workers()
    return out


def _walk_stages(
    conn: Connection, task_id: uuid.UUID, walk_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[RunStageOut]]:
    """Each walk's own steps, as the stream told them (task 058, round 11)."""
    # Imported here: the stream router imports the task-agent router, which
    # reaches this module through the longlist start.
    from policy_atlas.api.routers.sse import walk_stages

    return walk_stages(conn, task_id=task_id, walk_ids=walk_ids)


def start_toc_check(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    link_ids: list[uuid.UUID],
    user_id: str,
    settings: Settings,
    mode: str = "new_items",
    studies: dict[str, list[str]] | None = None,
) -> uuid.UUID | None:
    """Store a check walk named on links as a ``queued`` run, as Start does for a whole walk.

    The caller has checked the write grade. While the task has a walk, the
    check waits inside that walk's ``queue_payload`` and is queued when that
    walk ends.

    Returns:
        The new walk's id, or ``None`` when the check waits behind a walk.

    Raises:
        ApiConflict: ``user_capacity``.
        HTTPException: 400 when the task has no approved plan.
    """
    # Imported here: the opener imports this module.
    from policy_atlas.api.toc_start import mint_scope, queue_check
    from policy_atlas.runtime.toc_plan import TOC_WALK_CHECK

    with engine.begin() as conn:
        task_row = task_lock(conn, task_id)
        plan_row = latest_approved_plan_row(conn, task_id)
        if plan_row is None:
            raise HTTPException(status_code=400, detail="no approved plan")
        active = active_parentless_walk(conn, task_id)
        if active is not None:
            # A walk is on its way: this check waits and is queued when it ends.
            queue_check(
                conn,
                task_id=task_id,
                walk_id=active["capability_run_id"],
                link_ids=[str(link_id) for link_id in link_ids],
                mode=mode,
                studies=studies,
                user_id=user_id,
            )
            return None
        cap = effective_limits(conn, task_row["owner_user_id"], settings=settings).runs
        try:
            check_user_capacity(conn, owner_user_id=task_row["owner_user_id"], cap=cap)
            scope_id = mint_scope(
                conn,
                task_id=task_id,
                plan_row=plan_row,
                toc_walk=TOC_WALK_CHECK,
                links=[str(link_id) for link_id in link_ids],
                mode=mode,
                started_by=user_id,
                studies=studies,
            )
            walk_id = queue_run(
                conn,
                task_id=task_id,
                evidence_scope_id=scope_id,
                plan_row=plan_row,
                started_by=user_id,
                start_surface="toc_check",
            )
        except RunRefused as exc:
            raise ApiConflict(exc.reason, exc.message) from None
    wake_local_workers()
    return walk_id


def queued_run_out(conn: Connection, *, task_id: uuid.UUID, capability_run_id: uuid.UUID) -> RunOut:
    """Read a stored run as ``RunOut``, with why it waits when it is ``queued``.

    Args:
        conn: Open database connection.
        task_id: The task.
        capability_run_id: The run.

    Returns:
        The run as the start answer carries it.
    """
    row = conn.execute(
        select(
            capability_run,
            run_artefact_id_column(),
            run_purpose_column(),
            run_scope_context_column(),
        )
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == capability_run_id)
    ).mappings().one()
    return run_out(row).model_copy(
        update={
            "waiting_reason": waiting_reason(
                conn,
                status=row["status"],
                stop_reason=row["stop_reason"],
                token_held=token_guard_holds(row),
            )
        }
    )
