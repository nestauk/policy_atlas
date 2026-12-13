"""The run queue seen from the start routes: store a run ``queued``, and run a claimed one.

Every surface that starts a walk stores one ``queued`` row with
:func:`queue_run`, inside its own transaction, and starts nothing itself. A
worker (:mod:`policy_atlas.runtime.worker`) claims the row and runs it with
:func:`execute_claim`.
"""

from __future__ import annotations

import functools
import uuid
from collections.abc import Mapping
from typing import Any

import structlog
from sqlalchemy import bindparam, func, select, text, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection, Engine, RowMapping
from sqlalchemy.exc import IntegrityError

from policy_atlas.api.contract.runs import RunEndReason, WaitingReason
from policy_atlas.api.locks import task_lock
from policy_atlas.core import (
    advisory_locks,
    claims,
    events,
    metrics,
    otel,
    run_status,
    token_day,
    tracing,
)
from policy_atlas.core.run_status import parentless_walk
from policy_atlas.core.schema import capability_run, task, task_plan
from policy_atlas.runtime import fencing, option_search, stops
from policy_atlas.runtime.continuation_state import ContinuationState
from policy_atlas.runtime.runner import WalkEnd
from policy_atlas.runtime.worker import (
    QUEUE_PAYLOAD_VERSION,
    RESUME_KEY,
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
    advisory_locks.take(conn, advisory_locks.runs_of(owner_user_id))
    held = conn.execute(
        select(func.count())
        .select_from(capability_run.join(task, task.c.task_id == capability_run.c.task_id))
        .where(task.c.owner_user_id == owner_user_id)
        .where(capability_run.c.status.in_(("queued", "running")))
        .where(parentless_walk())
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
    task; a second is refused here as ``run_active``. Call :func:`wake_local_workers`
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
    link = otel.link_to_current(run_id)
    if link is not None:
        queue_payload[otel.LINK_KEY] = link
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
    events.on_commit(conn, functools.partial(metrics.count, "RunsStarted", capability=capability))
    log.info(
        "run.queued",
        capability_run_id=str(run_id),
        task_id=str(task_id),
        capability=capability,
        start_surface=start_surface,
    )
    return run_id


def run_end_facts(row: Mapping[str, Any] | RowMapping) -> dict[str, Any]:
    """What a run's row says about a stop asked for and how the run ended, for the reads.

    Read from stored facts only: the stop flag, the status and the
    crash-resume count against :data:`CRASH_RESUME_LIMIT`.

    Args:
        row: A ``capability_run`` row (``status``, ``stop_reason``, ``crash_resumes``).

    Returns:
        ``stop_requested`` and ``end_reason`` (see ``RunOut``).
    """
    status = row["status"]
    cancelled = row.get("stop_reason") == stops.CANCEL
    end_reason: RunEndReason | None = None
    if status == "aborted" and cancelled:
        end_reason = "cancelled"
    elif status == "interrupted" and int(row.get("crash_resumes") or 0) > CRASH_RESUME_LIMIT:
        end_reason = "resumes_exhausted"
    return {"stop_requested": status == "running" and cancelled, "end_reason": end_reason}


#: The queue's load now: parentless runs waiting, running, waiting or running,
#: and the live processes that take runs.
_LOAD = text(
    """
    SELECT
      (SELECT count(*) FROM capability_run
        WHERE parent_capability_run_id IS NULL AND status = 'queued') AS waiting,
      (SELECT count(*) FROM capability_run
        WHERE parent_capability_run_id IS NULL AND status = 'running') AS running,
      (SELECT count(*) FROM capability_run
        WHERE parent_capability_run_id IS NULL AND status IN ('queued', 'running')) AS active,
      (SELECT count(*) FROM worker
        WHERE runs_walks AND heartbeat_at > now() - make_interval(secs => :lease)) AS walkers
    """
)


def publish_load(engine: Engine, *, lease_s: float) -> None:
    """Publish ``RunsWaiting``, ``RunsRunning`` and ``RunsPerLiveWorker`` for the whole deployment.

    Every process calls this on its timer, and each publishes the same
    deployment-wide figures from one query, never its own share. The alarms
    and the workers' scaling read the maximum and the average of each minute,
    which several copies of one value leave unchanged, so nothing is counted
    twice. An idle queue publishes 0, so the scaling never sees missing data.

    Args:
        engine: Database engine.
        lease_s: How old a heartbeat may be and still count as live.
    """
    if not metrics.enabled():
        return
    with engine.connect() as conn:
        load = conn.execute(_LOAD, {"lease": lease_s}).one()
    metrics.gauge("RunsWaiting", load.waiting)
    metrics.gauge("RunsRunning", load.running)
    # With no live worker the runs that wait still count, as if for one.
    metrics.gauge("RunsPerLiveWorker", load.active / max(load.walkers, 1))


def token_guard_holds(row: Mapping[str, Any] | RowMapping) -> bool:
    """Whether the day's token guard, while shut, holds this queued run back.

    The guard holds back only a new start: a run never claimed that does not
    continue after a check-in. Any other queued run is still claimed.

    Args:
        row: A ``capability_run`` row (``first_claimed_at``, ``queue_payload``).

    Returns:
        Whether the guard holds it back.
    """
    return row.get("first_claimed_at") is None and "continuation" not in (
        row.get("queue_payload") or {}
    )


def waiting_reason(
    conn: Connection, *, status: str, stop_reason: str | None, token_held: bool = True
) -> WaitingReason | None:
    """Why a ``queued`` run still waits, read now.

    Args:
        conn: Open database connection.
        status: The run's status; only ``queued`` has a reason.
        stop_reason: The run's ``stop_reason``.
        token_held: Whether the token guard would hold this run back when shut
            (:func:`token_guard_holds`); a new start by default.

    Returns:
        ``deploy`` while deploys hold claims (or the run was stopped by one),
        ``token_limit`` while the day's tokens are above the set share of the
        cap and the guard holds this run back,
        ``ceiling`` when the deployment holds all the runs it may,
        ``no_worker`` when no live worker takes runs, else ``None``.
    """
    if status != "queued":
        return None
    if stop_reason == stops.DEPLOY or claims.claims_held(conn):
        return "deploy"
    if token_held and not token_day.guard_open(conn):
        return "token_limit"
    live = conn.execute(
        text(f"SELECT ({claims.LIVE_RUNS_SQL}), {claims.WALK_WORKER_SQL}"), {"lease": _lease_s}
    ).one()
    if live[0] >= _ceiling:
        return "ceiling"
    if not live[1]:
        return "no_worker"
    return None


# --- cancelling a run ----------------------------------------------------------


def cancel_run(
    engine: Engine, conn: Connection, *, task_id: uuid.UUID, run_id: uuid.UUID, actor: str
) -> str | None:
    """Cancel one run, in the caller's transaction.

    Takes the task row, then the run's row (``FOR NO KEY UPDATE``). Sets the
    stop flag (``cancel``) on the run and every walk under it that has not
    ended. A ``queued`` run ends ``aborted`` at once; a ``paused`` one as a
    check-in's abort answer ends it. A ``running`` run ends ``aborted`` at its
    next step end, or at once from a join, on the worker that holds it. A
    cancelled run starts nothing after it; the Theory of change checks that
    waited behind it are still queued, unless the run is itself a check (its
    Stop drops them, as Stop always has). A run that has ended is left as it is.
    The cancel of a ``running`` run writes ``run.stop_requested``, so every
    open view of the task re-reads it before the step ends.

    Args:
        engine: Database engine (a paused run's state is read through it).
        conn: A connection inside the caller's transaction.
        task_id: The task.
        run_id: The run (a parentless walk).
        actor: Who cancelled it, for the log.

    Returns:
        The run's status before the cancel, or ``None`` when ``run_id`` is not
        a parentless walk of the task.
    """
    from policy_atlas.api import continuation
    from policy_atlas.api.toc_start import clear_queue, walk_kind
    from policy_atlas.runtime.toc_plan import TOC_WALK_CHECK

    task_lock(conn, task_id)
    row = conn.execute(
        select(capability_run.c.status, capability_run.c.parent_capability_run_id)
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == run_id)
        .with_for_update(key_share=True)
    ).one_or_none()
    if row is None or row.parent_capability_run_id is not None:
        return None
    if row.status not in run_status.ACTIVE:
        return str(row.status)
    if walk_kind(conn, task_id=task_id, capability_run_id=run_id) == TOC_WALK_CHECK:
        clear_queue(conn, task_id)
    stops.cancel_tree(conn, root_id=run_id)
    if row.status == "paused" and continuation.abort_paused(
        engine, conn, task_id=task_id, capability_run_id=run_id, actor=actor
    ):
        continuation.end_walk_tree(conn, task_id=task_id, root_id=run_id, status="aborted")
    elif row.status != "running":
        end_cancelled(conn, task_id=task_id, run_id=run_id)
    else:
        # It ends at its step end; other views of the task re-read it now.
        events.append(
            conn,
            task_id=task_id,
            run_id=None,
            event_type=stops.STOP_REQUESTED_EVENT,
            payload={"capability_run_id": str(run_id)},
        )
    log.info(
        "run.cancelled",
        task_id=str(task_id),
        capability_run_id=str(run_id),
        status=row.status,
        actor=actor,
    )
    return str(row.status)


def end_cancelled(conn: Connection, *, task_id: uuid.UUID, run_id: uuid.UUID) -> None:
    """End a cancelled run and every walk under it ``aborted``, in the caller's transaction.

    Its plan goes to the state a check-in's abort gives it; the Theory of
    change checks that waited behind it are queued.

    Args:
        conn: A connection inside the caller's transaction.
        task_id: The task.
        run_id: The run.
    """
    from policy_atlas.api import continuation

    task_lock(conn, task_id)
    _abandon_plan_of_cancelled(conn, task_id=task_id, run_id=run_id)
    continuation.end_walk_tree(conn, task_id=task_id, root_id=run_id, status="aborted")


def _abandon_plan_of_cancelled(conn: Connection, *, task_id: uuid.UUID, run_id: uuid.UUID) -> None:
    """Flip a cancelled run's plan to ``abandoned``, as a check-in's abort answer does.

    Only for a walk that could meet a check-in: one run unattended (a
    longlist, shortlist or assessment walk, any walk of an unattended plan, a
    Theory of change walk) never pauses, so a check-in's abort never reaches
    it, and its plan stays as it is. The plan is the run's own version, and a
    version a check-in amended it to.
    """
    run = conn.execute(
        select(
            capability_run.c.plan_version,
            capability_run.c.queue_payload,
            task_plan.c.payload,
        )
        .select_from(
            capability_run.join(task_plan, task_plan.c.plan_id == capability_run.c.plan_id)
        )
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == run_id)
    ).one_or_none()
    if (
        run is None
        or (run.queue_payload or {}).get("unattended")
        or (run.payload or {}).get("steering_mode") == "unattended"
    ):
        return
    conn.execute(
        update(task_plan)
        .where(task_plan.c.task_id == task_id)
        .where(task_plan.c.status == "approved")
        .where(task_plan.c.version >= run.plan_version)
        .values(status="abandoned")
    )


