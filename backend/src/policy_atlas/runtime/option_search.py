"""The option search: a tool whose implementation is a child walk.

ADR 0039 decision 3. :func:`run_option_search` takes one entrant's specified
design — **its only input**: the queries are generated inside the walk by
the acquire component from the intent, as the Evidence search generates them —
inserts a ``targeted`` intent record whose intent is ``design.as_intent()``,
mints the child walk's ``capability_run_id`` and submits ``run_plan`` for it to
the option-search pool (:mod:`policy_atlas.runtime.walk_pool`). It returns the
id at once; nothing polls for the row (P2).

Two callers: the longlist walk's runner-level fan-out after ``suggest``
(:func:`dispatch_option_searches`, with the walk as parent) and the chat verb
*add* (``parent_capability_run_id=None``).

The runner's two barriers live here beside the tool, because the runner holds
the engine, the backend bundle and the walk's identity and a harness component
holds none of them (P1):

- :func:`dispatch_option_searches` — after ``suggest``: read the entrants,
  apply the cap (the user's own and the report-derived first, never dropped;
  the model's suggestions fill the rest), skip on a rebuild every entrant that
  already has a finished option search (P12), dispatch one child walk each,
  and emit the ``option_searches`` stage's start; then publish the stage's
  count at once and keep it current while the walk's own search runs (a
  daemon poll the join stops).
- :func:`join_option_searches` — before ``screen_abstract`` (the
  children only acquire): wait, outside any
  transaction, for every child to reach a terminal status, bounded by
  the ``option_search_join_timeout_s`` limit; stragglers are marked ``interrupted``
  and counted failed; emit the stage's completion with
  ``{total, finished, failed}``.
- :func:`abandon_children` — on every end of the longlist walk: a child the
  join never waited for (the walk failed, aborted or raised after the
  fan-out) is cancelled and ended ``interrupted``, never left running.

**Finding a walk's children** (for any reader):
``capability_run.parent_capability_run_id = <the longlist walk>``; each
child's intent record is ``evidence_scope`` with ``purpose = 'targeted'`` and
``context->>'option_id'`` naming the option (:func:`child_walks`).
"""

from __future__ import annotations

import math
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import structlog
from psycopg.errors import LockNotAvailable
from pydantic import ValidationError
from sqlalchemy import Integer, cast, func, select, update
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import OperationalError

from policy_atlas.api import run_end
from policy_atlas.api.stage_vocabulary import activity
from policy_atlas.core import events, limits, run_status, tracing
from policy_atlas.core.liveness import tick_hub
from policy_atlas.core.schema import (
    capability_run,
    event_log,
    evidence_scope,
    option,
    option_assessment,
    runs,
    task,
    task_plan,
)
from policy_atlas.options_scoping.design import OptionDesign
from policy_atlas.runtime import fencing, stops
from policy_atlas.runtime.capability_registry import (
    OPTIONS_SCOPING,
    THEORY_OF_CHANGE,
    AnyPlan,
    validate_plan,
)
from policy_atlas.runtime.scoping_plan import (
    ACQUIRE_ONLY_KEY,
    ASSESSMENT_PURPOSE,
    BASELINE_CONFIRM,
    OPTION_SEARCH_CAP,
    TARGETED_PURPOSE,
    ScopingPlan,
    scoping_scope_context,
)
from policy_atlas.runtime.toc_plan import TOC_LINK_SCALE_KEY, TOC_REFORMULATE_KEY
from policy_atlas.runtime.walk_pool import assess_pool, option_search_pool, toc_item_pool

if TYPE_CHECKING:
    from policy_atlas.runtime.runner import RunnerBackends

log = structlog.get_logger()

#: The stage key both barriers emit under (``api.stage_vocabulary`` maps it to a frame).
OPTION_SEARCHES_STAGE = "option_searches"

#: The stage a theory-of-change check walk's item searches run under (S3).
TOC_ITEM_SEARCHES_STAGE = "toc_item_searches"

#: The stage of the second fan-out: item searches for the kept links discovery
#: added, which had no search of their own.
TOC_NEW_LINK_SEARCHES_STAGE = "toc_new_link_searches"

#: The stage of the third fan-out: one reformulated search per link the judge
#: left with too little evidence.
TOC_RETRY_SEARCHES_STAGE = "toc_retry_searches"

#: The stage an assessment run's option walks run under.
OPTION_ASSESSMENTS_STAGE = "option_assessments"

#: How often the join re-reads the children's statuses.
OPTION_SEARCH_JOIN_POLL = 0.5

#: The entrant origins in the cap's keep order: these two are never dropped.
_KEPT_ORIGINS = ("added_by_you", "from_evidence_search")
_SUGGESTED_ORIGIN = "suggested"
_ENTRANT_ORIGINS = (*_KEPT_ORIGINS, _SUGGESTED_ORIGIN)

#: Child statuses that end a child walk, and which of them count as finished.

# The fan-out's progress polls, one per longlist walk:
# the thread and the event that stops it.
_progress_polls: dict[uuid.UUID, tuple[threading.Thread, threading.Event]] = {}
_handles_lock = threading.Lock()


@dataclass(frozen=True)
class JoinOutcome:
    """What the join found.

    Args:
        total: Children the fan-out dispatched.
        finished: Children that ended ``succeeded`` or ``degraded``.
        failed: Children that ended any other way, stragglers included.
        interrupted: The stragglers the timeout marked ``interrupted``.
    """

    total: int
    finished: int
    failed: int
    interrupted: tuple[uuid.UUID, ...] = ()


def run_option_search(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    plan_row: Mapping[str, Any],
    design: OptionDesign,
    option_id: uuid.UUID,
    parent_capability_run_id: uuid.UUID | None,
    backends: RunnerBackends,
    user_id: str | None,
) -> uuid.UUID:
    """Start one option search and return its child walk's id at once.

    In one transaction, inserts the targeted intent record (``purpose =
    'targeted'``, ``intent = design.as_intent()``, ``plan_id`` = the confirmed
    version, ``context.option_id`` naming the option, and
    ``context.acquire_only = true`` when the walk has a parent —
    a longlist walk's option search only acquires) and mints the child's
    ``capability_run_id``; then submits the child walk to the option-search
    pool. The walk's own row is written by the runner when the pool starts it.

    Args:
        engine: Database engine.
        task_id: The options-scoping task.
        plan_row: The confirmed plan version: ``plan_id``, ``version`` and
            ``payload`` (the scoping plan's dump).
        design: The entrant's specified design — the tool's only input.
        option_id: The option the search is for.
        parent_capability_run_id: The longlist walk that asked, or ``None``
            for the chat verb *add* (a child walk with no parent).
        backends: The runner backend bundle the child walk runs with.
        user_id: The user to attribute traces to, or ``None`` to inherit the
            caller's trace context (the runner's fan-out).

    Returns:
        The child walk's ``capability_run_id``.
    """
    child_id = run_child_search(
        engine,
        task_id=task_id,
        request=_option_search_request(
            design,
            option_id=option_id,
            plan_row=plan_row,
            has_parent=parent_capability_run_id is not None,
        ),
        plan_row=plan_row,
        parent_capability_run_id=parent_capability_run_id,
        backends=backends,
        user_id=user_id,
    )
    log.info(
        "option_search.dispatched",
        task_id=str(task_id),
        option_id=str(option_id),
        capability_run_id=str(child_id),
        parent_capability_run_id=(
            str(parent_capability_run_id) if parent_capability_run_id is not None else None
        ),
    )
    return child_id


