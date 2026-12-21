"""The longlist routes (task 045, S12; contract deliverable 11).

The reads, public-readable like the artefact (ADR 0033 / 0035: the graded
read or the narrow public leg, through ``_readable``), and the buttons — the
longlist's three and the shortlist's three (task 055, P9) — owner-only
(``accessible_task(write=True)``), each calling the apply function
the Task Agent's longlist verbs share (:mod:`policy_atlas.api.longlist_actions`).
A link grants no read of options: every read is keyed to the requested task
alone.
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api import model_jobs
from policy_atlas.api.analytics import capture_event
from policy_atlas.api.assessment_start import AssessmentRefused, open_assessment_walk
from policy_atlas.api.assessment_start import http_error as assessment_http_error
from policy_atlas.api.auth import AuthenticatedUser
from policy_atlas.api.contract import (
    AssessmentsStartedOut,
    JobAcceptedOut,
    LatestRun,
    LonglistOut,
    OptionAddIn,
    OptionAssessmentOut,
    OptionExcludeIn,
    OptionIncludeIn,
    OptionOut,
    OptionsOut,
    ReportRewriteOut,
    TaskReportOut,
)
from policy_atlas.api.correction_scores import Correction, Corrections
from policy_atlas.api.deps import (
    get_agent_backend,
    get_conn,
    get_current_user,
    get_engine,
    get_job_executor,
    get_optional_user,
    get_process_id,
    get_runner_backends,
    get_settings,
)
from policy_atlas.api.longlist_actions import (
    OptionNotFound,
    add_option,
    admit_longlist_action,
    current_plan_row,
    exclude_option,
    include_option,
    propose_design,
    shortlist_option,
    unshortlist_option,
)
from policy_atlas.api.longlist_start import (
    LonglistRefused,
    http_error,
    open_shortlist_walk,
    opened_run,
)
from policy_atlas.api.read_models import repository
from policy_atlas.api.read_models.assessment import option_assessment_out, task_report_out
from policy_atlas.api.routers.access import NOT_FOUND_DETAIL, accessible_task
from policy_atlas.api.routers.common import effective_limits
from policy_atlas.api.routers.read_models import _readable
from policy_atlas.api.settings import Settings
from policy_atlas.core import events, tracing
from policy_atlas.core.schema import longlist_result, option
from policy_atlas.options_scoping.assess.store import latest_assessments
from policy_atlas.options_scoping.scoping_backend import StubLonglistBackend
from policy_atlas.options_scoping.shortlist.shortlist_note import (
    call_note,
    current_places,
    note_fields,
    note_request,
    note_stale,
)
from policy_atlas.options_scoping.shortlist.shortlist_note_prompt import (
    SHORTLIST_NOTE_PROMPT_VERSION,
)
from policy_atlas.runtime.agent_backend import AgentBackend
from policy_atlas.runtime.runner import RunnerBackends

log = structlog.get_logger()

router = APIRouter(prefix="/api/v1/tasks", tags=["longlist"])

_DESIGN_UNAVAILABLE = "Policy Atlas could not read a design from those words; try again"


def _card(engine: Engine, task_id: uuid.UUID, option_id: uuid.UUID) -> OptionOut:
    with engine.connect() as conn:
        card = repository.option_out(conn, task_id, option_id)
    if card is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return card


@router.get("/{task_id}/longlist", response_model=LonglistOut)
def get_longlist(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> LonglistOut:
    """Return the task's longlist, or 404 before the first build."""
    _readable(conn, task_id, user)
    result = repository.longlist_out(conn, task_id)
    if result is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return result