# --- the worker's side -------------------------------------------------------


def execute_claim(worker: Worker, claim: Claim, *, backends: Any, run_resume: bool) -> None:
    """Run one claimed run to its end on this worker thread.

    The stop flag is read first: a run cancelled while its worker was gone
    ends ``aborted`` and is not run again. A run whose worker's lease ran out
    is marked ``interrupted`` (resume off), or, with resume on, continued
    through :func:`resume_lost_run`. A run that continues after a check-in is
    continued from its pause. Any other run is walked from its start. The runs
    that follow a walk are stored in the transaction that ends it
    (:func:`_after_walk`). A run a deploy stops at a step end goes to
    :func:`release_for_deploy`.

    Args:
        worker: The worker that holds the run.
        claim: The claim.
        backends: The process's runner backends.
        run_resume: The ``RUN_RESUME`` setting.
    """
    from policy_atlas.runtime.runner import on_walk_end

    engine = worker.engine
    with (
        structlog.contextvars.bound_contextvars(
            capability_run_id=str(claim.capability_run_id), task_id=str(claim.task_id)
        ),
        otel.run_span(
            capability_run_id=claim.capability_run_id,
            task_id=claim.task_id,
            capability=claim.capability,
            start_surface=claim.start_surface,
            link=claim.queue_payload.get(otel.LINK_KEY),
            fence=claim.fence,
            # A later claim has no queue wait: it took the run over.
            resumed=claim.queue_wait_s is None,
        ),
        on_walk_end(functools.partial(_after_walk, claim=claim)),
        metrics.first_event_clock(claim.queue_wait_s),
    ):
        try:
            if claim.stop_reason == stops.CANCEL:
                fencing.fenced_write(
                    engine,
                    lambda conn: end_cancelled(
                        conn, task_id=claim.task_id, run_id=claim.capability_run_id
                    ),
                    name="run.cancelled",
                )
            elif claim.lease_ran_out or claim.queue_payload.get(RESUME_KEY):
                if run_resume:
                    resume_lost_run(engine, claim, backends=backends)
                else:
                    _interrupt_tree(engine, claim)
            elif "continuation" in claim.queue_payload:
                _continue_paused(engine, claim, backends=backends)
            else:
                _walk(engine, claim, backends=backends)
        except stops.WalkStopped:
            # Only a deploy stop leaves a parentless walk this way.
            release_for_deploy(engine, claim, run_resume=run_resume)
        except Exception:
            log.exception(
                "run.dispatch_failed",
                task_id=str(claim.task_id),
                capability_run_id=str(claim.capability_run_id),
            )
            # The runner already stopped the children its fan-outs started.
            _interrupt_tree(engine, claim, children=False)
    # A run this one queued (a follow-on, a check that waited) is taken now.
    wake_local_workers()


