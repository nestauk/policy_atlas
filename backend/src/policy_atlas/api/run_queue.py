"""The run queue seen from the start routes: store a run ``queued``, and run a claimed one.

Every surface that starts a walk stores one ``queued`` row with
:func:`queue_run`, inside its own transaction, and starts nothing itself. A
worker (:mod:`policy_atlas.runtime.worker`) claims the row and runs it with
:func:`execute_claim`.
"""

from __future__ import annotations

import uuid
from typing import Any

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from policy_atlas.api.contract.runs import WaitingReason
from policy_atlas.core import events, tracing
from policy_atlas.core.schema import capability_run, task, task_plan
from policy_atlas.runtime import fencing
from policy_atlas.runtime.worker import (
    QUEUE_PAYLOAD_VERSION,
    Claim,
    Worker,
    wake_local_workers,
)

log = structlog.get_logger()

#: Where a run was started (``capability_run.start_surface``).
START_SURFACES = frozenset(
    {
        "start",  # the Start button (POST /runs)
        "toc_check",  # a Theory of change check route
        "confirm_baseline",  # the confirm-baseline card
        "shortlist",  # a shortlist walk (Suggest more, a plan change)
        "assess",  # Assess these options
        "report",  # Rewrite the report
        "add_option",  # add an option (button or chat verb)
        "chat",  # a Task Agent turn that starts a walk
        "check_in",  # a check-in answer
        "follow_on",  # opened by the walk before it
    }
)

#: The deployment ceiling and the lease, as the process settings give them.
_ceiling = 2
_lease_s = 60.0


def configure(*, ceiling: int, lease_s: float) -> None:
    """Set the deployment ceiling and the lease length read by :func:`waiting_reason`."""
    global _ceiling, _lease_s
    _ceiling, _lease_s = ceiling, lease_s


class RunRefused(Exception):
    """A start the queue refuses: ``run_active`` or ``user_capacity``.

    Args:
        reason: The error code.
        message: A sentence for the error body.
    """

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


def check_user_capacity(conn: Connection, *, owner_user_id: str | None, cap: int | None) -> None:
    """Refuse a start when the task owner already holds ``cap`` waiting or running runs.

    Takes a transaction lock for that person first, so two starts by one
    person cannot both pass the count. Call inside the inserting transaction.

    Args:
        conn: The connection, inside the transaction that stores the run.
        owner_user_id: The task's owner; ``None`` is never limited.
        cap: The person's limit (:func:`~policy_atlas.api.routers.common.effective_limits`);
            ``None`` is no limit.

    Raises:
        RunRefused: ``user_capacity``.
    """
    if owner_user_id is None or cap is None:
        return
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"runs:{owner_user_id}"}
    )
    held = conn.execute(
        select(func.count())
        .select_from(capability_run.join(task, task.c.task_id == capability_run.c.task_id))
        .where(task.c.owner_user_id == owner_user_id)
        .where(capability_run.c.status.in_(("queued", "running")))
        .where(capability_run.c.parent_capability_run_id.is_(None))
    ).scalar_one()
    if int(held) >= cap:
        log.info("run.refused", reason="user_capacity", owner_user_id=owner_user_id, cap=cap)
        raise RunRefused("user_capacity", f"you already have {cap} runs in progress")