@dataclass(frozen=True)
class ChildSearchRequest:
    """What one child search runs under: its intent record and where it runs.

    Args:
        intent: The intent record's intent text.
        context: The intent record's context (``acquire_only``, the option or
            link it is for).
        plan: The plan the child runs, parsed by its dispatcher (an
            options-scoping child runs :func:`unattended_plan`).
        plan_id: The plan version the child runs.
        pool: The pool it runs on; ``None`` is the option-search pool.
        purpose: The intent record's purpose: ``targeted`` for a search, or
            ``assessment`` for an option's assessment walk.
        unattended: Whether ``plan`` is the stored plan run unattended.
    """

    intent: str
    context: dict[str, Any]
    plan: Any
    plan_id: uuid.UUID
    pool: Callable[[], ThreadPoolExecutor] | None = None
    purpose: str = TARGETED_PURPOSE
    unattended: bool = False


def _option_search_request(
    design: OptionDesign, *, option_id: uuid.UUID, plan_row: Mapping[str, Any], has_parent: bool
) -> ChildSearchRequest:
    """The intent record and plan of one option's search."""
    scope_context = scoping_scope_context(
        {"capability": OPTIONS_SCOPING, "option_id": str(option_id)}
    )
    if has_parent:
        # A longlist walk's option search only acquires: the
        # composer reads this key; the parent's one screen judges the pool.
        scope_context[ACQUIRE_ONLY_KEY] = True
    return ChildSearchRequest(
        intent=design.as_intent(),
        context=scope_context,
        plan=unattended_plan(plan_row["payload"]),
        plan_id=uuid.UUID(str(plan_row["plan_id"])),
        unattended=True,
    )


@dataclass(frozen=True)
class _Child:
    """A child walk whose rows are written and which waits to be submitted."""

    child_id: uuid.UUID
    scope_id: uuid.UUID
    request: ChildSearchRequest


def _write_child(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    request: ChildSearchRequest,
    plan_row: Mapping[str, Any],
    parent_capability_run_id: uuid.UUID | None,
) -> _Child:
    """Write a child's intent record and, under a parent, its own row as ``queued``."""
    child = _Child(child_id=uuid.uuid4(), scope_id=uuid.uuid4(), request=request)
    conn.execute(
        evidence_scope.insert().values(
            evidence_scope_id=child.scope_id,
            task_id=task_id,
            intent=request.intent,
            context=request.context,
            created_at=datetime.now(UTC),
            purpose=request.purpose,
            plan_id=request.plan_id,
        )
    )
    if parent_capability_run_id is not None:
        conn.execute(
            capability_run.insert().values(
                capability_run_id=child.child_id,
                task_id=task_id,
                evidence_scope_id=child.scope_id,
                capability=select(task.c.capability)
                .where(task.c.task_id == task_id)
                .scalar_subquery(),
                plan_id=request.plan_id,
                plan_version=int(plan_row["version"]),
                status="queued",
                session_id=task_id,
                started_at=datetime.now(UTC),
                parent_capability_run_id=parent_capability_run_id,
            )
        )
    return child


def _submit_child(
    engine: Engine,
    child: _Child,
    *,
    task_id: uuid.UUID,
    plan_version: int,
    parent_capability_run_id: uuid.UUID | None,
    backends: RunnerBackends,
    user_id: str | None,
) -> None:
    """Hand a written child to its pool, on the worker that holds the run."""
    pool = (child.request.pool or option_search_pool)()
    tracing.submit_with_context(
        pool,
        _run_child,
        engine,
        task_id=task_id,
        plan=child.request.plan,
        plan_id=child.request.plan_id,
        plan_version=plan_version,
        evidence_scope_id=child.scope_id,
        capability_run_id=child.child_id,
        parent_capability_run_id=parent_capability_run_id,
        backends=backends,
        user_id=user_id,
        unattended=child.request.unattended,
    )


def run_child_search(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    request: ChildSearchRequest,
    plan_row: Mapping[str, Any],
    parent_capability_run_id: uuid.UUID | None,
    backends: RunnerBackends,
    user_id: str | None,
) -> uuid.UUID:
    """Start one capability-neutral child search and return its walk id at once.

    Inserts the ``targeted`` intent record and, for a child of a walk, the
    child's own row as ``queued`` (so its parent can stop it from the start),
    in one transaction; then submits the walk to the request's pool. A
    fan-out writes all its children and its record first (:func:`_fan_out`).

    Args:
        engine: Database engine.
        task_id: The task.
        request: The child's intent record and pool.
        plan_row: The plan version: ``version`` and ``payload``.
        parent_capability_run_id: The walk that asked, or ``None``.
        backends: The runner backend bundle the child walk runs with.
        user_id: The user to attribute traces to, or ``None``.

    Returns:
        The child walk's ``capability_run_id``.
    """
    child = fencing.fenced_write(
        engine,
        lambda conn: _write_child(
            conn,
            task_id=task_id,
            request=request,
            plan_row=plan_row,
            parent_capability_run_id=parent_capability_run_id,
        ),
        name="child.written",
    )
    _submit_child(
        engine,
        child,
        task_id=task_id,
        plan_version=int(plan_row["version"]),
        parent_capability_run_id=parent_capability_run_id,
        backends=backends,
        user_id=user_id,
    )
    return child.child_id