def release_for_deploy(engine: Engine, claim: Claim, *, run_resume: bool) -> None:
    """Hand back a run a deploy stopped at a step end; the one place that decides its fate.

    With resume on, the run goes back to ``queued``, whole: its stored state
    and its child walks stay as they are, and the worker that claims it next
    goes on from its last finished step and takes its children as it finds
    them (:func:`resume_lost_run`). No failure is shown. With resume off it
    ends ``interrupted`` with every walk under it, as a lost run does.

    Args:
        engine: Database engine.
        claim: The claim of the stopped run.
        run_resume: The ``RUN_RESUME`` setting.
    """
    if not run_resume:
        _interrupt_tree(engine, claim)
        return

    def requeue(conn: Connection) -> None:
        task_lock(conn, claim.task_id)
        events.append(
            conn,
            task_id=claim.task_id,
            run_id=None,
            event_type="run.queued",
            payload={"capability_run_id": str(claim.capability_run_id), "status": "queued"},
        )
        # Merged into the row's payload as it is now: a check queued behind the
        # run since its claim is kept there.
        conn.execute(
            update(capability_run)
            .where(capability_run.c.capability_run_id == claim.capability_run_id)
            .where(capability_run.c.status == "running")
            .values(
                status="queued",
                queue_payload=func.coalesce(
                    capability_run.c.queue_payload, bindparam("empty", {}, type_=JSONB)
                ).op("||")(bindparam("resume", {RESUME_KEY: True}, type_=JSONB)),
            )
        )

    fencing.fenced_write(engine, requeue, name="run.requeued")
    log.info("run.released_for_deploy", capability_run_id=str(claim.capability_run_id))