def queue_run(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    evidence_scope_id: uuid.UUID,
    plan_row: Any,
    started_by: str | None,
    start_surface: str,
    unattended: bool = False,
    capability_run_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
) -> uuid.UUID:
    """Store one parentless run as ``queued``, in the caller's transaction.

    The caller has taken its admission checks (and the person's limit, with
    :func:`check_user_capacity`, unless the run follows another). The
    database allows one waiting, running or paused parentless run for each
    task; a second is refused here as ``run_active``. Call :func:`wake`
    after the transaction commits.

    Args:
        conn: The connection, inside the caller's transaction.
        task_id: The task.
        evidence_scope_id: The intent record the walk runs under.
        plan_row: The plan version the walk runs (``plan_id``, ``version``).
        started_by: Who started it.
        start_surface: One of :data:`START_SURFACES`.
        unattended: Run the plan unattended (the walk does not pause).
        capability_run_id: The run's id; a new one by default.
        payload: More for the worker, kept in ``queue_payload``.

    Returns:
        The run's id.

    Raises:
        RunRefused: ``run_active``.
    """
    if start_surface not in START_SURFACES:
        raise ValueError(f"unknown start surface {start_surface!r}")
    run_id = capability_run_id or uuid.uuid4()
    capability = conn.execute(
        select(task.c.capability).where(task.c.task_id == task_id)
    ).scalar_one()
    queue_payload = {"v": QUEUE_PAYLOAD_VERSION, "unattended": unattended, **(payload or {})}
    savepoint = conn.begin_nested()
    try:
        conn.execute(
            capability_run.insert().values(
                capability_run_id=run_id,
                task_id=task_id,
                evidence_scope_id=evidence_scope_id,
                capability=capability,
                plan_id=plan_row["plan_id"],
                plan_version=plan_row["version"],
                status="queued",
                session_id=task_id,
                started_at=func.now(),
                started_by=started_by,
                start_surface=start_surface,
                queue_payload=queue_payload,
            )
        )
        savepoint.commit()
    except IntegrityError as exc:
        savepoint.rollback()
        if "uq_capr_one_active" not in str(exc.orig):
            raise
        log.info(
            "run.refused", reason="run_active", task_id=str(task_id), start_surface=start_surface
        )
        raise RunRefused("run_active", "the task already has an active run") from None
    events.append(
        conn,
        task_id=task_id,
        run_id=None,
        event_type="run.queued",
        payload={"capability_run_id": str(run_id), "status": "queued"},
    )
    log.info(
        "run.queued",
        capability_run_id=str(run_id),
        task_id=str(task_id),
        capability=capability,
        start_surface=start_surface,
    )
    return run_id


def wake() -> None:
    """Tell this process's workers a run waits (call after the commit)."""
    wake_local_workers()


def waiting_reason(
    conn: Connection, *, status: str, stop_reason: str | None
) -> WaitingReason | None:
    """Why a ``queued`` run still waits, read now.

    Args:
        conn: Open database connection.
        status: The run's status; only ``queued`` has a reason.
        stop_reason: The run's ``stop_reason``.

    Returns:
        ``deploy`` while deploys hold claims (or the run was stopped by one),
        ``ceiling`` when the deployment holds all the runs it may,
        ``no_worker`` when no live worker takes runs, else ``None``.
    """
    if status != "queued":
        return None
    if stop_reason == "deploy" or conn.execute(
        text("SELECT no_claims FROM deploy_state WHERE id = 1")
    ).scalar_one_or_none():
        return "deploy"
    live = conn.execute(
        text(
            """
            SELECT
              (SELECT count(*) FROM capability_run r
                WHERE r.parent_capability_run_id IS NULL AND r.status = 'running'
                  AND EXISTS (SELECT 1 FROM worker w WHERE w.worker_id = r.claimed_by
                              AND w.heartbeat_at > now() - make_interval(secs => :lease))),
              EXISTS (SELECT 1 FROM worker w WHERE w.runs_walks
                      AND w.heartbeat_at > now() - make_interval(secs => :lease))
            """
        ),
        {"lease": _lease_s},
    ).one()
    if live[0] >= _ceiling:
        return "ceiling"
    if not live[1]:
        return "no_worker"
    return None


# --- the worker's side -------------------------------------------------------