def unattended_plan(payload: Mapping[str, Any]) -> ScopingPlan:
    """Return the plan a longlist walk or an option search runs: unattended.

    Neither walk pauses (ADR 0039
    decision 5: a child never opens or locks a tab). Run under the plan's
    attended mode, a
    fired floor trigger — a classification mix collapse on a ten-document
    search is the common one — would park the walk with the check-in IO (and
    ``frequent`` would park it after every step). Unattended, the same
    boundary is recorded and flagged as a standing proceed, and the walk runs
    on. The plan row itself is not changed; the baseline gate's standing
    default is declared only because an unattended scoping plan must carry
    one (neither chain reaches the gate). The baseline walk never runs under
    this plan.

    Args:
        payload: The confirmed plan version's payload.

    Returns:
        The validated plan with ``steering_mode = 'unattended'``.
    """
    data = dict(validate_plan(OPTIONS_SCOPING, payload).model_dump(mode="json"))
    data["steering_mode"] = "unattended"
    data["steer_point_defaults"] = [
        {"steer_point": BASELINE_CONFIRM, "action": "proceed_flag"}
    ]
    plan = validate_plan(OPTIONS_SCOPING, data)
    assert isinstance(plan, ScopingPlan)
    return plan


def walk_plan(capability: str, payload: Mapping[str, Any], *, unattended: bool) -> AnyPlan:
    """The plan a walk runs from its stored plan version.

    Args:
        capability: The walk's capability.
        payload: The stored plan version's payload.
        unattended: Whether the walk runs unattended (:func:`unattended_plan`).

    Returns:
        The validated plan.
    """
    return unattended_plan(payload) if unattended else validate_plan(capability, payload)


def _run_child(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    plan: Any,
    plan_id: uuid.UUID,
    plan_version: int,
    evidence_scope_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    parent_capability_run_id: uuid.UUID | None,
    backends: RunnerBackends,
    user_id: str | None,
    unattended: bool = False,
) -> None:
    """Run one child walk on an option-search pool worker."""
    # Imported here: the runner imports this module, and ``api.run_io``
    # imports the runner.
    from policy_atlas.api.run_io import ParkIO
    from policy_atlas.runtime import continuation_state, step_io
    from policy_atlas.runtime.runner import run_plan

    try:
        with engine.connect() as conn:
            stored = step_io.stored_run_state(conn, capability_run_id)
        # A child a resumed parent takes again goes on from its own last
        # finished step; one that never finished a step starts.
        resume_from = (
            continuation_state.build(engine, task_id=task_id, capability_run_id=capability_run_id)
            if isinstance(stored.get("outcomes"), list)
            else None
        )
        with tracing.trace_scope(user_id=user_id):
            run_plan(
                engine,
                task_id=task_id,
                evidence_scope_id=evidence_scope_id,
                plan=plan,
                plan_id=plan_id,
                plan_version=plan_version,
                plan_row_id=plan_id,
                backends=backends,
                io=ParkIO(),
                session_id=task_id,
                capability_run_id=capability_run_id,
                parent_capability_run_id=parent_capability_run_id,
                unattended=unattended,
                resume_from=resume_from,
            )
    except Exception as exc:
        if isinstance(exc, stops.WalkStopped) and exc.reason == stops.DEPLOY:
            # The run is being given back: the row stays for the next worker.
            log.info(
                "option_search.child_left_for_deploy",
                task_id=str(task_id),
                capability_run_id=str(capability_run_id),
            )
            return
        # A raise outside the runner's own handling would leave the child
        # ``running`` forever and hold the join to its timeout.
        log.exception(
            "option_search.child_raised",
            task_id=str(task_id),
            capability_run_id=str(capability_run_id),
        )
        _end_child(engine, task_id=task_id, child_id=capability_run_id, status="failed")
        return
    # A join waits for a terminal status only: a walk that returned without
    # ending its row (it never opened it) must not hold the join for ever.
    _end_child(engine, task_id=task_id, child_id=capability_run_id, status="failed")


def _end_child(
    engine: Engine, *, task_id: uuid.UUID, child_id: uuid.UUID, status: str, stop: bool = False
) -> bool:
    """Mark one still-active child walk terminal, with its lifecycle event.

    Args:
        engine: Database engine.
        task_id: The task.
        child_id: The child walk.
        status: Its terminal status.
        stop: Also set its stop flag, so a child still on its way stops at its
            next check (the parent stopped it).

    Returns:
        Whether a row changed (``False`` when the child has no row yet or has
        already ended).
    """

    def end(conn: Connection) -> bool:
        # A parent that cuts a child off fails its assessment with its own reason.
        return run_end.end_run(
            conn,
            task_id=task_id,
            walk_id=child_id,
            status=status,
            stop=stop,
            assessment_reason=None,
        )

    return fencing.fenced_write(engine, end, name="child.ended")


# --- the runner's two barriers ----------------------------------------------


def entrants_for_search(
    conn: Connection, *, task_id: uuid.UUID, suggest_run_id: uuid.UUID | None
) -> list[tuple[uuid.UUID, OptionDesign]]:
    """Return the entrants the fan-out searches for, capped, in keep order.

    The entrants are the ``suggest`` step's summary ``entrants`` (the user's
    own, then the report's, then the model's). When ``suggest`` failed there
    is no summary; the plan's own options (``origin = 'added_by_you'``) still
    exist and are the entrants. **Rebuild** (P12): an entrant that already has
    a finished option search on this task — a ``succeeded`` or ``degraded``
    walk under a ``targeted`` record whose ``context.option_id`` names it — is
    not searched again; one whose search failed or was cut off is. The cap
    (:data:`OPTION_SEARCH_CAP`) keeps every ``added_by_you`` and
    ``from_evidence_search`` entrant and fills the rest with suggestions; an
    entrant whose stored design does not validate is skipped and logged.

    Args:
        conn: Open connection.
        task_id: The task.
        suggest_run_id: The walk's successful ``suggest`` run, or ``None``.

    Returns:
        ``(option_id, design)`` pairs to search for.
    """
    ordered: list[uuid.UUID] | None = None
    if suggest_run_id is not None:
        ordered = _summary_entrants(conn, task_id=task_id, suggest_run_id=suggest_run_id)
    if ordered is None:
        ordered = list(
            conn.execute(
                select(option.c.option_id)
                .where(option.c.task_id == task_id)
                .where(option.c.origin == "added_by_you")
                .order_by(option.c.created_at, option.c.option_id)
            ).scalars()
        )
    if not ordered:
        return []
    rows = {
        row.option_id: row
        for row in conn.execute(
            select(option.c.option_id, option.c.origin, option.c.design)
            .where(option.c.task_id == task_id)
            .where(option.c.option_id.in_(ordered))
            .where(option.c.origin.in_(_ENTRANT_ORIGINS))
            .where(option.c.merged_into_option_id.is_(None))  # a merged duplicate is no entrant
        )
    }
    searched = searched_option_ids(conn, task_id=task_id)
    kept: list[tuple[uuid.UUID, OptionDesign]] = []
    suggested: list[tuple[uuid.UUID, OptionDesign]] = []
    for option_id in ordered:
        row = rows.get(option_id)
        if row is None or option_id in searched:
            continue
        try:
            design = OptionDesign.model_validate(row.design)
        except ValidationError:
            log.warning(
                "option_search.entrant_design_invalid",
                task_id=str(task_id),
                option_id=str(option_id),
            )
            continue
        (kept if row.origin in _KEPT_ORIGINS else suggested).append((option_id, design))
    return kept + suggested[: max(0, OPTION_SEARCH_CAP - len(kept))]