def _interrupt_tree(
    engine: Engine, claim: Claim, *, children: bool = True, reason: str | None = None
) -> None:
    """End a run and every walk under it that has not ended, ``interrupted``, in one transaction.

    With ``children`` false the run alone ends (a walk that raised: the runner
    has already stopped the children its fan-outs started). The Theory of
    change checks that waited behind it are queued in the same transaction.
    The write is fenced: a worker that no longer holds the run writes nothing.
    If the write fails, the worker gives the run back (:func:`_hand_back`) so
    that the next claim ends it or goes on with it.
    """
    from policy_atlas.api import continuation

    def end(conn: Connection) -> None:
        task_lock(conn, claim.task_id)
        continuation.end_walk_tree(
            conn,
            task_id=claim.task_id,
            root_id=claim.capability_run_id,
            status="interrupted",
            children=children,
            reason=reason,
        )

    try:
        fencing.fenced_write(engine, end, name="run.interrupted")
    except Exception:
        log.exception(
            "run.interrupt_failed",
            task_id=str(claim.task_id),
            capability_run_id=str(claim.capability_run_id),
        )
        _hand_back(engine, claim)


def _hand_back(engine: Engine, claim: Claim) -> None:
    """Give up a run whose end could not be written, so that another claim takes it.

    This worker stays alive, so its lease would never run out and the run
    would stay ``running`` under it for ever. Clearing ``claimed_by`` (only
    while this claim still holds the run) makes the run one with no live
    worker: the next claim takes it as a lost run, and ends or resumes it by
    the usual rules (a cancelled run ends ``aborted``). Each such claim counts
    one crash resume, and a run past :data:`CRASH_RESUME_LIMIT` is not given
    back again: an end write that fails every time would otherwise be tried in
    a loop with no pause. That run, like one whose hand-back fails (logged),
    is taken over when this process stops.
    """
    held = claim.held

    given: list[int] = []

    def give_up() -> None:
        with engine.begin() as conn:
            result = conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == held.root_id)
                .where(capability_run.c.claimed_by == held.worker_id)
                .where(capability_run.c.fence == held.number)
                .where(capability_run.c.status == "running")
                .where(capability_run.c.crash_resumes <= CRASH_RESUME_LIMIT)
                .values(claimed_by=None)
            )
            given[:] = [result.rowcount]

    try:
        fencing.retry_write(give_up, name="run.handed_back")
    except Exception:
        log.exception("run.hand_back_failed", capability_run_id=str(held.root_id))
    else:
        # Refused: past the resume limit, or this claim no longer holds the run.
        event = "run.handed_back" if given == [1] else "run.hand_back_refused"
        log.warning(event, capability_run_id=str(held.root_id))