def execute_claim(worker: Worker, claim: Claim, *, backends: Any, run_resume: bool) -> None:
    """Run one claimed run to its end on this worker thread.

    A run whose worker's lease ran out is marked ``interrupted`` (resume off),
    or, with resume on, continued through :func:`resume_lost_run`. A run that
    continues after a check-in is continued from its pause. Any other run is
    walked from its start, then the runs that follow it are queued.

    Args:
        worker: The worker that holds the run.
        claim: The claim.
        backends: The process's runner backends.
        run_resume: The ``RUN_RESUME`` setting.
    """
    engine = worker.engine
    if claim.lease_ran_out:
        if run_resume and resume_lost_run(engine, claim, backends=backends):
            return
        _interrupt_tree(engine, claim)
        return
    try:
        if "continuation" in claim.queue_payload:
            _continue_paused(engine, claim, backends=backends)
        else:
            _walk(engine, claim, backends=backends)
    except Exception:
        log.exception(
            "run.dispatch_failed",
            task_id=str(claim.task_id),
            capability_run_id=str(claim.capability_run_id),
        )
        _interrupt(engine, claim)


def _interrupt(engine: Engine, claim: Claim) -> None:
    from policy_atlas.api import continuation

    continuation.mark_interrupted_best_effort(
        engine, task_id=claim.task_id, capability_run_id=claim.capability_run_id
    )


def _interrupt_tree(engine: Engine, claim: Claim) -> None:
    """End a lost run and every child walk it left on its way, ``interrupted``."""
    from policy_atlas.api import continuation

    with engine.connect() as conn:
        children = conn.execute(
            text(
                """
                WITH RECURSIVE tree AS (
                    SELECT capability_run_id FROM capability_run
                    WHERE parent_capability_run_id = :root
                    UNION ALL
                    SELECT c.capability_run_id FROM capability_run c
                    JOIN tree ON c.parent_capability_run_id = tree.capability_run_id
                )
                SELECT r.capability_run_id FROM capability_run r JOIN tree USING (capability_run_id)
                WHERE r.status IN ('queued', 'running', 'paused')
                """
            ),
            {"root": claim.capability_run_id},
        ).scalars().all()
    for child in children:
        continuation.mark_interrupted_best_effort(
            engine, task_id=claim.task_id, capability_run_id=child
        )
    _interrupt(engine, claim)


def resume_lost_run(engine: Engine, claim: Claim, *, backends: Any) -> bool:
    """Carry on a run whose worker died; the one place a true resume will go.

    For now only a run with a stored pause snapshot can carry on: it is
    continued from that pause with the decision it was continued with, as a
    check-in answer continues it.

    Args:
        engine: Database engine.
        claim: The claim of the run whose lease ran out.
        backends: The process's runner backends.

    Returns:
        Whether the run was carried on; ``False`` leaves it to be interrupted.
    """
    from policy_atlas.api import continuation

    with engine.connect() as conn:
        parked = continuation.has_pause_snapshot(
            conn, task_id=claim.task_id, capability_run_id=claim.capability_run_id
        )
    if not parked:
        return False
    try:
        _execute_continuation(engine, claim, backends=backends)
    except Exception:
        log.exception("run.resume_failed", capability_run_id=str(claim.capability_run_id))
        _interrupt(engine, claim)
    return True


def _continue_paused(engine: Engine, claim: Claim, *, backends: Any) -> None:
    """Continue a run a check-in answer queued again; the claim event stays as history."""
    from policy_atlas.api import continuation

    pointer = claim.queue_payload["continuation"]
    fencing.fenced_write(
        engine,
        lambda conn: continuation.record_claim(
            conn,
            task_id=claim.task_id,
            capability_run_id=claim.capability_run_id,
            requested_event_id=uuid.UUID(pointer["requested_event_id"]),
            decision_event_id=uuid.UUID(pointer["decision_event_id"]),
        ),
        name="continuation.claimed",
    )
    _execute_continuation(engine, claim, backends=backends)