def _summary_entrants(
    conn: Connection, *, task_id: uuid.UUID, suggest_run_id: uuid.UUID
) -> list[uuid.UUID] | None:
    """Read ``entrants`` off the suggest run's completed summary."""
    payload = next(
        (
            entry["payload"]
            for entry in reversed(events.read_for_run(conn, task_id, suggest_run_id))
            if entry["event_type"] == "component.completed"
            and isinstance(entry["payload"], dict)
            and entry["payload"].get("component") == "suggest"
        ),
        None,
    )
    if payload is None or not isinstance(payload.get("entrants"), list):
        return None
    return [uuid.UUID(str(value)) for value in payload["entrants"]]


def searched_option_ids(conn: Connection, *, task_id: uuid.UUID) -> set[uuid.UUID]:
    """Return the options of a task that already have a finished option search.

    An option search is a walk under a ``targeted`` intent record whose
    ``context.option_id`` names the option; it counts only when it ended
    ``succeeded`` or ``degraded``, so a rebuild retries a failed, aborted or
    interrupted one.

    Args:
        conn: Open connection.
        task_id: The task.

    Returns:
        The option ids.
    """
    values = conn.execute(
        select(evidence_scope.c.context["option_id"].astext)
        .select_from(
            evidence_scope.join(
                capability_run,
                (capability_run.c.evidence_scope_id == evidence_scope.c.evidence_scope_id)
                & (capability_run.c.task_id == evidence_scope.c.task_id),
            )
        )
        .where(evidence_scope.c.task_id == task_id)
        .where(evidence_scope.c.purpose == TARGETED_PURPOSE)
        .where(capability_run.c.status.in_(run_status.WITH_RESULT))
    ).scalars()
    found: set[uuid.UUID] = set()
    for value in values:
        try:
            found.add(uuid.UUID(str(value)))
        except (TypeError, ValueError):
            continue
    return found


def child_walks(
    conn: Connection, *, task_id: uuid.UUID, parent_id: uuid.UUID
) -> dict[uuid.UUID, str]:
    """Return a walk's child walks and their statuses.

    Args:
        conn: Open connection.
        task_id: The task.
        parent_id: The longlist walk.

    Returns:
        ``capability_run_id`` → status, for every child that has opened its row.
    """
    return {
        row.capability_run_id: row.status
        for row in conn.execute(
            select(capability_run.c.capability_run_id, capability_run.c.status)
            .where(capability_run.c.task_id == task_id)
            .where(capability_run.c.parent_capability_run_id == parent_id)
        )
    }


def child_acquired_total(
    conn: Connection, *, task_id: uuid.UUID, child_ids: list[uuid.UUID]
) -> int:
    """Return sources acquired by a set of child capability runs.

    Args:
        conn: Open connection.
        task_id: The task the children belong to. It narrows the read to that task's
            events, so the database does not scan every task's event log.
        child_ids: Child capability-run ids.

    Returns:
        The sum of acquired sources reported by the children.
    """
    if not child_ids:
        return 0
    total = conn.execute(
        select(
            func.coalesce(
                func.sum(cast(event_log.c.payload["acquired"].astext, Integer)),
                0,
            )
        )
        .select_from(event_log.join(runs, runs.c.run_id == event_log.c.run_id))
        .where(event_log.c.task_id == task_id)
        .where(event_log.c.event_type == "component.completed")
        .where(event_log.c.payload["component"].astext == "acquire")
        .where(runs.c.capability_run_id.in_(child_ids))
    ).scalar_one()
    return int(total)


def dispatched_children(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    parent_id: uuid.UUID,
    stage: str = OPTION_SEARCHES_STAGE,
) -> list[uuid.UUID] | None:
    """Return the children a walk's fan-out already dispatched, if it ran.

    The fan-out's stage-start event is the durable record that it ran (a
    parked-and-resumed walk must not fan out twice).

    Returns:
        The child ids in dispatch order, or ``None`` when no fan-out ran.
    """
    rows = conn.execute(
        select(event_log.c.payload)
        .where(event_log.c.task_id == task_id)
        .where(event_log.c.run_id.is_(None))
        .where(event_log.c.event_type == "run.started")
        .where(event_log.c.payload["component"].astext == stage)
        .where(event_log.c.payload["capability_run_id"].astext == str(parent_id))
        .order_by(event_log.c.sequence.desc())
        .limit(1)
    ).scalars()
    payload = next(iter(rows), None)
    if not isinstance(payload, dict):
        return None
    return [uuid.UUID(str(value)) for value in payload.get("child_capability_run_ids", [])]


def dispatch_option_searches(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    parent_id: uuid.UUID,
    plan_row: Mapping[str, Any],
    suggest_run_id: uuid.UUID | None,
    backends: RunnerBackends,
    session_id: uuid.UUID | None,
) -> list[uuid.UUID]:
    """The fan-out barrier: one child walk per entrant, after ``suggest``.

    Idempotent across a park: a fan-out that already ran returns the children
    it dispatched.

    Args:
        engine: Database engine.
        task_id: The task.
        parent_id: The longlist walk.
        plan_row: The walk's confirmed plan version (``plan_id``, ``version``,
            ``payload``).
        suggest_run_id: The walk's successful ``suggest`` run, or ``None``.
        backends: The runner backend bundle, passed to every child.
        session_id: The walk's tracing session, recorded on the stage event.

    Returns:
        The child walks' ids, in dispatch order.
    """
    with engine.connect() as conn:
        already = dispatched_children(conn, task_id=task_id, parent_id=parent_id)
        if already is not None:
            # A walk resumed past its join republished the
            # finished stage's count, which the hub then kept for ten minutes.
            # Once the stage's completion is written there is nothing to show.
            joined = conn.execute(
                select(event_log.c.event_id)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.run_id.is_(None))
                .where(event_log.c.event_type == "component.completed")
                .where(event_log.c.payload["component"].astext == OPTION_SEARCHES_STAGE)
                .where(event_log.c.payload["capability_run_id"].astext == str(parent_id))
                .limit(1)
            ).first()
            if joined is None:
                _start_progress_poll(
                    engine, task_id=task_id, parent_id=parent_id, child_ids=already
                )
            return already
        entrants = entrants_for_search(conn, task_id=task_id, suggest_run_id=suggest_run_id)

    return _fan_out(
        engine,
        task_id=task_id,
        parent_id=parent_id,
        plan_row=plan_row,
        session_id=session_id,
        stage=OPTION_SEARCHES_STAGE,
        requests=[
            _option_search_request(design, option_id=option_id, plan_row=plan_row, has_parent=True)
            for option_id, design in entrants
        ],
        backends=backends,
        log_event="option_search.fan_out",
    )