#: How many times a run is taken again after a lost worker before it ends
#: ``interrupted`` (the crash-resume count; a pause or a deploy stop does not count).
CRASH_RESUME_LIMIT = 3

#: The ``run.interrupted`` reason of a run that lost its worker too often.
RESUME_LIMIT_REASON = "resume_limit"

#: Each fan-out stage and the join (in ``run_state``) that ends it.
_FAN_OUTS = (
    (option_search.OPTION_SEARCHES_STAGE, "option_searches"),
    (option_search.TOC_ITEM_SEARCHES_STAGE, "toc"),
    (option_search.TOC_NEW_LINK_SEARCHES_STAGE, "toc_new"),
    (option_search.TOC_RETRY_SEARCHES_STAGE, "toc_retry"),
    (option_search.OPTION_ASSESSMENTS_STAGE, "options_assessed"),
)


def resume_lost_run(engine: Engine, claim: Claim, *, backends: Any) -> None:
    """Go on with a run whose worker died, from its last finished step; the one resume path.

    In order: a run taken again more than :data:`CRASH_RESUME_LIMIT` times
    ends ``interrupted`` and the person is told (the event carries the
    reason). A run that was paused and continued, and lost before it stored a
    step, is continued from that pause with its decision, as a check-in
    answer continues it. Any other run: the attempts the dead worker left
    open are closed as ``cut``, ``run.resumed`` names the step that runs
    again, each fan-out whose join had not ended takes its children as it
    finds them, and the walk goes on from its stored state (from its start
    when no step had ended yet).

    Args:
        engine: Database engine.
        claim: The claim of the run whose worker was lost.
        backends: The process's runner backends.
    """
    from policy_atlas.api import continuation

    with engine.connect() as conn:
        row = conn.execute(
            select(capability_run.c.crash_resumes, capability_run.c.run_state).where(
                capability_run.c.capability_run_id == claim.capability_run_id
            )
        ).one()
        stored = dict(row.run_state or {})
        parked = continuation.has_pause_snapshot(
            conn, task_id=claim.task_id, capability_run_id=claim.capability_run_id
        )
    if row.crash_resumes > CRASH_RESUME_LIMIT:
        log.warning(
            "run.resume_limit",
            task_id=str(claim.task_id),
            capability_run_id=str(claim.capability_run_id),
            crash_resumes=row.crash_resumes,
        )
        _interrupt_tree(engine, claim, reason=RESUME_LIMIT_REASON)
        return
    has_state = isinstance(stored.get("outcomes"), list)
    if parked and (not has_state or stored.get("parked")):
        _record_resumed(engine, claim, None)
        try:
            _execute_continuation(engine, claim, backends=backends)
        except stops.WalkStopped:
            raise
        except Exception:
            log.exception("run.resume_failed", capability_run_id=str(claim.capability_run_id))
            _interrupt_tree(engine, claim)
        return
    _resume_from_state(engine, claim, backends=backends, has_state=has_state)


