"""Opening an assessment run: "Assess these N", and the unattended follow-on.

:func:`open_assessment_walk` is the one opener both surfaces use. Under the
task row's lock it takes the admission every walk takes (no queued, running or
paused parentless walk on the task, no assessment walk on its way, and the
person's limit unless the run follows another), then picks the shortlisted
options with no ``assessed`` assessment at their current design version (a
``failed`` one counts as not assessed), writes one ``queued``
``option_assessment`` row for each (the next generation), mints ONE parent
walk on a new intent record (purpose ``assessment``, listing the rows) and
stores it as a ``queued`` run, all in one transaction.

"Rewrite the report" opens through the same opener (``report_only``): the
same fence, no assessment row, and a parent walk whose chain is the report
step alone.

The fence is the walk rows' status read under the task row's lock, and the
database's rule of one active parentless walk for each task, so it holds
across processes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import structlog
from sqlalchemy import func, select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.app import ApiConflict
from policy_atlas.api.locks import task_lock
from policy_atlas.api.routers.common import active_parentless_walk
from policy_atlas.api.run_queue import RunRefused, check_user_capacity, queue_run, wake
from policy_atlas.core import run_status
from policy_atlas.core.schema import capability_run, evidence_scope, option_assessment, runs
from policy_atlas.options_scoping.assess.limits import ASSESS_LIMIT
from policy_atlas.options_scoping.assess.report import REPORT_MINIMUM
from policy_atlas.options_scoping.assess.store import (
    OPTION_ASSESSMENT_IDS_KEY,
    REPORT_ONLY_KEY,
    STOPPED_RUN_REASON,
    fail_unfinished,
    shortlisted_options,
)
from policy_atlas.runtime import steering_events
from policy_atlas.runtime.capability_registry import (
    OPTIONS_SCOPING,
    expect_scoping_plan,
    latest_approved_plan_row,
    validate_plan,
)
from policy_atlas.runtime.runner import RunPlanOutcome
from policy_atlas.runtime.scoping_plan import (
    ASSESSMENT_PURPOSE,
    LONGLIST_PURPOSE,
    SHORTLIST_PURPOSE,
    scoping_scope_context,
)

log = structlog.get_logger()

class AssessmentRefused(Exception):
    """An assessment run could not be opened.

    Args:
        reason: ``run_active`` (another walk runs on the task),
            ``too_many_options`` (the shortlist holds more than
            ``ASSESS_LIMIT``), ``nothing_to_assess`` (every shortlisted
            option is assessed at its current design version, or none is
            shortlisted), ``nothing_to_rewrite`` (a report rewrite with fewer
            than two shortlisted options), ``options_not_assessed`` (a report
            rewrite while a shortlisted option still needs assessing),
            ``user_capacity``, ``not_scoping`` or ``no_plan``.
        message: A sentence for the error body.
    """

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


def http_error(refusal: AssessmentRefused) -> Exception:
    """Map a refusal onto the error the start route raises.

    Args:
        refusal: The opener's refusal.

    Returns:
        ``ApiConflict`` (409, the reason as its code), except ``not_scoping``
        and ``no_plan``, which are a 422.
    """
    from fastapi import HTTPException

    if refusal.reason in {"not_scoping", "no_plan"}:
        return HTTPException(status_code=422, detail=refusal.message)
    return ApiConflict(refusal.reason, refusal.message)


@dataclass(frozen=True)
class OpenedAssessment:
    """An assessment run admitted, minted and submitted.

    Args:
        capability_run_id: The parent walk.
        evidence_scope_id: Its intent record.
        option_assessment_ids: The rows it assesses, in shortlist order.
    """

    capability_run_id: uuid.UUID
    evidence_scope_id: uuid.UUID
    option_assessment_ids: list[uuid.UUID]


def _assessment_walk_active(conn: Connection, task_id: uuid.UUID) -> bool:
    """Any walk with the assessment purpose on the task still running or paused.

    An option walk counts: its parent may have ended while it runs on.
    """
    return (
        conn.execute(
            select(capability_run.c.capability_run_id)
            .join(
                evidence_scope,
                (evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
                & (evidence_scope.c.task_id == capability_run.c.task_id),
            )
            .where(capability_run.c.task_id == task_id)
            .where(capability_run.c.status.in_(run_status.ACTIVE))
            .where(evidence_scope.c.purpose == ASSESSMENT_PURPOSE)
            .limit(1)
        ).first()
        is not None
    )


def _admit(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    first_only: bool,
    user_cap: int | None,
    report_only: bool,
    follow_on: bool,
    started_by: str | None,
    start_surface: str,
) -> OpenedAssessment:
    """Take the admission and write the rows, the intent record and the ``queued`` run."""
    with engine.begin() as conn:
        opened = _admit_in(
            conn,
            task_id=task_id,
            first_only=first_only,
            user_cap=user_cap,
            report_only=report_only,
            follow_on=follow_on,
            started_by=started_by,
            start_surface=start_surface,
        )
    wake()
    return opened


def _admit_in(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    first_only: bool,
    user_cap: int | None,
    report_only: bool,
    follow_on: bool,
    started_by: str | None,
    start_surface: str,
) -> OpenedAssessment:
    """:func:`_admit` inside the caller's transaction (call :func:`wake` after it commits)."""
    now = datetime.now(UTC)
    task_row = task_lock(conn, task_id)
    if task_row["capability"] != OPTIONS_SCOPING:
        raise AssessmentRefused("not_scoping", "only an options-scoping task assesses options")
    if active_parentless_walk(conn, task_id) is not None or _assessment_walk_active(
        conn, task_id
    ):
        raise AssessmentRefused("run_active", "the task already has an active run")
    if not follow_on:
        try:
            check_user_capacity(conn, owner_user_id=task_row["owner_user_id"], cap=user_cap)
        except RunRefused as exc:
            raise AssessmentRefused(exc.reason, exc.message) from None
    plan_row = latest_approved_plan_row(conn, task_id)
    if plan_row is None:
        raise AssessmentRefused("no_plan", "the task has no approved plan")
    expect_scoping_plan(validate_plan(OPTIONS_SCOPING, plan_row["payload"]))
    places = shortlisted_options(conn, task_id)
    if first_only:
        places = places[:ASSESS_LIMIT]
    elif len(places) > ASSESS_LIMIT:
        raise AssessmentRefused(
            "too_many_options",
            f"at most {ASSESS_LIMIT} options can be assessed at once — take "
            f"{len(places) - ASSESS_LIMIT} off the shortlist first",
        )
    assessed = set(
        conn.execute(
            select(option_assessment.c.option_id, option_assessment.c.design_version)
            .where(option_assessment.c.task_id == task_id)
            .where(option_assessment.c.state == "assessed")
        ).tuples()
    )
    to_assess = [row for row in places if (row.option_id, row.design_version) not in assessed]
    if report_only:
        if len(places) < REPORT_MINIMUM:
            raise AssessmentRefused(
                "nothing_to_rewrite", "a report needs two shortlisted options"
            )
        if to_assess:
            raise AssessmentRefused(
                "options_not_assessed",
                f"{len(to_assess)} shortlisted option(s) need assessing first",
            )
    elif not to_assess:
        raise AssessmentRefused(
            "nothing_to_assess",
            "every shortlisted option is already assessed at its current design",
        )
    # No assessment walk is active or on its way (the fence above), so a
    # row still on its way belongs to a run that stopped without ending it.
    fail_unfinished(
        conn,
        task_id=task_id,
        ids=None,
        reason=STOPPED_RUN_REASON,
    )
    generations = {
        (option_id, design_version): generation
        for option_id, design_version, generation in conn.execute(
            select(
                option_assessment.c.option_id,
                option_assessment.c.design_version,
                func.max(option_assessment.c.generation),
            )
            .where(option_assessment.c.task_id == task_id)
            .where(option_assessment.c.option_id.in_([row.option_id for row in to_assess]))
            .group_by(option_assessment.c.option_id, option_assessment.c.design_version)
        ).tuples()
    }
    ids: list[uuid.UUID] = []
    for row in to_assess:
        assessment_id = uuid.uuid4()
        ids.append(assessment_id)
        conn.execute(
            option_assessment.insert().values(
                option_assessment_id=assessment_id,
                task_id=task_id,
                option_id=row.option_id,
                design_version=row.design_version,
                generation=int(generations.get((row.option_id, row.design_version)) or 0)
                + 1,
                state="queued",
                plan_version=int(plan_row["version"]),
                created_at=now,
                updated_at=now,
            )
        )
    scope_id = uuid.uuid4()
    conn.execute(
        evidence_scope.insert().values(
            evidence_scope_id=scope_id,
            task_id=task_id,
            intent="assessment",
            context=scoping_scope_context(
                {
                    "capability": OPTIONS_SCOPING,
                    OPTION_ASSESSMENT_IDS_KEY: [str(value) for value in ids],
                    **({REPORT_ONLY_KEY: True} if report_only else {}),
                }
            ),
            created_at=now,
            purpose=ASSESSMENT_PURPOSE,
            plan_id=plan_row["plan_id"],
        )
    )
    try:
        walk_id = queue_run(
            conn,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan_row=plan_row,
            started_by=started_by,
            start_surface="follow_on" if follow_on else start_surface,
            # An assessment walk does not pause.
            unattended=True,
        )
    except RunRefused as exc:
        raise AssessmentRefused(exc.reason, exc.message) from None
    return OpenedAssessment(
        capability_run_id=walk_id, evidence_scope_id=scope_id, option_assessment_ids=ids
    )