def _fan_out(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    parent_id: uuid.UUID,
    plan_row: Mapping[str, Any],
    session_id: uuid.UUID | None,
    stage: str,
    requests: list[ChildSearchRequest],
    backends: RunnerBackends,
    log_event: str,
    extra: Mapping[str, Any] | None = None,
) -> list[uuid.UUID]:
    """Write one child walk per request with the stage's record, then submit them.

    The children's rows (``queued``, the parent named) and the fan-out record
    that lists them commit in one transaction before any child is submitted,
    so a parent that dies at any point leaves either no child or every child
    on record: a resumed parent finds them all by its record.

    Args:
        engine: Database engine.
        task_id: The task.
        parent_id: The walk that fans out.
        plan_row: The walk's plan version (``plan_id``, ``version``).
        session_id: The walk's tracing session, recorded on the stage event.
        stage: The fan-out's stage.
        requests: Each child's intent record, plan and pool.
        backends: The runner backend bundle, passed to every child.
        log_event: The fan-out's log line.
        extra: More fields for the stage event and the log line.

    Returns:
        The child walks' ids, in dispatch order.
    """
    def write_children(conn: Connection) -> list[_Child]:
        children = [
            _write_child(
                conn,
                task_id=task_id,
                request=request,
                plan_row=plan_row,
                parent_capability_run_id=parent_id,
            )
            for request in requests
        ]
        child_ids = [child.child_id for child in children]
        events.append(
            conn,
            task_id=task_id,
            run_id=None,
            event_type="run.started",
            payload={
                "component": stage,
                "registry_component": stage,
                "plan_id": str(plan_row["plan_id"]),
                "plan_version": int(plan_row["version"]),
                "session_id": str(session_id) if session_id is not None else None,
                "capability_run_id": str(parent_id),
                "child_capability_run_ids": [str(child) for child in child_ids],
                "total": len(child_ids),
                **(extra or {}),
            },
        )
        return children

    children = fencing.fenced_write(engine, write_children, name="children.written")
    child_ids = [child.child_id for child in children]
    for index, child in enumerate(children):
        try:
            _submit_child(
                engine,
                child,
                task_id=task_id,
                plan_version=int(plan_row["version"]),
                parent_capability_run_id=parent_id,
                backends=backends,
                user_id=None,
            )
        except Exception:
            # A child no pool took would wait ``queued`` for ever: end it and
            # the ones after it before re-raising.
            _interrupt_children(engine, task_id=task_id, child_ids=child_ids[index:])
            raise
    log.info(
        log_event,
        task_id=str(task_id),
        capability_run_id=str(parent_id),
        total=len(child_ids),
        **(extra or {}),
    )
    _start_progress_poll(
        engine, task_id=task_id, parent_id=parent_id, child_ids=child_ids, stage=stage
    )
    return child_ids


def toc_join_timeout(children: int) -> float:
    """The item-search join timeout: ``max(floor, ceil(n / width) × round)`` seconds.

    The floor, the round and the width are the ``toc_join_floor_s``,
    ``toc_join_round_s`` and ``toc_item_width`` limits (1,800 s, 300 s and 8
    by default).
    """
    now = limits.current()
    return float(
        max(now.toc_join_floor_s, math.ceil(children / now.toc_item_width) * now.toc_join_round_s)
    )


def dispatch_toc_item_searches(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    parent_id: uuid.UUID,
    plan_row: Mapping[str, Any],
    backends: RunnerBackends,
    session_id: uuid.UUID | None,
    links: list[str] | None = None,
    stage: str = TOC_ITEM_SEARCHES_STAGE,
    dois: Mapping[str, list[str]] | None = None,
    scale: int = 1,
    reformulate: bool = False,
) -> list[uuid.UUID]:
    """A check walk's fan-out: one acquire-only item search per link (S3).

    Links on kept pathways first, at most :data:`TOC_LINK_CAP`; how many were
    left out is recorded on the stage event. Idempotent like the option
    searches' fan-out.

    Args:
        engine: Database engine.
        task_id: The theory-of-change task.
        parent_id: The check walk.
        plan_row: The walk's plan version (``plan_id``, ``version``, ``payload``).
        backends: The runner backend bundle, passed to every child.
        session_id: The walk's tracing session, recorded on the stage event.
        links: The links a named-link check covers, or ``None`` for all.
        stage: The fan-out's stage: the first, or the new links'.
        dois: Link id → the DOIs the user added to it: that link's search
            only looks them up.
        scale: The result multiplier every item search runs with (Find
            more evidence); 1 is the ordinary link search.
        reformulate: Search in the words of the research that would test each
            step, with the link's earlier queries ruled out.

    Returns:
        The child walks' ids, in dispatch order.
    """
    # Imported here: the ToC steps import the registry, which this module's
    # importers (the runner) must load first.
    from policy_atlas.theory_of_change.check.selecting import previous_queries
    from policy_atlas.theory_of_change.check.shared import item_search_intents

    with engine.connect() as conn:
        already = dispatched_children(
            conn, task_id=task_id, parent_id=parent_id, stage=stage
        )
        if already is not None:
            return already
        intents, left_out = item_search_intents(
            conn, task_id=task_id, payload=plan_row["payload"], links=links
        )
        earlier = (
            {link: previous_queries(conn, task_id=task_id, link_id=link) for link, _ in intents}
            if reformulate
            else {}
        )
    plan = validate_plan(THEORY_OF_CHANGE, plan_row["payload"])

    requests = [
        ChildSearchRequest(
            intent=intent,
            context={
                "capability": THEORY_OF_CHANGE,
                "link_id": link_id,
                ACQUIRE_ONLY_KEY: True,
                **({TOC_LINK_SCALE_KEY: scale} if scale > 1 else {}),
                **({TOC_REFORMULATE_KEY: earlier.get(link_id, [])} if reformulate else {}),
                **({"lookup_dois": list(dois[link_id])} if dois and link_id in dois else {}),
            },
            plan=plan,
            plan_id=uuid.UUID(str(plan_row["plan_id"])),
            pool=toc_item_pool,
        )
        for link_id, intent in intents
    ]
    return _fan_out(
        engine,
        task_id=task_id,
        parent_id=parent_id,
        plan_row=plan_row,
        session_id=session_id,
        stage=stage,
        requests=requests,
        backends=backends,
        log_event="toc_item_search.fan_out",
        extra={"links_left_out": left_out},
    )