@router.get("/{task_id}/options", response_model=OptionsOut)
def get_options(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> OptionsOut:
    """Return the task's option rows with each option's search (task 058, N22).

    Readable from the end of the suggest stage, before the longlist exists,
    under the same graded-or-public check as the longlist read. Empty before
    any option exists; never a 404 for a readable task.
    """
    _readable(conn, task_id, user)
    return repository.options_out(conn, task_id)


@router.get("/{task_id}/options/{option_id}", response_model=OptionOut)
def get_option(
    task_id: uuid.UUID,
    option_id: uuid.UUID,
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> OptionOut:
    """Return one option's card, or an indistinguishable 404."""
    _readable(conn, task_id, user)
    result = repository.option_out(conn, task_id, option_id)
    if result is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return result


@router.post("/{task_id}/options", response_model=JobAcceptedOut, status_code=202)
def post_option(
    task_id: uuid.UUID,
    payload: OptionAddIn,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    agent: Annotated[AgentBackend, Depends(get_agent_backend)],
    backends: Annotated[RunnerBackends, Depends(get_runner_backends)],
    settings: Annotated[Settings, Depends(get_settings)],
    executor: Annotated[ThreadPoolExecutor, Depends(get_job_executor)],
    process_id: Annotated[uuid.UUID, Depends(get_process_id)],
) -> JobAcceptedOut:
    """Add an option by hand: propose its design, mint it, open its option search.

    Answers 202 with a job id once the add is allowed; the model call runs
    after the answer. The design is proposed back from the user's words
    (``option_design_v1``) outside any transaction; then the option is minted
    *added by you* and its option search opened as a walk with no parent
    (:func:`add_option`). The result arrives on the task's stream as
    ``option.designed`` (with the new option's id) or ``option.design_failed``.
    The fence is read twice: here, so a refused add costs no call and answers
    its usual error, and again under the lock when the option is minted.
    """
    words = " ".join(payload.text.split())
    if not words:
        raise HTTPException(status_code=422, detail="an option needs words")
    with engine.begin() as conn:
        access = accessible_task(
            conn, task_id=task_id, user_id=user.user_id, write=True, for_update=True
        )
        cap = effective_limits(conn, access.row["owner_user_id"], settings=settings).runs
        try:
            admit_longlist_action(conn, task_id=task_id)
            plan_row = current_plan_row(conn, task_id=task_id)
        except LonglistRefused as exc:
            raise http_error(exc) from None
    def design_and_add() -> dict[str, Any]:
        try:
            design = propose_design(
                agent, plan_payload=plan_row["payload"], words=words, session_id=task_id
            )
        except (RuntimeError, ValueError) as exc:
            log.warning("option.design_failed", error_type=type(exc).__name__)
            raise HTTPException(status_code=503, detail=_DESIGN_UNAVAILABLE) from None
        try:
            added = add_option(
                engine,
                task_id=task_id,
                words=words,
                design=design,
                backends=backends,
                user_id=user.user_id,
                user_cap=cap,
            )
        except LonglistRefused as exc:
            raise http_error(exc) from None
        capture_event(request, "option_added", properties={"opened_search": True})
        return {"option_id": str(added.option_id)}

    job_id = model_jobs.start(
        engine,
        executor,
        kind="option_design",
        task_id=task_id,
        user_id=user.user_id,
        process_id=process_id,
        work=design_and_add,
    )
    return JobAcceptedOut(job_id=job_id)


@router.post("/{task_id}/options/{option_id}/exclude", response_model=OptionOut)
def post_exclude(
    task_id: uuid.UUID,
    option_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    engine: Annotated[Engine, Depends(get_engine)],
    payload: Annotated[OptionExcludeIn | None, Body()] = None,
) -> OptionOut:
    """Exclude an option, with the user's reason when given; include again reverses it."""
    with engine.begin() as conn:
        accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True, for_update=True)
        try:
            exclude_option(
                conn,
                task_id=task_id,
                option_id=option_id,
                reason=payload.reason if payload is not None else None,
                actor=user.user_id,
            )
        except LonglistRefused as exc:
            raise http_error(exc) from None
        except OptionNotFound:
            raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL) from None
    corrections.append(Correction("option_excluded", option_id))
    return _card(engine, task_id, option_id)


@router.post("/{task_id}/options/{option_id}/include", response_model=OptionOut)
def post_include(
    task_id: uuid.UUID,
    option_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    engine: Annotated[Engine, Depends(get_engine)],
    payload: Annotated[OptionIncludeIn | None, Body()] = None,
) -> OptionOut:
    """Include an option again; a rebuild's constrain will not exclude it."""
    with engine.begin() as conn:
        accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True, for_update=True)
        try:
            include_option(
                conn,
                task_id=task_id,
                option_id=option_id,
                actor=user.user_id,
                reason=payload.reason if payload is not None else None,
            )
        except LonglistRefused as exc:
            raise http_error(exc) from None
        except OptionNotFound:
            raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL) from None
    corrections.append(Correction("option_excluded", option_id))
    return _card(engine, task_id, option_id)


@router.post("/{task_id}/options/{option_id}/shortlist", response_model=OptionOut)
def post_shortlist(
    task_id: uuid.UUID,
    option_id: uuid.UUID,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    engine: Annotated[Engine, Depends(get_engine)],
) -> OptionOut:
    """Put an included option on the shortlist as the user's own place (task 055).

    Repeating it on a place the user already holds is a no-op. Refused with
    409 ``not_included`` for an excluded or merged option and 409
    ``run_active`` while a walk runs.
    """
    with engine.begin() as conn:
        accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True, for_update=True)
        try:
            shortlist_option(conn, task_id=task_id, option_id=option_id, actor=user.user_id)
        except LonglistRefused as exc:
            raise http_error(exc) from None
        except OptionNotFound:
            raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL) from None
    corrections.append(Correction("shortlist_correction", option_id))
    capture_event(request, "option_shortlisted")
    return _card(engine, task_id, option_id)