def _execute_continuation(engine: Engine, claim: Claim, *, backends: Any) -> None:
    from policy_atlas.api import continuation
    from policy_atlas.api.deps import get_agent_backend
    from policy_atlas.api.run_io import ParkIO

    pointer = claim.queue_payload.get("continuation") or {}
    # The person who answered drives everything after the resume.
    with tracing.trace_scope(user_id=pointer.get("by") or claim.started_by):
        continuation.execute_continuation(
            engine,
            task_id=claim.task_id,
            capability_run_id=claim.capability_run_id,
            backends=backends,
            io=ParkIO(),
            agent=get_agent_backend() if claim.queue_payload.get("agent", True) else None,
        )


def _walk(engine: Engine, claim: Claim, *, backends: Any) -> None:
    """Walk a new run from its own plan version, then queue what follows it."""
    from policy_atlas.api.run_io import ParkIO
    from policy_atlas.runtime.capability_registry import validate_plan
    from policy_atlas.runtime.option_search import unattended_plan
    from policy_atlas.runtime.runner import run_plan

    with engine.connect() as conn:
        row = conn.execute(
            select(capability_run.c.evidence_scope_id, task_plan)
            .select_from(
                capability_run.join(task_plan, task_plan.c.plan_id == capability_run.c.plan_id)
            )
            .where(capability_run.c.capability_run_id == claim.capability_run_id)
        ).mappings().one()
    try:
        with tracing.trace_scope(session_id=claim.task_id, user_id=claim.started_by):
            outcome = run_plan(
                engine,
                task_id=claim.task_id,
                evidence_scope_id=row["evidence_scope_id"],
                plan=(
                    unattended_plan(row["payload"])
                    if claim.queue_payload.get("unattended")
                    else validate_plan(claim.capability, row["payload"])
                ),
                plan_id=row["plan_id"],
                plan_version=row["version"],
                plan_row_id=row["plan_id"],
                backends=backends,
                io=ParkIO(),
                session_id=claim.task_id,
                capability_run_id=claim.capability_run_id,
            )
    except Exception:
        log.exception(
            "run.dispatch_failed",
            task_id=str(claim.task_id),
            capability_run_id=str(claim.capability_run_id),
        )
        _interrupt(engine, claim)
        # A check that waited behind this walk still gets its turn.
        _queue_follow_ons(engine, claim, None)
        return
    _queue_follow_ons(engine, claim, outcome)


def _queue_follow_ons(engine: Engine, claim: Claim, outcome: Any) -> None:
    """Queue the runs that follow a walk that ended: each one a ``queued`` row.

    The unattended longlist after a baseline, the Theory of change check
    after its draft (and the messages a check posts), a check that waited
    behind this walk, and the unattended assessment after a longlist or
    shortlist. A failure here is logged; the walk that ended stays ended.
    """
    from policy_atlas.runtime.capability_registry import OPTIONS_SCOPING, THEORY_OF_CHANGE
    from policy_atlas.runtime.scoping_plan import LONGLIST_PURPOSE

    queued = False
    try:
        if outcome is not None and outcome.follow_on == LONGLIST_PURPOSE:
            from policy_atlas.api.longlist_start import LonglistRefused, admit_and_mint

            try:
                admit_and_mint(
                    engine, task_id=claim.task_id, follow_on=True, started_by=claim.started_by
                )
                queued = True
            except LonglistRefused as exc:
                log.warning(
                    "api.follow_on_longlist_refused", task_id=str(claim.task_id), reason=exc.reason
                )
        if claim.capability == THEORY_OF_CHANGE:
            from policy_atlas.api.toc_start import run_toc_sequence, take_queued_check

            if outcome is not None and run_toc_sequence(
                engine, task_id=claim.task_id, first_outcome=outcome
            ):
                queued = True
            if take_queued_check(
                engine, task_id=claim.task_id, ended_run_id=claim.capability_run_id
            ):
                queued = True
        if outcome is not None and claim.capability == OPTIONS_SCOPING:
            from policy_atlas.api.assessment_start import follow_on_assessment

            if follow_on_assessment(engine, task_id=claim.task_id, ended=outcome) is not None:
                queued = True
    except Exception:
        log.exception("api.follow_on_failed", task_id=str(claim.task_id))
    if queued:
        wake()