def join_option_searches(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    parent_id: uuid.UUID,
    child_ids: list[uuid.UUID],
    stage: str = OPTION_SEARCHES_STAGE,
    timeout: float | None = None,
    walk_timeout: float | None = None,
    on_walks_cut: Callable[[list[uuid.UUID]], None] | None = None,
    on_end: Callable[[Connection, JoinOutcome], None] | None = None,
) -> JoinOutcome:
    """The join barrier: wait for every child, outside any transaction.

    Polls the children's statuses (each read is its own short connection)
    until every child has a terminal status. A child's time counts from its
    own stored start (when a pool worker opened its row), never from the
    join: a child still waiting for its pool is not timed. A child that has
    run longer than ``timeout`` is marked ``interrupted`` and its stop flag
    is set. With ``walk_timeout``, the same happens at that shorter limit and
    ``on_walks_cut`` hears of it. Each look also reads the parent's stop flag:
    a stopped parent ends the join at once. Emits the stage's completion.

    Args:
        engine: Database engine.
        task_id: The task.
        parent_id: The walk that fanned out.
        child_ids: The children the fan-out dispatched.
        stage: The barrier stage the completion is emitted under.
        timeout: Seconds each child may run from its own start; ``None``
            uses the ``option_search_join_timeout_s`` limit.
        walk_timeout: A shorter limit of the same kind whose cuts are
            reported to ``on_walks_cut``, or ``None``.
        on_walks_cut: Called with the children ``walk_timeout`` cut off, as
            soon as they are marked ``interrupted``.
        on_end: Called inside the transaction that writes the stage's
            completion, with the counts (the parent stores its state there).
            That transaction runs again after a passing database failure, so
            ``on_end`` must be safe to run twice.

    Returns:
        The counts.

    Raises:
        WalkStopped: The parent's stop flag is set.
    """
    wait_s = limits.current().option_search_join_timeout_s if timeout is None else timeout
    statuses: dict[uuid.UUID, str] = {}
    pending: list[uuid.UUID] = list(child_ids)
    sources = 0
    cut: list[uuid.UUID] = []
    # The progress poll started at the fan-out ends here: from now on this
    # loop publishes the same line.
    _stop_progress_poll(parent_id)
    limits_s = [limit_s for limit_s in (walk_timeout, wait_s) if limit_s is not None]
    while True:
        # One connection and one read of each kind for each look.
        with engine.connect() as conn:
            stop = stops.join_look(conn, capability_run_id=parent_id)
            if stop is not None:
                log.info(
                    "option_search.join_stopped",
                    task_id=str(task_id),
                    capability_run_id=str(parent_id),
                    reason=stop,
                )
                raise stops.WalkStopped(stop)
            statuses, sources = _publish_progress_on(
                conn, task_id=task_id, parent_id=parent_id, child_ids=child_ids, stage=stage
            )
            pending = [child for child in child_ids if not _ended(child, statuses.get(child))]
            now = datetime.now(UTC)
            running = (
                _running_since_before(
                    conn,
                    task_id=task_id,
                    child_ids=pending,
                    cutoff=now - timedelta(seconds=min(limits_s)),
                )
                if pending and limits_s
                else {}
            )
        for limit_s, report in ((walk_timeout, on_walks_cut), (wait_s, None)):
            if limit_s is None or not pending:
                continue
            cutoff = now - timedelta(seconds=limit_s)
            overdue = [child for child in pending if child in running and running[child] < cutoff]
            if overdue:
                cut.extend(_interrupt_children(engine, task_id=task_id, child_ids=overdue))
                if report is not None:
                    report(overdue)
                pending = [child for child in pending if child not in overdue]
        if not pending:
            break
        time.sleep(OPTION_SEARCH_JOIN_POLL)
    interrupted = cut
    for child in cut:
        statuses[child] = "interrupted"
    finished = sum(1 for child in child_ids if statuses.get(child) in run_status.WITH_RESULT)
    outcome = JoinOutcome(
        total=len(child_ids),
        finished=finished,
        failed=len(child_ids) - finished,
        interrupted=tuple(interrupted),
    )

    def end(conn: Connection) -> None:
        events.append(
            conn,
            task_id=task_id,
            run_id=None,
            event_type="component.completed",
            payload={
                "component": stage,
                # The walk this stage belongs to: the event has no component
                # run to name it.
                "capability_run_id": str(parent_id),
                "total": outcome.total,
                "finished": outcome.finished,
                "failed": outcome.failed,
                "sources": sources,
            },
        )
        if on_end is not None:
            on_end(conn, outcome)

    fencing.fenced_write(engine, end, name="join.ended")
    log.info(
        "option_search.joined",
        task_id=str(task_id),
        capability_run_id=str(parent_id),
        total=outcome.total,
        finished=outcome.finished,
        failed=outcome.failed,
        interrupted=len(outcome.interrupted),
    )
    return outcome


def _publish_progress(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    parent_id: uuid.UUID,
    child_ids: list[uuid.UUID],
    stage: str = OPTION_SEARCHES_STAGE,
) -> tuple[dict[uuid.UUID, str], int]:
    """Read the children once and publish the stage's progress tick.

    The one body of the join's loop and the fan-out's progress poll, on the
    walk's fan-out row: "n of M searches done · S sources" for the option
    searches, "n of M searches done · S found" for a theory of change's item
    searches.

    Args:
        engine: Database engine.
        task_id: The task.
        parent_id: The walk that fanned out.
        child_ids: The children the fan-out dispatched.
        stage: The fan-out's stage, which the tick is published under.

    Returns:
        The children's statuses and the sources they have acquired.
    """
    with engine.connect() as conn:
        return _publish_progress_on(
            conn, task_id=task_id, parent_id=parent_id, child_ids=child_ids, stage=stage
        )


