"""Opening the longlist walk (S3; ADR 0039 decision 1).

"Confirm plan and build longlist" opens a **second walk** on the confirmed
plan version: a new ``capability_run`` under its own intent record
(``purpose = 'longlist'``, ``plan_id`` = the confirmed version, the intent
compiled from the plan by :func:`compile_longlist_intent`). Three surfaces
open it:

- the chat gate (``_dispatch_gate_turn``, after the decision's commit; the
  opened walk rides the decision) and the check-in card (``204``);
- ``POST /plan/confirm-baseline`` (after its own transaction has committed);
- the unattended follow-on, queued by the worker that ran the baseline.

Every surface stores the walk as a ``queued`` run under the task row's lock,
and the database allows one active parentless walk for each task, so two
walks can never race into existence.

The shortlist walk takes the same admission through
:func:`open_shortlist_walk`: its intent record has ``purpose = 'shortlist'``
and composes the one ``shortlist`` step.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.app import ApiConflict
from policy_atlas.api.contract import LatestRun
from policy_atlas.api.locks import task_lock
from policy_atlas.api.routers.common import active_parentless_walk
from policy_atlas.api.run_queue import (
    RunRefused,
    check_user_capacity,
    queue_run,
    run_end_facts,
    token_guard_holds,
    waiting_reason,
)
from policy_atlas.core import run_status
from policy_atlas.core.schema import (
    capability_run,
    evidence_scope,
    longlist_result,
    option,
    task_plan,
)
from policy_atlas.options_scoping.longlist_intent import compile_longlist_intent
from policy_atlas.runtime.capability_registry import (
    OPTIONS_SCOPING,
    expect_scoping_plan,
    latest_approved_plan_row,
    validate_plan,
)
from policy_atlas.runtime.scoping_plan import (
    LONGLIST_PURPOSE,
    SHORTLIST_PURPOSE,
    ScopingPlan,
    compose_longlist_screen_intent,
    longlist_inputs,
    scoping_scope_context,
    shortlist_proposal_stale,
)
from policy_atlas.runtime.worker import wake_local_workers

log = structlog.get_logger()

class LonglistRefused(Exception):
    """The longlist walk could not be opened, or a longlist action is not allowed.

    Args:
        reason: ``not_scoping`` · ``run_active`` ·
            ``user_capacity`` · ``plan_stale`` · ``plan_too_long`` · ``no_plan``; for a shortlist
            walk also ``no_longlist`` and ``nothing_to_propose``, and for the
            shortlist button ``not_included``.
        message: A sentence for the error body.
    """

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


def http_error(refusal: LonglistRefused) -> Exception:
    """Map a refusal onto the error a route raises.

    Args:
        refusal: The opener's refusal.

    Returns:
        ``ApiConflict`` for a state the user can wait out or refresh past
        (``run_active``, ``user_capacity``, ``plan_stale``, and for the shortlist
        ``nothing_to_propose`` and ``not_included``); a ``404`` for
        ``no_longlist``; a ``422`` for a plan the longlist cannot be built from
        (``plan_too_long``, ``not_scoping``, ``no_plan``).
    """
    if refusal.reason in {
        "run_active",
        "user_capacity",
        "plan_stale",
        "nothing_to_propose",
        "not_included",
    }:
        return ApiConflict(refusal.reason, refusal.message)
    if refusal.reason == "no_longlist":
        return HTTPException(status_code=404, detail=refusal.message)
    return HTTPException(status_code=422, detail=refusal.message)


@dataclass(frozen=True)
class AdmittedLonglist:
    """A longlist walk admitted and stored ``queued``.

    Args:
        capability_run_id: The walk's id.
        evidence_scope_id: Its longlist intent record.
        plan_row: The confirmed plan version it runs.
    """

    capability_run_id: uuid.UUID
    evidence_scope_id: uuid.UUID
    plan_row: dict[str, Any]


def admit_and_mint(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    plan_row: dict[str, Any] | None = None,
    follow_on: bool = False,
    user_cap: int | None = None,
    started_by: str | None = None,
    start_surface: str = "confirm_baseline",
    shortlist_suggest: bool | None = None,
) -> AdmittedLonglist:
    """Admit a longlist (or shortlist) walk, mint its intent record and store it ``queued``.

    One transaction under the task row's lock: no active parentless walk,
    the limit for each person (unless the walk follows another), the plan
    checks, the intent record and the ``queued`` row. Wakes this process's
    workers after the commit.

    Args:
        engine: Database engine.
        task_id: The options-scoping task.
        plan_row: The confirmed plan version, re-read by the caller after its
            own commit; ``None`` takes the current approved version. It must
            still be the current approved version.
        follow_on: ``True`` for the unattended follow-on of a baseline,
            which the limit for each person never refuses.
        user_cap: The task owner's resolved limit; ``None`` is no limit.
        started_by: Who started it.
        start_surface: Where it was started (``run_queue.START_SURFACES``).
        shortlist_suggest: ``None`` for a longlist walk. ``True`` or
            ``False`` mints a shortlist walk's intent record instead:
            Suggest more, or a re-proposal after an appetite change.

    Returns:
        The admitted walk.

    Raises:
        LonglistRefused: If the admission or the plan refuses.
    """
    with engine.begin() as conn:
        admitted = admit_and_mint_in(
            conn,
            task_id=task_id,
            plan_row=plan_row,
            follow_on=follow_on,
            user_cap=user_cap,
            started_by=started_by,
            start_surface=start_surface,
            shortlist_suggest=shortlist_suggest,
        )
    wake_local_workers()
    return admitted


def admit_and_mint_in(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    plan_row: dict[str, Any] | None = None,
    follow_on: bool = False,
    user_cap: int | None = None,
    started_by: str | None = None,
    start_surface: str = "confirm_baseline",
    shortlist_suggest: bool | None = None,
) -> AdmittedLonglist:
    """:func:`admit_and_mint` inside the caller's transaction.

    Call :func:`wake_local_workers` after it commits.

    A worker opens the unattended longlist that follows a baseline this way,
    inside the transaction that ends the baseline.

    Args:
        conn: A connection inside the caller's transaction.
        task_id: The options-scoping task.
        plan_row: As for :func:`admit_and_mint`.
        follow_on: As for :func:`admit_and_mint`.
        user_cap: As for :func:`admit_and_mint`.
        started_by: As for :func:`admit_and_mint`.
        start_surface: As for :func:`admit_and_mint`.
        shortlist_suggest: As for :func:`admit_and_mint`.

    Returns:
        The admitted walk.

    Raises:
        LonglistRefused: If the admission or the plan refuses.
    """
    task_row = task_lock(conn, task_id)
    if task_row["capability"] != OPTIONS_SCOPING:
        raise LonglistRefused(
            "not_scoping", "a longlist is built for options-scoping tasks only"
        )
    if active_parentless_walk(conn, task_id) is not None:
        raise LonglistRefused("run_active", "the task already has an active run")
    if not follow_on:
        try:
            check_user_capacity(conn, owner_user_id=task_row["owner_user_id"], cap=user_cap)
        except RunRefused as exc:
            raise LonglistRefused(exc.reason, exc.message) from None
    current = latest_approved_plan_row(conn, task_id)
    if current is None:
        raise LonglistRefused("no_plan", "the task has no approved plan")
    if plan_row is not None and current["plan_id"] != plan_row["plan_id"]:
        raise LonglistRefused(
            "plan_stale",
            "the plan moved on since it was confirmed — review it, then confirm",
        )
    plan = expect_scoping_plan(validate_plan(OPTIONS_SCOPING, current["payload"]))
    if shortlist_suggest is None:
        try:
            compose_longlist_screen_intent(plan)
        except ValueError as exc:
            raise LonglistRefused(
                "plan_too_long",
                "the plan's outcomes and requirements are too long to screen a "
                f"longlist against — shorten them, then confirm ({exc})",
            ) from exc
        purpose, intent = LONGLIST_PURPOSE, compile_longlist_intent(plan)
        context: dict[str, Any] = {"capability": OPTIONS_SCOPING}
    else:
        keep_places = _refuse_shortlist(
            conn, task_id=task_id, plan=plan, suggest=shortlist_suggest
        )
        purpose, intent = SHORTLIST_PURPOSE, "shortlist"
        context = {"capability": OPTIONS_SCOPING}
        if keep_places:
            context["suggest"] = True
    scope_id = uuid.uuid4()
    conn.execute(
        evidence_scope.insert().values(
            evidence_scope_id=scope_id,
            task_id=task_id,
            intent=intent,
            context=scoping_scope_context(context),
            created_at=datetime.now(UTC),
            purpose=purpose,
            plan_id=current["plan_id"],
        )
    )
    try:
        walk_id = queue_run(
            conn,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan_row=current,
            started_by=started_by,
            start_surface="follow_on" if follow_on else start_surface,
            # The longlist and shortlist walks do not pause.
            unattended=True,
        )
    except RunRefused as exc:
        raise LonglistRefused(exc.reason, exc.message) from None
    admitted = AdmittedLonglist(
        capability_run_id=walk_id, evidence_scope_id=scope_id, plan_row=dict(current)
    )
    log.info(
        "longlist.opened" if shortlist_suggest is None else "shortlist.opened",
        task_id=str(task_id),
        capability_run_id=str(admitted.capability_run_id),
        plan_version=admitted.plan_row["version"],
    )
    return admitted


def open_longlist_walk(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    plan_row: dict[str, Any] | None,
    user_id: str,
    user_cap: int | None,
    start_surface: str = "confirm_baseline",
) -> uuid.UUID:
    """Store the longlist walk on the confirmed plan version as a ``queued`` run.

    Called outside any transaction (:func:`admit_and_mint`).

    Args:
        engine: Database engine.
        task_id: The options-scoping task.
        plan_row: The confirmed version as the caller re-read it, or ``None``
            for the current approved version.
        user_id: Who started it.
        user_cap: The resolved per-person limit for the task's owner.
        start_surface: Where it was started.

    Returns:
        The walk's ``capability_run_id``.

    Raises:
        LonglistRefused: If the admission or the plan refuses.
    """
    return admit_and_mint(
        engine,
        task_id=task_id,
        plan_row=plan_row,
        user_cap=user_cap,
        started_by=user_id,
        start_surface=start_surface,
    ).capability_run_id


def longlist_pinned_plan(
    conn: Connection, *, task_id: uuid.UUID
) -> tuple[int, ScopingPlan | None] | None:
    """The plan version the task's newest longlist was built from.

    Args:
        conn: Open database connection.
        task_id: The task.

    Returns:
        ``None`` when the task has no longlist; otherwise the newest
        longlist's ``plan_version`` and that version's plan, or ``None`` for
        the plan when the version's row cannot be read.
    """
    built = conn.execute(
        select(longlist_result.c.plan_version)
        .where(longlist_result.c.task_id == task_id)
        .order_by(
            longlist_result.c.created_at.desc(), longlist_result.c.longlist_result_id.desc()
        )
        .limit(1)
    ).scalar_one_or_none()
    if built is None:
        return None
    pinned = conn.execute(
        select(task_plan.c.payload)
        .where(task_plan.c.task_id == task_id)
        .where(task_plan.c.version == built)
    ).scalar_one_or_none()
    if pinned is None:
        return int(built), None
    return int(built), expect_scoping_plan(validate_plan(OPTIONS_SCOPING, pinned))


def _refuse_shortlist(
    conn: Connection, *, task_id: uuid.UUID, plan: ScopingPlan, suggest: bool
) -> bool:
    """Refuse a shortlist walk that has nothing to work on.

    Suggest more on a stale proposal (none yet, or made under another risk
    appetite: :func:`shortlist_proposal_stale`, the rule the longlist view
    serves as ``shortlist.stale``) opens a re-proposal instead: the screen
    asks for Suggest more after an appetite change, and keeping the old picks
    would only fill the gaps.

    Args:
        conn: The admission's connection, inside its transaction.
        task_id: The task.
        plan: The current approved plan.
        suggest: Whether the walk is Suggest more.

    Returns:
        Whether the walk keeps Policy Atlas's picks (Suggest more on a
        current proposal); ``False`` re-proposes.

    Raises:
        LonglistRefused: ``no_longlist`` when the task has no longlist;
            ``plan_stale`` when the plan changed in a field the longlist
            reads since it was built (a Rebuild is due, not a proposal);
            ``nothing_to_propose`` (Suggest more on a current proposal only)
            when every included option already holds a place or was set
            aside.
    """
    built = longlist_pinned_plan(conn, task_id=task_id)
    if built is None:
        raise LonglistRefused("no_longlist", "the task has no longlist to shortlist from")
    pinned_plan = built[1]
    if pinned_plan is None or longlist_inputs(plan) != longlist_inputs(pinned_plan):
        raise LonglistRefused(
            "plan_stale",
            "the plan changed since the longlist was built — rebuild the longlist first",
        )
    if not suggest:
        return False
    stored = conn.execute(
        select(longlist_result.c.shortlist)
        .where(longlist_result.c.task_id == task_id)
        .order_by(
            longlist_result.c.created_at.desc(), longlist_result.c.longlist_result_id.desc()
        )
        .limit(1)
    ).scalar_one_or_none()
    provenance = stored.get("provenance") if isinstance(stored, dict) else None
    if shortlist_proposal_stale(provenance if isinstance(provenance, dict) else {}, plan):
        return False
    open_option = conn.execute(
        select(option.c.option_id)
        .where(option.c.task_id == task_id)
        .where(option.c.state == "included")
        .where(option.c.merged_into_option_id.is_(None))
        .where(option.c.shortlist_state.is_(None))
        .limit(1)
    ).scalar_one_or_none()
    if open_option is None:
        raise LonglistRefused(
            "nothing_to_propose",
            "every included option already holds a place or was set aside",
        )
    return True


def open_shortlist_walk(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    user_id: str,
    user_cap: int | None,
    suggest: bool,
    start_surface: str = "shortlist",
) -> uuid.UUID:
    """Store a shortlist walk on the current approved plan as a ``queued`` run.

    The longlist walk's admission (:func:`admit_and_mint`). The intent record
    has ``purpose = 'shortlist'`` and, for Suggest more, the context
    ``{"suggest": true}``.

    Args:
        engine: Database engine.
        task_id: The options-scoping task.
        user_id: Who started it.
        user_cap: The resolved per-person limit for the task's owner.
        suggest: ``True`` for Suggest more (keep the places, fill up to five
            or one more), which re-proposes instead when the stored
            proposal is stale; ``False`` to release Policy Atlas's picks and
            propose again (an appetite change).
        start_surface: Where it was started.

    Returns:
        The walk's ``capability_run_id``.

    Raises:
        LonglistRefused: ``run_active``, ``user_capacity``, ``no_plan``,
            ``no_longlist``, ``plan_stale`` or ``nothing_to_propose``.
    """
    return admit_and_mint(
        engine,
        task_id=task_id,
        user_cap=user_cap,
        started_by=user_id,
        start_surface=start_surface,
        shortlist_suggest=suggest,
    ).capability_run_id


def opened_run(engine: Engine, *, task_id: uuid.UUID, capability_run_id: uuid.UUID) -> LatestRun:
    """Read an opened walk as the optional ``opened_run`` field carries it.

    Args:
        engine: Database engine.
        task_id: The task.
        capability_run_id: The walk the opener returned.

    Returns:
        The walk's identity, status and times.
    """
    with engine.connect() as conn:
        row = conn.execute(
            select(capability_run)
            .where(capability_run.c.task_id == task_id)
            .where(capability_run.c.capability_run_id == capability_run_id)
        ).mappings().one()
        waiting = waiting_reason(
            conn,
            status=row["status"],
            stop_reason=row["stop_reason"],
            token_held=token_guard_holds(row),
        )
    return LatestRun(
        capability_run_id=row["capability_run_id"],
        status=row["status"],
        started_at=row["started_at"],
        first_claimed_at=row["first_claimed_at"],
        ended_at=row["ended_at"],
        waiting_reason=waiting,
        **run_end_facts(row),
    )


def longlist_walk_exists(engine: Engine, *, task_id: uuid.UUID, plan_id: uuid.UUID) -> bool:
    """Whether a longlist exists, or is on its way, for one plan version.

    Read from the longlist intent records of that version. A record counts
    when its walk is queued, running or paused, or when a longlist result was
    written under it. A walk that failed or was interrupted without a result
    does not count, so *Build longlist* opens a fresh one.

    Args:
        engine: Database engine.
        task_id: The task.
        plan_id: The plan version.

    Returns:
        ``True`` when that version's longlist is built, building or queued.
    """
    walk_row = (
        select(capability_run.c.capability_run_id)
        .where(capability_run.c.task_id == evidence_scope.c.task_id)
        .where(capability_run.c.evidence_scope_id == evidence_scope.c.evidence_scope_id)
    )
    with engine.connect() as conn:
        found = conn.execute(
            select(evidence_scope.c.evidence_scope_id)
            .where(evidence_scope.c.task_id == task_id)
            .where(evidence_scope.c.purpose == LONGLIST_PURPOSE)
            .where(evidence_scope.c.plan_id == plan_id)
            .where(
                walk_row.where(capability_run.c.status.in_(run_status.ACTIVE)).exists()
                | select(longlist_result.c.longlist_result_id)
                .where(longlist_result.c.task_id == evidence_scope.c.task_id)
                .where(longlist_result.c.evidence_scope_id == evidence_scope.c.evidence_scope_id)
                .exists()
            )
            .limit(1)
        ).scalar_one_or_none()
    return found is not None


def plan_row_of_walk(
    engine: Engine, *, task_id: uuid.UUID, capability_run_id: uuid.UUID
) -> dict[str, Any] | None:
    """The plan version a walk ran, as the opener takes a confirmed version.

    A gate's "Confirm plan and build longlist" confirms the version the
    baseline walk ran; the opener refuses (``plan_stale``) if a newer version
    has been minted since.

    Args:
        engine: Database engine.
        task_id: The task.
        capability_run_id: The walk (the baseline paused at the gate).

    Returns:
        The ``task_plan`` row, or ``None`` when the walk names no plan row.
    """
    with engine.connect() as conn:
        row = conn.execute(
            select(task_plan)
            .select_from(
                task_plan.join(capability_run, capability_run.c.plan_id == task_plan.c.plan_id)
            )
            .where(capability_run.c.task_id == task_id)
            .where(capability_run.c.capability_run_id == capability_run_id)
            .where(task_plan.c.task_id == task_id)
        ).mappings().one_or_none()
    return dict(row) if row is not None else None