def open_assessment_walk(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    user_id: str | None,
    user_cap: int | None,
    first_only: bool = False,
    report_only: bool = False,
    follow_on: bool = False,
    start_surface: str = "assess",
) -> OpenedAssessment:
    """Store one assessment run over the shortlisted options not yet assessed, ``queued``.

    Called outside any transaction. Admits, writes the ``queued`` assessment
    rows, the intent record and the ``queued`` run in one transaction under
    the task row's lock.

    Args:
        engine: Database engine.
        task_id: The options-scoping task.
        user_id: Who started it.
        user_cap: The resolved per-person limit for the task's owner; ``None``
            for no limit.
        first_only: ``False`` (the start route) refuses a shortlist of more than
            ``ASSESS_LIMIT``; ``True`` (the unattended follow-on) takes its
            first ``ASSESS_LIMIT`` in order.
        report_only: Open a walk that only writes the report again, over the
            shortlisted options already assessed: no assessment row is
            written. Refused unless at least two options hold a place and
            every one is assessed at its current design version.
        follow_on: ``True`` for the unattended follow-on, which the limit for
            each person never refuses.
        start_surface: Where it was started.

    Returns:
        The stored run and its assessment rows.

    Raises:
        AssessmentRefused: ``run_active``, ``too_many_options``,
            ``nothing_to_assess``, ``user_capacity``,
            ``not_scoping`` or ``no_plan``; with ``report_only``,
            ``nothing_to_rewrite`` or ``options_not_assessed`` in place of
            ``nothing_to_assess``.
    """
    opened = _admit(
        engine,
        task_id=task_id,
        first_only=first_only,
        user_cap=user_cap,
        report_only=report_only,
        follow_on=follow_on,
        started_by=user_id,
        start_surface=start_surface,
    )
    log.info(
        "assessment.opened",
        task_id=str(task_id),
        capability_run_id=str(opened.capability_run_id),
        options=len(opened.option_assessment_ids),
    )
    return opened