def _publish_progress_on(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    parent_id: uuid.UUID,
    child_ids: list[uuid.UUID],
    stage: str,
) -> tuple[dict[uuid.UUID, str], int]:
    """:func:`_publish_progress` on an open connection."""
    statuses = child_walks(conn, task_id=task_id, parent_id=parent_id)
    sources = child_acquired_total(conn, task_id=task_id, child_ids=child_ids)
    finished = sum(1 for child in child_ids if statuses.get(child) in run_status.WITH_RESULT)
    unit = "searches"
    if stage == OPTION_SEARCHES_STAGE:
        line = activity(
            "option_searches.progress", done=finished, total=len(child_ids), sources=sources
        )
    elif stage == OPTION_ASSESSMENTS_STAGE:
        # An option is done when its walk has ended, however it ended.
        finished = sum(1 for child in child_ids if statuses.get(child) in run_status.ENDED)
        line = activity("option_assessments.progress", done=finished, total=len(child_ids))
        unit = "options"
    else:
        line = activity(
            "toc_searches.progress", done=finished, total=len(child_ids), found=sources
        )
    tick_hub.publish_tick(
        task_id,
        stage=stage,
        activity=line,
        done=finished,
        total=len(child_ids),
        unit=unit,
        run_id=parent_id,
    )
    return statuses, sources


def _start_progress_poll(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    parent_id: uuid.UUID,
    child_ids: list[uuid.UUID],
    stage: str = OPTION_SEARCHES_STAGE,
) -> None:
    """Keep the stage's count current from the fan-out until the join.

    The walk runs its own broad search between the fan-out and the join, so
    without this the ``option_searches`` row would read nothing until that
    search ended. Publishes the first tick ("0 of M
    searches done · 0 sources") at once, then a daemon thread re-reads every
    :data:`OPTION_SEARCH_JOIN_POLL` seconds. It stops when the join or
    :func:`abandon_children` stops it, when every child has ended, or after
    the ``option_search_join_timeout_s`` limit (a walk resumed past its join never
    joins again). A failed read never touches the walk: the poll logs and
    stops.

    Args:
        engine: Database engine.
        task_id: The task.
        parent_id: The longlist walk.
        child_ids: The children the fan-out dispatched.
        stage: The fan-out's stage, which the ticks are published under.
    """
    if not child_ids:
        return
    _stop_progress_poll(parent_id)
    stop = threading.Event()
    deadline = time.monotonic() + limits.current().option_search_join_timeout_s

    def publish() -> bool:
        """Publish once; whether the poll should go on."""
        try:
            statuses, _ = _publish_progress(
                engine, task_id=task_id, parent_id=parent_id, child_ids=child_ids, stage=stage
            )
        except Exception:
            log.warning(
                "option_search.progress_poll_failed",
                task_id=str(task_id),
                capability_run_id=str(parent_id),
                exc_info=True,
            )
            return False
        ended = all(_ended(child, statuses.get(child)) for child in child_ids)
        return not ended and time.monotonic() < deadline

    # The first tick at the fan-out itself, before the walk's own search.
    if not publish():
        return

    def poll() -> None:
        while not stop.wait(OPTION_SEARCH_JOIN_POLL):
            if not publish():
                break
        with _handles_lock:
            handle = _progress_polls.get(parent_id)
            if handle is not None and handle[1] is stop:
                del _progress_polls[parent_id]

    thread = threading.Thread(
        target=poll, name=f"option-search-progress-{parent_id}", daemon=True
    )
    with _handles_lock:
        _progress_polls[parent_id] = (thread, stop)
    thread.start()


def _stop_progress_poll(parent_id: uuid.UUID) -> None:
    """Stop the walk's progress poll, if one runs, and wait for it to end."""
    with _handles_lock:
        handle = _progress_polls.pop(parent_id, None)
    if handle is None:
        return
    thread, stop = handle
    stop.set()
    if thread is not threading.current_thread():
        thread.join(timeout=5.0)


def _running_since_before(
    conn: Connection, *, task_id: uuid.UUID, child_ids: list[uuid.UUID], cutoff: datetime
) -> dict[uuid.UUID, datetime]:
    """The children that opened their row before ``cutoff`` and still run, with their start.

    A child still ``queued`` waits for its pool; its time has not started.
    """
    return {
        row.capability_run_id: row.started_at
        for row in conn.execute(
            select(capability_run.c.capability_run_id, capability_run.c.started_at)
            .where(capability_run.c.task_id == task_id)
            .where(capability_run.c.capability_run_id.in_(child_ids))
            .where(capability_run.c.status.in_(("running", "paused")))
            .where(capability_run.c.started_at < cutoff)
        )
    }


def walk_cut_off(engine: Engine, *, task_id: uuid.UUID, capability_run_id: uuid.UUID) -> bool:
    """Whether a child walk was cut off by its parent while it ran.

    A child the join or its parent's end stopped keeps running on its worker
    until it checks: the runner asks before each step and stops without
    writing more.

    Args:
        engine: Database engine.
        task_id: The task.
        capability_run_id: The child walk.

    Returns:
        Whether the walk's stop flag is set or its row is no longer active.
    """
    with engine.connect() as conn:
        walk = conn.execute(
            select(capability_run.c.status, capability_run.c.stop_reason)
            .where(capability_run.c.task_id == task_id)
            .where(capability_run.c.capability_run_id == capability_run_id)
        ).one_or_none()
    return walk is not None and (
        walk.stop_reason is not None or walk.status not in run_status.ACTIVE
    )


def child_walk_cut_off_before_commit(
    conn: Connection, *, task_id: uuid.UUID, capability_run_id: uuid.UUID
) -> bool:
    """Whether an assessment's option walk was cut off, checked inside the step's transaction.

    :func:`walk_cut_off` runs before a step; a parent can cut the walk off while
    the step runs. Asked just before the step's transaction commits, with the
    walk row locked, so the parent cannot mark the walk between this check and
    the commit. Only an assessment's option walk (a child under the assessment
    purpose) is checked; every other walk commits its step as it always has.

    Args:
        conn: The step's open transaction.
        task_id: The task.
        capability_run_id: The walk.

    Returns:
        Whether the walk is an option walk its parent has cut off; the caller
        then rolls the step back.
    """
    walk = conn.execute(
        select(capability_run.c.parent_capability_run_id, evidence_scope.c.purpose)
        .select_from(
            capability_run.join(
                evidence_scope,
                (evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
                & (evidence_scope.c.task_id == capability_run.c.task_id),
            )
        )
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == capability_run_id)
    ).one_or_none()
    if walk is None or walk.parent_capability_run_id is None or walk.purpose != ASSESSMENT_PURPOSE:
        return False
    try:
        # NOWAIT: only a writer ending or stopping the walk ever holds a
        # child's row; this check does not wait for that writer.
        with conn.begin_nested():
            locked = conn.execute(
                select(capability_run.c.status, capability_run.c.stop_reason)
                .where(capability_run.c.task_id == task_id)
                .where(capability_run.c.capability_run_id == capability_run_id)
                .with_for_update(nowait=True)
            ).one()
    except OperationalError as exc:
        if isinstance(exc.orig, LockNotAvailable):
            return True
        raise
    return locked.stop_reason is not None or locked.status not in run_status.ACTIVE