@router.post("/{task_id}/options/{option_id}/unshortlist", response_model=OptionOut)
def post_unshortlist(
    task_id: uuid.UUID,
    option_id: uuid.UUID,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    engine: Annotated[Engine, Depends(get_engine)],
) -> OptionOut:
    """Take an option off the shortlist (task 055).

    A Policy Atlas pick becomes set aside; the user's own place clears. No
    walk opens and nothing refills the place. An option with no place is a
    no-op. Refused with 409 ``run_active`` while a walk runs.
    """
    with engine.begin() as conn:
        accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True, for_update=True)
        try:
            unshortlist_option(conn, task_id=task_id, option_id=option_id, actor=user.user_id)
        except LonglistRefused as exc:
            raise http_error(exc) from None
        except OptionNotFound:
            raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL) from None
    corrections.append(Correction("shortlist_correction", option_id))
    capture_event(request, "option_unshortlisted")
    return _card(engine, task_id, option_id)


@router.post(
    "/{task_id}/shortlist/suggest",
    response_model=LatestRun,
    status_code=status.HTTP_202_ACCEPTED,
)
def post_suggest_more(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> LatestRun:
    """Open a shortlist walk that fills the open places (Suggest more; task 055).

    The access check runs in its own short transaction, then the opener takes
    the task row itself and stores the walk ``queued``. Refused with 409
    ``run_active``, ``user_capacity``, ``plan_stale`` or ``nothing_to_propose``,
    and 404 when the task has no longlist.
    """
    with engine.begin() as conn:
        access = accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True)
        cap = effective_limits(conn, access.row["owner_user_id"], settings=settings).runs
    try:
        run_id = open_shortlist_walk(
            engine,
            task_id=task_id,
            user_id=user.user_id,
            user_cap=cap,
            suggest=True,
        )
    except LonglistRefused as exc:
        raise http_error(exc) from None
    return opened_run(engine, task_id=task_id, capability_run_id=run_id)


