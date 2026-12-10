"""Opening an assessment run: "Assess these N", and the unattended follow-on.

:func:`open_assessment_walk` is the one opener both surfaces use. Under the
dispatch lock and the task row's lock it takes the admission every walk takes
(no running or paused parentless walk on the task, no assessment run minted
and not yet opened, the executor's and the person's capacity), then picks the
shortlisted options with no ``assessed`` assessment at their current design
version (a ``failed`` one counts as not assessed), writes one ``queued``
``option_assessment`` row for each (the next generation), mints ONE parent
walk on a new intent record (purpose ``assessment``, listing the rows) and
submits it to the walk executor.

"Rewrite the report" opens through the same opener (``report_only``): the
same fence and capacity gate, no assessment row, and a parent walk whose chain
is the report step alone.

The fence is the walk rows' status read under the task row's lock, plus the
assessment intent records minted and not yet opened, so it holds across
processes, not only in this one's memory.
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.app import ApiConflict
from policy_atlas.api.locks import task_lock
from policy_atlas.api.routers.common import active_parentless_walk
from policy_atlas.api.routers.runs import (
    _await_new_run,
    _dispatch_lock,
    _dispatch_run,
    _dispatching_tasks,
    executor_full,
    release_when_open,
    user_at_run_cap,
)
from policy_atlas.core.schema import capability_run, evidence_scope, option_assessment, runs
from policy_atlas.options_scoping.assess.limits import ASSESS_LIMIT
from policy_atlas.options_scoping.assess.report import REPORT_MINIMUM
from policy_atlas.options_scoping.assess.store import (
    OPTION_ASSESSMENT_IDS_KEY,
    OPTION_ASSESSMENT_KEY,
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
from policy_atlas.runtime.runner import RunnerBackends, RunPlanOutcome
from policy_atlas.runtime.scoping_plan import (
    ASSESSMENT_PURPOSE,
    LONGLIST_PURPOSE,
    SHORTLIST_PURPOSE,
    scoping_scope_context,
)

log = structlog.get_logger()

#: When this process started: an assessment record with no walk row yet is a
#: run still queued only if it was minted after this moment.
_PROCESS_STARTED = datetime.now(UTC)

#: How long a minted record with no walk row still counts as a run on its way:
#: well past the ten seconds a start waits for the walk row, so a dispatch that
#: failed before writing the row does not hold the task until a restart.
_MINTED_WINDOW = timedelta(minutes=1)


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
            ``capacity``, ``user_capacity``, ``not_scoping`` or ``no_plan``.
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


def _run_minted_not_opened(conn: Connection, task_id: uuid.UUID) -> bool:
    """An assessment run minted in the last minute whose walk row is not written yet."""
    walk_row = (
        select(capability_run.c.capability_run_id)
        .where(capability_run.c.task_id == evidence_scope.c.task_id)
        .where(capability_run.c.evidence_scope_id == evidence_scope.c.evidence_scope_id)
    )
    return (
        conn.execute(
            select(evidence_scope.c.evidence_scope_id)
            .where(evidence_scope.c.task_id == task_id)
            .where(evidence_scope.c.purpose == ASSESSMENT_PURPOSE)
            .where(evidence_scope.c.context[OPTION_ASSESSMENT_KEY].is_(None))
            .where(
                evidence_scope.c.created_at
                >= max(_PROCESS_STARTED, datetime.now(UTC) - _MINTED_WINDOW)
            )
            .where(~walk_row.exists())
            .limit(1)
        ).first()
        is not None
    )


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
            .where(capability_run.c.status.in_(("queued", "running", "paused")))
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
    capacity: int | None,
    user_cap: int | None,
    report_only: bool,
) -> tuple[OpenedAssessment, dict[str, Any]]:
    """Take the admission and write the rows and the intent record. Call under the lock."""
    now = datetime.now(UTC)
    with engine.begin() as conn:
        task_row = task_lock(conn, task_id)
        if task_row["capability"] != OPTIONS_SCOPING:
            raise AssessmentRefused("not_scoping", "only an options-scoping task assesses options")
        if (
            active_parentless_walk(conn, task_id) is not None
            or _assessment_walk_active(conn, task_id)
            or task_id in _dispatching_tasks
            or _run_minted_not_opened(conn, task_id)
        ):
            raise AssessmentRefused("run_active", "the task already has an active run")
        if executor_full(conn, capacity):
            raise AssessmentRefused("capacity", "the walk executor is at capacity")
        if user_at_run_cap(
            conn, user_id=task_row["owner_user_id"], cap=user_cap
        ):
            raise AssessmentRefused(
                "user_capacity", f"you already have {user_cap} runs in progress"
            )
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
    # After the commit, still under the dispatch lock: a commit that raises
    # leaves no reservation behind to refuse every later start.
    _dispatching_tasks.add(task_id)
    return (
        OpenedAssessment(
            capability_run_id=uuid.uuid4(), evidence_scope_id=scope_id, option_assessment_ids=ids
        ),
        dict(plan_row),
    )


def open_assessment_walk(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    backends: RunnerBackends,
    executor: ThreadPoolExecutor,
    user_id: str,
    user_cap: int | None,
    first_only: bool = False,
    await_run: bool = True,
    report_only: bool = False,
) -> OpenedAssessment:
    """Open one assessment run over the shortlisted options not yet assessed.

    Called outside any transaction. Admits, writes the ``queued`` rows and the
    intent record under the dispatch lock and the task row's lock, submits
    the walk to the walk executor (the capacity gate), then waits for its row
    (``await_run``) or hands the reservation to a short waiter.

    Args:
        engine: Database engine.
        task_id: The options-scoping task.
        backends: The runner backend bundle.
        executor: The walk executor.
        user_id: The user traces are attributed to.
        user_cap: The resolved per-person limit for the task's owner; ``None``
            for no limit.
        first_only: ``False`` (the start route) refuses a shortlist of more than
            ``ASSESS_LIMIT``; ``True`` (the unattended follow-on) takes its
            first ``ASSESS_LIMIT`` in order.
        await_run: Whether to wait for the walk's row before returning.
        report_only: Open a walk that only writes the report again, over the
            shortlisted options already assessed: no assessment row is
            written. Refused unless at least two options hold a place and
            every one is assessed at its current design version.

    Returns:
        The opened run and its assessment rows.

    Raises:
        AssessmentRefused: ``run_active``, ``too_many_options``,
            ``nothing_to_assess``, ``capacity``, ``user_capacity``,
            ``not_scoping`` or ``no_plan``; with ``report_only``,
            ``nothing_to_rewrite`` or ``options_not_assessed`` in place of
            ``nothing_to_assess``.
    """
    with _dispatch_lock:
        opened, plan_row = _admit(
            engine,
            task_id=task_id,
            first_only=first_only,
            # The executor's own width, as ``create_run`` compares against.
            capacity=executor._max_workers,
            user_cap=user_cap,
            report_only=report_only,
        )
        try:
            executor.submit(
                _dispatch_run,
                engine,
                task_id=task_id,
                capability=OPTIONS_SCOPING,
                plan_row=plan_row,
                backends=backends,
                user_id=user_id,
                evidence_scope_id=opened.evidence_scope_id,
                capability_run_id=opened.capability_run_id,
            )
        except BaseException:
            _dispatching_tasks.discard(task_id)
            raise
    log.info(
        "assessment.opened",
        task_id=str(task_id),
        capability_run_id=str(opened.capability_run_id),
        options=len(opened.option_assessment_ids),
    )
    if not await_run:
        release_when_open(engine, task_id=task_id, capability_run_id=opened.capability_run_id)
        return opened
    try:
        _await_new_run(
            engine, task_id=task_id, existing_ids=set(), capability_run_id=opened.capability_run_id
        )
    finally:
        with _dispatch_lock:
            _dispatching_tasks.discard(task_id)
    return opened


def follow_on_assessment(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    ended: RunPlanOutcome,
    backends: RunnerBackends,
    executor: ThreadPoolExecutor,
    user_id: str,
    user_cap: int | None,
) -> OpenedAssessment | None:
    """After an unattended task's longlist or shortlist walk, open the assessment run.

    The standing default of unattended mode stands in for "Assess these N":
    the first ``ASSESS_LIMIT`` options of the proposed shortlist, in its order,
    as a new walk through the capacity gate (never on the worker that ran the
    longlist). A ``steering.decision`` with ``decided_by: standing_default``
    records it on the walk that ended. Does nothing for an attended task, for
    any other walk, or for a walk that failed; a refusal is logged.

    Args:
        engine: Database engine.
        task_id: The task.
        ended: The walk that just ended.
        backends: The runner backend bundle.
        executor: The walk executor.
        user_id: The user traces are attributed to.
        user_cap: The task owner's run limit; ``None`` for no limit.

    Returns:
        The opened run, or ``None``.
    """
    if ended.status not in ("succeeded", "degraded") or ended.capability_run_id is None:
        return None
    walk_id = ended.capability_run_id
    with engine.connect() as conn:
        walk = conn.execute(
            select(
                evidence_scope.c.purpose, capability_run.c.plan_id, capability_run.c.plan_version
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
        plan_row = latest_approved_plan_row(conn, task_id)
        last_run = conn.execute(
            select(runs.c.run_id)
            .where(runs.c.task_id == task_id)
            .where(runs.c.capability_run_id == walk_id)
            .order_by(runs.c.started_at.desc())
            .limit(1)
        ).scalar_one_or_none()
    if walk is None or walk.purpose not in (LONGLIST_PURPOSE, SHORTLIST_PURPOSE):
        return None
    if plan_row is None or plan_row["payload"].get("steering_mode") != "unattended":
        return None
    try:
        opened = open_assessment_walk(
            engine,
            task_id=task_id,
            backends=backends,
            executor=executor,
            user_id=user_id,
            # The task owner's limit, as when the person starts it.
            user_cap=user_cap,
            first_only=True,
            await_run=False,
        )
    except AssessmentRefused as exc:
        log.warning("assessment.follow_on_refused", task_id=str(task_id), reason=exc.reason)
        return None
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
        steering_events.emit_standalone(
            engine,
            task_id=task_id,
            run_id=last_run,
            event_type=steering_events.STEERING_DECISION,
            payload=payload,
        )
    return opened