def _ended(child: uuid.UUID, status: str | None) -> bool:
    """Whether a child has ended: a terminal status, or no row at all.

    Every child's row is written with its fan-out record, so a listed child
    with no row is one no worker can run (written before rows were).
    """
    del child
    return status is None or status in run_status.ENDED


def _interrupt_children(
    engine: Engine, *, task_id: uuid.UUID, child_ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    """Stop each child: set its stop flag and mark its row ``interrupted``.

    A child still waiting for its pool sees its row ended when the pool
    starts it, and runs no step. One already started sees its flag at its
    next check (before each step) and stops without writing more.

    Returns:
        The children whose row this call ended.
    """
    return [
        child
        for child in child_ids
        if _end_child(engine, task_id=task_id, child_id=child, status="interrupted", stop=True)
    ]


#: The pool each fan-out's children run on.
_STAGE_POOLS: dict[str, Callable[[], ThreadPoolExecutor]] = {
    OPTION_SEARCHES_STAGE: option_search_pool,
    TOC_ITEM_SEARCHES_STAGE: toc_item_pool,
    TOC_NEW_LINK_SEARCHES_STAGE: toc_item_pool,
    TOC_RETRY_SEARCHES_STAGE: toc_item_pool,
    OPTION_ASSESSMENTS_STAGE: assess_pool,
}


def take_children_as_found(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    parent_id: uuid.UUID,
    stage: str,
    backends: RunnerBackends,
) -> list[uuid.UUID]:
    """Take a fan-out's children as a parent taken over by another worker finds them.

    A child with a terminal status is kept. Any other child, ``queued`` or
    left ``running`` by a dead worker, is started again on this worker under
    its own id: its open attempts are closed as ``cut`` and it runs from the
    start (an option or item search is one step; an option walk skips the
    work its steps already saved). A child its parent had stopped is ended
    instead. The caller then joins them as usual.

    Args:
        engine: Database engine.
        task_id: The task.
        parent_id: The walk that fanned out.
        stage: The fan-out's stage.
        backends: The runner backend bundle the restarted children run with.

    Returns:
        Every child the fan-out recorded, in dispatch order (none if it never ran).
    """
    from policy_atlas.options_scoping.assess.store import UNFINISHED_STATES
    from policy_atlas.runtime import step_io

    with engine.connect() as conn:
        child_ids = dispatched_children(conn, task_id=task_id, parent_id=parent_id, stage=stage)
        rows = {
            row.capability_run_id: row
            for row in conn.execute(
                select(
                    capability_run.c.capability_run_id,
                    capability_run.c.status,
                    capability_run.c.stop_reason,
                    capability_run.c.evidence_scope_id,
                    capability_run.c.plan_id,
                    capability_run.c.plan_version,
                    task_plan.c.payload,
                )
                .select_from(
                    capability_run.join(
                        task_plan, task_plan.c.plan_id == capability_run.c.plan_id
                    )
                )
                .where(capability_run.c.task_id == task_id)
                .where(capability_run.c.parent_capability_run_id == parent_id)
            )
        }
    restarted: list[uuid.UUID] = []
    for child in child_ids or []:
        row = rows.get(child)
        if row is None or row.status in run_status.ENDED:
            continue
        if row.stop_reason is not None:
            _end_child(engine, task_id=task_id, child_id=child, status="interrupted")
            continue
        def requeue(conn: Connection, child: uuid.UUID = child) -> None:
            step_io.cut_open_attempts(conn, capability_run_id=child)
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == child)
                .where(capability_run.c.status.in_(run_status.ACTIVE))
                .values(status="queued")
            )
            # An option walk's assessment row starts its states again too.
            conn.execute(
                update(option_assessment)
                .where(option_assessment.c.task_id == task_id)
                .where(option_assessment.c.capability_run_id == child)
                .where(option_assessment.c.state.in_(UNFINISHED_STATES))
                .values(state="queued")
            )

        fencing.fenced_write(engine, requeue, name="child.requeued")
        unattended = _STAGE_POOLS[stage] is not toc_item_pool
        plan = walk_plan(THEORY_OF_CHANGE, row.payload, unattended=unattended)
        _submit_child(
            engine,
            _Child(
                child_id=child,
                scope_id=row.evidence_scope_id,
                request=ChildSearchRequest(
                    intent="",
                    context={},
                    plan=plan,
                    plan_id=row.plan_id,
                    pool=_STAGE_POOLS[stage],
                    unattended=unattended,
                ),
            ),
            task_id=task_id,
            plan_version=row.plan_version,
            parent_capability_run_id=parent_id,
            backends=backends,
            user_id=None,
        )
        restarted.append(child)
    log.info(
        "option_search.children_taken",
        task_id=str(task_id),
        capability_run_id=str(parent_id),
        stage=stage,
        restarted=len(restarted),
    )
    if restarted and child_ids:
        _start_progress_poll(
            engine, task_id=task_id, parent_id=parent_id, child_ids=child_ids, stage=stage
        )
    return child_ids or []


def abandon_children(
    engine: Engine, *, task_id: uuid.UUID, parent_id: uuid.UUID
) -> list[uuid.UUID]:
    """End every child of a walk that the join did not see end.

    Called on every end of a longlist walk (its ``_finish_run`` and an
    exception out of the walk): after a join every child is already terminal
    and this changes nothing; when the walk ended between the fan-out and the
    join, its children are cancelled and ended ``interrupted``. A child's
    failure never fails the parent; nor does this.

    Args:
        engine: Database engine.
        task_id: The task.
        parent_id: The longlist walk.

    Returns:
        The children whose row this call ended.
    """
    _stop_progress_poll(parent_id)
    with engine.connect() as conn:
        child_ids = [
            child
            for stage in (
                OPTION_SEARCHES_STAGE,
                TOC_ITEM_SEARCHES_STAGE,
                TOC_NEW_LINK_SEARCHES_STAGE,
                TOC_RETRY_SEARCHES_STAGE,
                OPTION_ASSESSMENTS_STAGE,
            )
            for child in dispatched_children(
                conn, task_id=task_id, parent_id=parent_id, stage=stage
            )
            or []
        ]
        if not child_ids:
            return []
        statuses = child_walks(conn, task_id=task_id, parent_id=parent_id)
    pending = [child for child in child_ids if not _ended(child, statuses.get(child))]
    if not pending:
        return []
    interrupted = _interrupt_children(engine, task_id=task_id, child_ids=pending)
    log.info(
        "option_search.abandoned_with_parent",
        task_id=str(task_id),
        capability_run_id=str(parent_id),
        pending=len(pending),
        interrupted=len(interrupted),
    )
    return interrupted