@router.post(
    "/{task_id}/assessments",
    response_model=AssessmentsStartedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def post_assessments(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AssessmentsStartedOut:
    """Assess the shortlisted options not yet assessed at their current design.

    One run: one walk for each option, a few at a time, then the report. The
    access check runs in its own short transaction, then the opener takes the
    task row and stores the run ``queued``. Refused with 409 ``run_active`` (another
    walk runs on the task), ``too_many_options`` (the shortlist holds more
    than the run takes), ``nothing_to_assess`` or ``user_capacity``.
    """
    with engine.begin() as conn:
        access = accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True)
        cap = effective_limits(conn, access.row["owner_user_id"], settings=settings).runs
    try:
        opened = open_assessment_walk(
            engine,
            task_id=task_id,
            user_id=user.user_id,
            user_cap=cap,
        )
    except AssessmentRefused as exc:
        raise assessment_http_error(exc) from None
    return AssessmentsStartedOut(
        capability_run_id=opened.capability_run_id,
        option_assessment_ids=opened.option_assessment_ids,
    )


@router.get("/{task_id}/options/{option_id}/assessment", response_model=OptionAssessmentOut)
def get_option_assessment(
    task_id: uuid.UUID,
    option_id: uuid.UUID,
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> OptionAssessmentOut:
    """Return an option's latest assessment: of its current design version, else of any.

    Readable as the longlist is. Answers for an option taken off the
    shortlist too: its assessment is kept. 404 when the option has none.
    """
    _readable(conn, task_id, user)
    design_version = conn.execute(
        select(option.c.design_version)
        .where(option.c.task_id == task_id)
        .where(option.c.option_id == option_id)
    ).scalar_one_or_none()
    if design_version is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    row = latest_assessments(
        conn, task_id=task_id, design_versions={option_id: design_version}
    ).get(option_id)
    if row is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return option_assessment_out(
        conn, task_id=task_id, row=row, current=row.design_version == design_version
    )


@router.get("/{task_id}/report", response_model=TaskReportOut)
def get_report(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> TaskReportOut:
    """Return the latest report over the assessed options, or why there is none.

    Readable as the longlist is. Always 200: with no report, ``report`` is
    ``null`` and ``reason`` says why (``none_assessed``, ``one_assessed`` with
    that option, or ``not_written``). ``out_of_date`` is read against the
    shortlisted options assessed now.
    """
    _readable(conn, task_id, user)
    return task_report_out(conn, task_id=task_id)


@router.post(
    "/{task_id}/report/rewrite",
    response_model=ReportRewriteOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def post_report_rewrite(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ReportRewriteOut:
    """Write the report again over the shortlisted options, with no new assessment.

    One walk with the report step only (no search, screen, read, analyst or
    page call), through the same admission as Assess. Refused with 409
    ``run_active``, ``nothing_to_rewrite`` (fewer than two shortlisted
    options), ``options_not_assessed`` (a shortlisted option still needs
    assessing: Assess is the action then), ``too_many_options``
    or ``user_capacity``.
    """
    with engine.begin() as conn:
        access = accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True)
        cap = effective_limits(conn, access.row["owner_user_id"], settings=settings).runs
    try:
        opened = open_assessment_walk(
            engine,
            task_id=task_id,
            user_id=user.user_id,
            user_cap=cap,
            report_only=True,
            start_surface="report",
        )
    except AssessmentRefused as exc:
        raise assessment_http_error(exc) from None
    return ReportRewriteOut(capability_run_id=opened.capability_run_id)


@router.post("/{task_id}/shortlist/note", response_model=JobAcceptedOut, status_code=202)
def post_shortlist_note(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    backends: Annotated[RunnerBackends, Depends(get_runner_backends)],
    executor: Annotated[ThreadPoolExecutor, Depends(get_job_executor)],
    process_id: Annotated[uuid.UUID, Depends(get_process_id)],
) -> JobAcceptedOut:
    """Rewrite the shortlist's not-covered note for the places as they stand.

    Owner only. Answers 202 with a job id once the rewrite is allowed; the
    model call runs after the answer. The note is rewritten only when it is
    stale (written against other places, or missing beside a proposal). It
    is written from the plan's outcomes, the option list and the places,
    never a document line, with no changes. The call runs between two short
    transactions and holds no lock or connection: the first reads what the
    call is sent, the second writes the note only if the places are still
    the ones it was written for. History says "Policy Atlas updated the
    shortlist note". The result arrives on the task's stream as
    ``shortlist.note_written`` (``written`` says whether a note was stored)
    or ``shortlist.note_failed``.

    Raises:
        HTTPException: 404 with no longlist, 409 while a walk runs.
    """

    def admitted(conn: Connection) -> Any:
        accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True, for_update=True)
        try:
            admit_longlist_action(conn, task_id=task_id)
        except LonglistRefused as exc:
            raise http_error(exc) from None
        result = repository._latest_longlist_row(conn, task_id)
        if result is None:
            raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
        return result

    with engine.begin() as conn:
        admitted(conn)

    def write_note() -> dict[str, Any]:
        with engine.begin() as conn:
            result = admitted(conn)
            plan = repository._scoping_plan_version(conn, task_id, None)
            current_plan = plan[1] if plan is not None else None
            stored = dict(result.shortlist) if isinstance(result.shortlist, dict) else {}
            places = current_places(conn, task_id)
            if not note_stale(stored, places):
                return {"written": False}
            options, short_places, changes = note_request(conn, task_id, places=places)
        # As the harness does: the stub when the bundle names none.
        writer = backends.longlist if backends.longlist is not None else StubLonglistBackend()
        try:
            with tracing.trace_scope(user_id=user.user_id, session_id=task_id):
                note = call_note(
                    writer,
                    task_id,
                    outcomes=repository._plan_outcomes(current_plan),
                    options=options,
                    places=short_places,
                    changes=changes,
                )
        except Exception as exc:
            log.warning("shortlist.note_failed", task_id=str(task_id), error=type(exc).__name__)
            raise HTTPException(status_code=503, detail=_NOTE_UNAVAILABLE) from None
        with engine.begin() as conn:
            result = admitted(conn)
            if current_places(conn, task_id) != places:
                return {"written": False}
            stored = dict(result.shortlist) if isinstance(result.shortlist, dict) else {}
            conn.execute(
                longlist_result.update()
                .where(longlist_result.c.longlist_result_id == result.longlist_result_id)
                .values(shortlist={**stored, **note_fields(note, places)})
            )
            events.append(
                conn,
                task_id=task_id,
                run_id=None,
                event_type=repository.SHORTLIST_NOTE_UPDATED,
                payload={
                    "actor": "agent",
                    "note": note,
                    "places": [str(place) for place in places],
                    "prompt_version": SHORTLIST_NOTE_PROMPT_VERSION,
                },
            )
        return {"written": True}

    job_id = model_jobs.start(
        engine,
        executor,
        kind="shortlist_note",
        task_id=task_id,
        user_id=user.user_id,
        process_id=process_id,
        work=write_note,
    )
    return JobAcceptedOut(job_id=job_id)


_NOTE_UNAVAILABLE = "The note could not be updated. Try again."