def follow_on_assessment(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    ended: RunPlanOutcome,
) -> OpenedAssessment | None:
    """:func:`queue_follow_on_assessment` in a transaction of its own.

    Args:
        engine: Database engine.
        task_id: The task.
        ended: The walk that just ended.

    Returns:
        The opened run, or ``None``.
    """
    if ended.capability_run_id is None:
        return None
    with engine.begin() as conn:
        opened = queue_follow_on_assessment(
            conn, task_id=task_id, walk_id=ended.capability_run_id, status=ended.status
        )
    if opened is not None:
        wake()
    return opened


def queue_follow_on_assessment(
    conn: Connection, *, task_id: uuid.UUID, walk_id: uuid.UUID, status: str
) -> OpenedAssessment | None:
    """After an unattended task's longlist or shortlist walk, store the assessment run.

    The standing default of unattended mode stands in for "Assess these N":
    the first ``ASSESS_LIMIT`` options of the proposed shortlist, in its order,
    as a new ``queued`` run, which the limit for each person never refuses. A
    ``steering.decision`` with ``decided_by: standing_default``
    records it on the walk that ended. Does nothing for an attended task, for
    any other walk, or for a walk that failed; a refusal is logged and
    stores nothing. A worker calls this inside the transaction that ends the
    walk; call :func:`wake` after the commit.

    Args:
        conn: A connection inside the caller's transaction.
        task_id: The task.
        walk_id: The walk that ended.
        status: How it ended.

    Returns:
        The opened run, or ``None``.
    """
    if status not in run_status.WITH_RESULT:
        return None
    walk = conn.execute(
        select(
            evidence_scope.c.purpose,
            capability_run.c.plan_id,
            capability_run.c.plan_version,
            capability_run.c.started_by,
        )
        .select_from(
            capability_run.join(
                evidence_scope,
                (evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
                & (evidence_scope.c.task_id == capability_run.c.task_id),
            )
        )
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == walk_id)
    ).one_or_none()
    if walk is None or walk.purpose not in (LONGLIST_PURPOSE, SHORTLIST_PURPOSE):
        return None
    plan_row = latest_approved_plan_row(conn, task_id)
    if plan_row is None or plan_row["payload"].get("steering_mode") != "unattended":
        return None
    last_run = conn.execute(
        select(runs.c.run_id)
        .where(runs.c.task_id == task_id)
        .where(runs.c.capability_run_id == walk_id)
        .order_by(runs.c.started_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    savepoint = conn.begin_nested()
    try:
        opened = _admit_in(
            conn,
            task_id=task_id,
            first_only=True,
            user_cap=None,
            report_only=False,
            follow_on=True,
            started_by=walk.started_by,
            start_surface="assess",
        )
    except AssessmentRefused as exc:
        savepoint.rollback()
        log.warning("assessment.follow_on_refused", task_id=str(task_id), reason=exc.reason)
        return None
    savepoint.commit()
    log.info(
        "assessment.opened",
        task_id=str(task_id),
        capability_run_id=str(opened.capability_run_id),
        options=len(opened.option_assessment_ids),
    )
    payload = steering_events.decision_payload(
        steering_events.base_payload(
            capability_run_id=walk_id,
            plan_id=walk.plan_id,
            plan_version=walk.plan_version,
            boundary="walk",
        ),
        decided_by="standing_default",
        authored_by="standing_default",
        response="continue",
        interpreted_action={
            "action": "assess",
            "capability_run_id": str(opened.capability_run_id),
            "option_assessment_ids": [str(value) for value in opened.option_assessment_ids],
        },
        confirmed=True,
    )
    if last_run is not None:
        steering_events.emit(
            conn,
            task_id=task_id,
            run_id=last_run,
            event_type=steering_events.STEERING_DECISION,
            payload=payload,
        )
    return opened