def _record_resumed(engine: Engine, claim: Claim, stage: str | None) -> None:
    """Write ``run.resumed``: the run runs again, from ``stage`` (``None``: from its pause).

    It is also the status event that tells the person's stream of runs the
    run is ``running`` again after it waited in the queue.
    """
    fencing.fenced_write(
        engine,
        lambda conn: events.append(
            conn,
            task_id=claim.task_id,
            run_id=None,
            event_type="run.resumed",
            payload={"capability_run_id": str(claim.capability_run_id), "stage": stage},
        ),
        name="run.resumed",
    )


def _resume_from_state(engine: Engine, claim: Claim, *, backends: Any, has_state: bool) -> None:
    """Close what the dead worker left open, say so, take the children, go on with the walk."""
    from policy_atlas.api.stage_vocabulary import STAGE_BY_REGISTRY
    from policy_atlas.runtime import continuation_state, step_io
    from policy_atlas.runtime.task_plan import registry_component_for

    root = claim.capability_run_id

    cut_stages = fencing.fenced_write(
        engine,
        lambda conn: step_io.cut_open_attempts(conn, capability_run_id=root),
        name="run.cut",
    )
    state = (
        continuation_state.build(engine, task_id=claim.task_id, capability_run_id=root)
        if has_state
        else None
    )
    # The step that runs again: the one the dead worker was in, else the next
    # (a finished last step whose boundary is still to run, or the first).
    if state is None:
        first: str | None = _first_step(engine, claim)
    elif state.remaining_steps:
        first = state.remaining_steps[0].component
    else:
        first = (state.boundary or {}).get("component")
    stage = next(
        (each for each in cut_stages if each),
        STAGE_BY_REGISTRY.get(registry_component_for(first)) if first else None,
    )
    _record_resumed(engine, claim, stage)
    metrics.count("RunsResumed", capability=claim.capability)
    log.info(
        "run.resumed",
        task_id=str(claim.task_id),
        capability_run_id=str(root),
        stage=stage,
        cut=len(cut_stages),
        from_start=state is None,
    )
    joins = state.joins if state is not None else {}
    for fan_out, join in _FAN_OUTS:
        if not joins.get(join):
            option_search.take_children_as_found(
                engine, task_id=claim.task_id, parent_id=root, stage=fan_out, backends=backends
            )
    _walk(engine, claim, backends=backends, resume_from=state)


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


def _stored_plan(conn: Connection, claim: Claim) -> RowMapping:
    """The run's intent record id and its plan version row, as it was queued."""
    return (
        conn.execute(
            select(capability_run.c.evidence_scope_id, task_plan)
            .select_from(
                capability_run.join(task_plan, task_plan.c.plan_id == capability_run.c.plan_id)
            )
            .where(capability_run.c.capability_run_id == claim.capability_run_id)
        )
        .mappings()
        .one()
    )


def _first_step(engine: Engine, claim: Claim) -> str:
    """The first step of a run's chain, as its walk composes it from its stored plan."""
    from policy_atlas.runtime.capability_registry import (
        compose_plan,
        context_of_scope,
        purpose_of_scope,
    )
    from policy_atlas.runtime.option_search import walk_plan

    with engine.connect() as conn:
        row = _stored_plan(conn, claim)
        scope = {"task_id": claim.task_id, "evidence_scope_id": row["evidence_scope_id"]}
        purpose = purpose_of_scope(conn, **scope)
        context = context_of_scope(conn, **scope)
    plan = walk_plan(
        claim.capability, row["payload"], unattended=bool(claim.queue_payload.get("unattended"))
    )
    return compose_plan(claim.capability, plan, purpose=purpose, context=context).steps[0].component


def _walk(
    engine: Engine,
    claim: Claim,
    *,
    backends: Any,
    resume_from: ContinuationState | None = None,
) -> None:
    """Walk a run from its own plan version, then post a Theory of change walk's chat line.

    With ``resume_from``, the walk goes on from that stored state instead
    (its worker was lost), with the watch agent as the walk stored it.
    """
    from policy_atlas.api.deps import get_agent_backend
    from policy_atlas.api.run_io import ParkIO
    from policy_atlas.runtime.capability_registry import THEORY_OF_CHANGE
    from policy_atlas.runtime.option_search import walk_plan
    from policy_atlas.runtime.runner import run_plan

    unattended = bool(claim.queue_payload.get("unattended"))
    with engine.connect() as conn:
        row = _stored_plan(conn, claim)
    with tracing.trace_scope(session_id=claim.task_id, user_id=claim.started_by):
        if resume_from is not None:
            outcome = run_plan(
                engine,
                task_id=claim.task_id,
                evidence_scope_id=row["evidence_scope_id"],
                plan=resume_from.plan,
                plan_id=resume_from.plan_id,
                plan_version=resume_from.plan_version,
                plan_row_id=resume_from.plan_row_id,
                backends=backends,
                io=ParkIO(),
                agent=get_agent_backend() if resume_from.agent_on else None,
                resume_from=resume_from,
            )
        else:
            outcome = run_plan(
                engine,
                task_id=claim.task_id,
                evidence_scope_id=row["evidence_scope_id"],
                plan=walk_plan(claim.capability, row["payload"], unattended=unattended),
                plan_id=row["plan_id"],
                plan_version=row["version"],
                plan_row_id=row["plan_id"],
                backends=backends,
                io=ParkIO(),
                session_id=claim.task_id,
                capability_run_id=claim.capability_run_id,
                unattended=unattended,
            )
    if claim.capability == THEORY_OF_CHANGE:
        from policy_atlas.api.toc_start import post_walk_message

        try:
            post_walk_message(engine, task_id=claim.task_id, ended=outcome)
        except Exception:
            log.exception("toc.walk_message_failed", task_id=str(claim.task_id))


def _after_walk(conn: Connection, end: WalkEnd, *, claim: Claim) -> None:
    """Store what follows a walk, inside the transaction that ends it.

    Each a ``queued`` row: the unattended longlist after a baseline, the
    Theory of change check after its draft, the unattended assessment after a
    longlist or shortlist (the walk's end then queues the Theory of change
    checks that waited behind it). A refusal of one follow-on (a rule of its start) is logged and
    stores nothing; any other error rolls back the walk's end with it. A
    cancelled run starts no follow-on (the checks that waited behind it are
    still queued) and its plan goes to the state a check-in's abort gives it.
    """
    from policy_atlas.api.assessment_start import queue_follow_on_assessment
    from policy_atlas.api.longlist_start import LonglistRefused, admit_and_mint_in
    from policy_atlas.api.toc_start import follow_draft
    from policy_atlas.runtime.capability_registry import OPTIONS_SCOPING, THEORY_OF_CHANGE
    from policy_atlas.runtime.scoping_plan import LONGLIST_PURPOSE

    stop = conn.execute(
        select(capability_run.c.stop_reason).where(
            capability_run.c.capability_run_id == end.capability_run_id
        )
    ).scalar_one()
    if stop == stops.CANCEL:
        if end.status == "aborted":
            _abandon_plan_of_cancelled(conn, task_id=end.task_id, run_id=end.capability_run_id)
    else:
        if end.follow_on == LONGLIST_PURPOSE:
            savepoint = conn.begin_nested()
            try:
                admit_and_mint_in(
                    conn, task_id=end.task_id, follow_on=True, started_by=claim.started_by
                )
            except LonglistRefused as exc:
                savepoint.rollback()
                log.warning(
                    "api.follow_on_longlist_refused", task_id=str(end.task_id), reason=exc.reason
                )
            else:
                savepoint.commit()
        if claim.capability == THEORY_OF_CHANGE:
            follow_draft(
                conn, task_id=end.task_id, walk_id=end.capability_run_id, status=end.status
            )
        if claim.capability == OPTIONS_SCOPING:
            queue_follow_on_assessment(
                conn, task_id=end.task_id, walk_id=end.capability_run_id, status=end.status
            )
