"""Durable API-side continuation protocol for parked capability walks.

The module deliberately contains no HTTP framework code.  Callers translate its
domain exceptions and result objects into their transport contract, then dispatch
``execute_continuation`` on their own worker executor.
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

import structlog
from sqlalchemy import select, update
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.lifecycle import touch_task
from policy_atlas.api.locks import task_lock
from policy_atlas.core import events
from policy_atlas.core.schema import (
    capability_run,
    characterisation_result,
    event_log,
    model_job,
    task_plan,
)
from policy_atlas.core.tags import has_control_character
from policy_atlas.options_scoping.assess.store import (
    OPTION_ASSESSMENT_KEY,
    STOPPED_RUN_REASON,
    fail_unfinished,
    listed_assessment_ids,
)
from policy_atlas.runtime import fencing, steering_events
from policy_atlas.runtime import runner as runner_module
from policy_atlas.runtime.agent_backend import AgentBackend
from policy_atlas.runtime.capability_registry import (
    capability_of_task,
    compose_plan,
    expect_task_plan,
    intent_record,
    lattice_for,
)
from policy_atlas.runtime.continuation_state import ResumeDecision, build
from policy_atlas.runtime.conversation_lifecycle import close_task_agent_conversation
from policy_atlas.runtime.runner import RunPlanOutcome, run_plan
from policy_atlas.runtime.scoping_plan import ASSESSMENT_PURPOSE, LONGLIST_PURPOSE
from policy_atlas.runtime.steering import (
    BASELINE_CONFIRM,
    Adjust,
    CompiledFragment,
    FanOut,
    PausePoint,
    ReEnterSegment,
    RefusedFragment,
    RerunSurface,
    SteeringAdjustmentError,
    SteeringDeltaInvalid,
    SteeringValidationCtx,
    apply_adjustment,
    apply_replacement_rerun,
    apply_segment_reentry,
    compile_fanout,
    pause_points,
    render_fanout_confirmation,
    validate_steering_delta,
)
from policy_atlas.runtime.stops import active_descendants
from policy_atlas.runtime.task_plan import canonical_steer_point
from policy_atlas.runtime.worker import QUEUE_PAYLOAD_VERSION

log = structlog.get_logger()

class ConfirmTokenExpiredError(Exception):
    """A free-text confirm token was lost to restart/eviction — recompile to proceed.

    Distinct from ``LookupError`` so the router can surface the recovery action
    (409 ``confirm_expired``) instead of an opaque 404.
    """


class AlreadyAnsweredError(Exception):
    """Raised when a check-in already has a durable decision."""


class InvalidResponseError(ValueError):
    """Raised when a response is outside the pause's durable affordances."""


#: What the options-scoping baseline gate says to anything but its own two
#: options. It names them rather than describing the refusal.
_GATE_OPTIONS_ONLY = (
    "this check-in offers Confirm plan and build longlist, or Change the plan"
)


@dataclass(frozen=True)
class AnswerResult:
    """The durable result of answering a parked check-in.

    Args:
        capability_run_id: Parked walk that received the answer.
        decision_event_id: Appended steering-decision event identity.
        continuation_requested: Whether a worker should be dispatched.
        follow_on: The walk the caller opens once this answer has committed,
            or ``None``: ``"longlist"`` for "Confirm plan and build
            longlist" at the baseline gate.
    """

    capability_run_id: uuid.UUID
    decision_event_id: uuid.UUID
    continuation_requested: bool
    follow_on: str | None = None


@dataclass(frozen=True)
class CompiledSteer:
    """A free-text fan-out awaiting explicit confirmation.

    Args:
        render: Deterministic confirmation render.
        confirm_token: Opaque one-use token that confirms this compilation.
        stored: What the compile job stores, so a confirm on any API process
            can apply it: the render, the token, the parked walk, the user's
            words and the compiled fan-out.
    """

    render: str
    confirm_token: str
    stored: dict[str, Any]


@dataclass(frozen=True)
class _Pause:
    """A pending durable pause and its event attachment."""

    capability_run_id: uuid.UUID
    event_id: uuid.UUID
    run_id: uuid.UUID
    sequence: int
    payload: dict[str, Any]


def answer_check_in(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    check_in_id: uuid.UUID,
    response: Any,
    actor: str,
    agent: AgentBackend | None = None,
) -> AnswerResult:
    """Persist one canonical check-in response and its continuation request.

    Args:
        engine: Database engine.
        task_id: Task owning the parked walk.
        check_in_id: Durable ``steering.pause`` event identity.
        response: Transport response model or mapping with a ``kind`` field.
        actor: Authenticated actor recorded in logs.
        agent: Present for API symmetry; free text uses
            :func:`compile_free_text` and is not applied here.

    Returns:
        The committed answer result.

    Raises:
        LookupError: If the task, check-in, or parked run is absent.
        AlreadyAnsweredError: If this pause was already decided.
        InvalidResponseError: If the response is not in the durable affordance set.
    """
    del agent
    with engine.begin() as conn:
        task_lock(conn, task_id)
        pause = _pending_pause(conn, task_id=task_id, check_in_id=check_in_id)
        state = build(engine, task_id=task_id, capability_run_id=pause.capability_run_id)
        kind = _field(response, "kind")
        if kind == "free_text":
            raise InvalidResponseError("free text must be compiled before it is confirmed")
        if kind == "free_text_confirm":
            raise InvalidResponseError("free-text confirmation uses confirm_free_text")
        # The baseline gate offers two **ends**, and both of them are written
        # out: "Confirm plan and build longlist" finishes the walk, "Change
        # the plan" ends it and leaves the plan ``approved`` so it can be
        # edited. The generic ``abort`` is neither — it abandons the plan —
        # and reaching it here would hand the user a plan they were invited to
        # change and cannot. So at this one pause the universal floor is
        # closed and only the offered ids are answers.
        at_baseline_gate = _is_baseline_gate(pause.payload)
        if kind == "abort":
            if at_baseline_gate:
                raise InvalidResponseError(_GATE_OPTIONS_ONLY)
            return _persist_abort(
                conn, task_id=task_id, pause=pause, state=state, actor=actor
            )
        if kind != "option":
            raise InvalidResponseError("check-in response kind is not supported")

        option = _offered_option(
            pause.payload,
            _require_str(response, "option_id"),
            allow_floor=not at_baseline_gate,
        )
        params = _field(response, "params")
        if at_baseline_gate:
            # The gate's two options are ends, not amendments: the pause payload
            # names the steer point, so neither branch is keyed off the option
            # id alone.
            if params is not None:
                raise InvalidResponseError("the baseline gate does not accept parameters")
            if option.get("id") == "change_plan":
                return _persist_change_plan(
                    conn, task_id=task_id, pause=pause, state=state, actor=actor
                )
            if option.get("id") == "confirm_plan":
                return _persist_confirm_plan(
                    conn, task_id=task_id, pause=pause, state=state, actor=actor
                )
        _validate_offered_authored_delta(option, state=state, pause_payload=pause.payload)
        intent = _canonical_intent(option, params=params)
        renames = _theme_renames(params, pause.payload)
        try:
            result = _persist_intent(
                conn,
                task_id=task_id,
                pause=pause,
                state=state,
                intent=intent,
                actor=actor,
                option_id=_optional_str(option.get("id")),
                decision_extra=(
                    _baseline_gate_decision(pause.payload, state)
                    if at_baseline_gate
                    else None
                ),
            )
            if renames:
                _apply_theme_renames(
                    conn, task_id=task_id, pause=pause, state=state, renames=renames
                )
            return result
        except SteeringAdjustmentError as exc:
            raise InvalidResponseError(str(exc)) from exc


def compile_free_text(
    engine: Engine,
    agent: AgentBackend,
    *,
    task_id: uuid.UUID,
    check_in_id: uuid.UUID,
    text: str,
) -> CompiledSteer:
    """Compile free-text steering without changing durable state.

    Args:
        engine: Database engine.
        agent: Router backend used for the bounded fan-out compile.
        task_id: Task owning the parked walk.
        check_in_id: Durable ``steering.pause`` event identity.
        text: User's free-text steering request.

    Returns:
        A deterministic confirmation render, its token, and what to store.

    Raises:
        LookupError: If the pause is absent or already decided.
        InvalidResponseError: If ``text`` is empty.
    """
    check_compilable(engine, task_id=task_id, check_in_id=check_in_id, text=text)
    with engine.begin() as conn:
        task_lock(conn, task_id)
        pause = _pending_pause(conn, task_id=task_id, check_in_id=check_in_id)
        state = build(engine, task_id=task_id, capability_run_id=pause.capability_run_id)
    point = PausePoint(
        cast(Literal["after_component", "before_component"], pause.payload["boundary"]),
        cast(str, pause.payload["component"]),
    )
    router_state = runner_module._SteeringState(
        plan=state.plan,
        capability=state.capability,
        plan_id=state.plan_id,
        plan_version=state.plan_version,
        plan_row_id=state.plan_row_id,
        chain=state.chain,
        pause_points=state.pause_points,
        pending_overlays=state.pending_overlays,
    )
    context = runner_module._router_pause_context(
        point,
        state=router_state,
        steer_point_name=_optional_str(
            canonical_steer_point(pause.payload.get("steer_point"))
        ),
        options=_options(pause.payload),
        completed_components=state.completed_components,
        rerun_component=_optional_str(pause.payload.get("rerun_component")),
        segment_reentry_allowed=_bool_affordance(pause.payload, "segment_reentry_allowed"),
    )
    compiled = agent.route(text, context, session_id=state.session_id)
    fanout = compile_fanout(
        compiled,
        backend_scope=expect_task_plan(state.plan).backend_scope,
        current_components=set(state.chain.components),
        completed_components=state.completed_components,
        rerun_surface=RerunSurface(
            replacement_component=_optional_str(pause.payload.get("rerun_component")),
            segment_reentry_available=_bool_affordance(pause.payload, "segment_reentry_allowed"),
        ),
    )
    token = uuid.uuid4().hex
    render = render_fanout_confirmation(fanout)
    return CompiledSteer(
        render=render,
        confirm_token=token,
        stored={
            "render": render,
            "confirm_token": token,
            "capability_run_id": str(pause.capability_run_id),
            "user_text": text,
            "fanout": fanout.as_interpreted_action(),
        },
    )


def check_compilable(
    engine: Engine, *, task_id: uuid.UUID, check_in_id: uuid.UUID, text: str
) -> None:
    """Refuse a free-text compile that cannot start, before any model call.

    Args:
        engine: Database engine.
        task_id: Task owning the parked walk.
        check_in_id: Durable ``steering.pause`` event identity.
        text: User's free-text steering request.

    Raises:
        LookupError: If the pause is absent or already decided.
        InvalidResponseError: If ``text`` is empty.
    """
    if not text.strip():
        raise InvalidResponseError("free-text steering must not be empty")
    with engine.connect() as conn:
        _pending_pause(conn, task_id=task_id, check_in_id=check_in_id)


def _stored_fanout(stored: dict[str, Any]) -> FanOut:
    """Rebuild a compiled fan-out from its stored form."""
    return FanOut(
        compiled=[CompiledFragment(**fragment) for fragment in stored["compiled"]],
        refused=[RefusedFragment(**fragment) for fragment in stored["refused"]],
        summary=stored["summary"],
    )


def confirm_free_text(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    check_in_id: uuid.UUID,
    confirm_token: str,
    apply: bool,
    actor: str,
) -> AnswerResult | None:
    """Confirm or discard one stored free-text compilation.

    The compilation is read from its compile job's stored result, so the
    confirm works on any API process. Its token is used once: it is taken off
    the stored result in the same transaction that applies it.

    Args:
        engine: Database engine.
        task_id: Task owning the parked walk.
        check_in_id: Pause the compilation belongs to.
        confirm_token: Opaque token from the compile's stored result.
        apply: Whether to persist the compiled fan-out.
        actor: Authenticated actor recorded in logs.

    Returns:
        ``None`` when discarded, otherwise the committed answer result.

    Raises:
        ConfirmTokenExpiredError: If no compilation of this check-in holds the
            token (never compiled, or already used).
        LookupError: If the parked walk changed since the compile.
        AlreadyAnsweredError: If another answer resolved the pause first.
        InvalidResponseError: If the compilation contains no applicable fragment.
    """
    with engine.begin() as conn:
        task_lock(conn, task_id)
        job = conn.execute(
            select(model_job.c.job_id, model_job.c.result)
            .where(model_job.c.task_id == task_id)
            .where(model_job.c.kind == "compile")
            .where(model_job.c.subject_id == check_in_id)
            .where(model_job.c.status == "completed")
            .where(model_job.c.result["confirm_token"].astext == confirm_token)
            .with_for_update()
        ).one_or_none()
        if job is None:
            raise ConfirmTokenExpiredError(
                "the compiled preview is no longer available - compile the request again"
            )
        stored = dict(job.result)
        conn.execute(
            update(model_job)
            .where(model_job.c.job_id == job.job_id)
            .values(result={key: value for key, value in stored.items() if key != "confirm_token"})
        )
        if not apply:
            return None
        fanout = _stored_fanout(stored["fanout"])
        if not fanout.compiled:
            raise InvalidResponseError("the compiled steering request has no applicable change")
        pause = _pending_pause(conn, task_id=task_id, check_in_id=check_in_id)
        if str(pause.capability_run_id) != stored["capability_run_id"]:
            raise LookupError("free-text confirmation no longer matches the parked walk")
        state = build(engine, task_id=task_id, capability_run_id=pause.capability_run_id)
        try:
            return _persist_fanout(
                conn,
                task_id=task_id,
                pause=pause,
                state=state,
                fanout=fanout,
                user_text=stored["user_text"],
                actor=actor,
            )
        except SteeringAdjustmentError as exc:
            raise InvalidResponseError(str(exc)) from exc


def record_claim(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    requested_event_id: uuid.UUID,
    decision_event_id: uuid.UUID,
) -> None:
    """Append ``continuation.claimed`` for a paused run a worker has just taken again.

    The history of the claim (the queue itself is the run's row). Takes the
    task row first, the lock order every walk write keeps.

    Args:
        conn: A connection inside the worker's fenced write transaction.
        task_id: Task owning the walk.
        capability_run_id: The walk.
        requested_event_id: The answer's ``continuation.requested`` event.
        decision_event_id: The steering decision being resumed from.
    """
    task_lock(conn, task_id)
    requested_run_id = conn.execute(
        select(event_log.c.run_id).where(event_log.c.event_id == requested_event_id)
    ).scalar_one_or_none()
    events.append(
        conn,
        task_id=task_id,
        run_id=requested_run_id,
        event_type="continuation.claimed",
        payload={
            "capability_run_id": str(capability_run_id),
            "decision_event_id": str(decision_event_id),
            "requested_event_id": str(requested_event_id),
            "claimed_at": datetime.now(UTC).isoformat(),
        },
    )
    log.info(
        "continuation.claimed", task_id=str(task_id), capability_run_id=str(capability_run_id)
    )


def has_pause_snapshot(
    conn: Connection, *, task_id: uuid.UUID, capability_run_id: uuid.UUID
) -> bool:
    """Whether a walk was parked once and continued: what a resume can start from.

    Args:
        conn: Open database connection.
        task_id: Task owning the walk.
        capability_run_id: The walk.

    Returns:
        ``True`` when the walk has a ``run.parked`` snapshot and a claimed
        continuation to carry on from.
    """
    kinds = {
        row["event_type"]
        for row in events.read(conn, task_id, ["run.parked", "continuation.claimed"])
        if _payload_uuid(row["payload"], "capability_run_id") == capability_run_id
    }
    return kinds == {"run.parked", "continuation.claimed"}


def execute_continuation(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    backends: Any,
    io: Any,
    discretion_hook: Any = None,
    agent: AgentBackend | None = None,
) -> RunPlanOutcome:
    """Rebuild and execute an already-claimed parked continuation.

    ``backends`` and ``io`` are deliberately required:
    a ``None`` default fell through to ``run_plan``'s stub bundle
    and ``NullIO``, which would run a real continuation on deterministic stubs
    that continue every later pause.

    Args:
        engine: Database engine.
        task_id: Task owning the walk.
        capability_run_id: Claimed walk to resume.
        backends: Runner component backends (the caller decides live vs stub).
        io: Runner IO seam (``ParkIO()`` on every worker path).
        discretion_hook: Optional runner discretion hook.
        agent: Optional router/watch backend.

    Returns:
        The resumed runner outcome.

    Raises:
        LookupError: If the walk or its claimed durable decision is absent.
    """
    state = build(engine, task_id=task_id, capability_run_id=capability_run_id)
    with engine.connect() as conn:
        cap = (
            conn.execute(
                select(capability_run)
                .where(capability_run.c.task_id == task_id)
                .where(capability_run.c.capability_run_id == capability_run_id)
            )
            .mappings()
            .one_or_none()
        )
        if cap is None:
            raise LookupError("capability run does not exist")
        decision = _claimed_decision(
            conn, task_id=task_id, capability_run_id=capability_run_id
        )
    resume = _resume_decision(state, decision)
    return run_plan(
        engine,
        task_id=task_id,
        evidence_scope_id=cap["evidence_scope_id"],
        plan=state.plan,
        plan_id=state.plan_id,
        plan_version=state.plan_version,
        plan_row_id=state.plan_row_id,
        backends=backends,
        io=io,
        discretion_hook=discretion_hook,
        # The walk's own stored switch, not the caller's default: a walk
        # started without the watch agent goes on without it.
        agent=None if state.agent_on is False else agent,
        resume_from=state,
        resume_decision=resume,
    )


def _fail_assessment_rows(
    conn: Connection, *, task_id: uuid.UUID, capability_run_id: uuid.UUID
) -> None:
    """End the assessments an interrupted assessment walk owns that are still on their way.

    An option walk owns its own row; a parent walk the rows it listed. Left
    alone, an option shows as being assessed until the next start fails it.
    Other walks' rows are not touched: an option walk's siblings run on.
    """
    purpose, context = intent_record(conn, task_id=task_id, walk_id=capability_run_id)
    if purpose != ASSESSMENT_PURPOSE:
        return
    own = context.get(OPTION_ASSESSMENT_KEY)
    ids = [uuid.UUID(str(own))] if own is not None else listed_assessment_ids(context)
    fail_unfinished(conn, task_id=task_id, ids=ids, reason=STOPPED_RUN_REASON)


def mark_interrupted_best_effort(
    engine: Engine, *, task_id: uuid.UUID, capability_run_id: uuid.UUID
) -> None:
    """Terminally mark a walk whose executor raised outside runner handling.

    Called by the worker that holds the run: when the walk raised outside the
    runner's own handling, and when it took a run whose worker's lease ran out
    (resume off). Best effort: a failure here is logged, and the run is
    taken again once this worker's lease runs out. The write is fenced: a
    worker that no longer holds the run writes nothing.
    """
    try:
        with fencing.fenced_begin(engine) as conn:
            task_lock(conn, task_id)
            updated = conn.execute(
                update(capability_run)
                .where(capability_run.c.task_id == task_id)
                .where(capability_run.c.capability_run_id == capability_run_id)
                .where(capability_run.c.status == "running")
                .values(status="interrupted", ended_at=datetime.now(UTC))
            )
            if updated.rowcount:
                events.append(
                    conn,
                    task_id=task_id,
                    run_id=_latest_attachment(
                        conn, task_id=task_id, capability_run_id=capability_run_id
                    ),
                    event_type="run.interrupted",
                    payload={"capability_run_id": str(capability_run_id)},
                )
                _fail_assessment_rows(conn, task_id=task_id, capability_run_id=capability_run_id)
    except Exception:
        log.exception(
            "continuation.interrupt_mark_failed",
            task_id=str(task_id),
            capability_run_id=str(capability_run_id),
        )


def end_walk_tree(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    root_id: uuid.UUID,
    status: str,
    children: bool = True,
    reason: str | None = None,
) -> list[uuid.UUID]:
    """End a run and every walk under it that has not ended, in the caller's transaction.

    Each walk gets today's terminal event: ``run.interrupted`` for
    ``interrupted``, ``run.finished`` with the status for ``aborted``. The
    assessments a walk owns that are still on their way end ``failed``. Call
    with the task row locked.

    Args:
        conn: A connection inside the caller's transaction.
        task_id: The task.
        root_id: The run.
        status: ``interrupted`` or ``aborted``.
        children: End the walks under the run too; ``False`` ends the run alone.
        reason: Why the run ended, on the run's own event (``resume_limit``:
            its worker was lost too many times), or ``None``.

    Returns:
        The walks this call ended.
    """
    ended: list[uuid.UUID] = []
    under = active_descendants(conn, root_id=root_id) if children else []
    for walk_id in [*under, root_id]:
        changed = conn.execute(
            update(capability_run)
            .where(capability_run.c.task_id == task_id)
            .where(capability_run.c.capability_run_id == walk_id)
            .where(capability_run.c.status.in_(("queued", "running", "paused")))
            .values(status=status, ended_at=datetime.now(UTC))
        ).rowcount
        if not changed:
            continue
        ended.append(walk_id)
        payload: dict[str, Any] = {"capability_run_id": str(walk_id)}
        if status != "interrupted":
            payload["status"] = status
        if reason is not None and walk_id == root_id:
            payload["reason"] = reason
        events.append(
            conn,
            task_id=task_id,
            run_id=_latest_attachment(conn, task_id=task_id, capability_run_id=walk_id),
            event_type="run.interrupted" if status == "interrupted" else "run.finished",
            payload=payload,
        )
        _fail_assessment_rows(conn, task_id=task_id, capability_run_id=walk_id)
    return ended


def abort_paused(
    engine: Engine,
    conn: Connection,
    *,
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    actor: str,
) -> bool:
    """End a paused run as a check-in's abort answer does, in the caller's transaction.

    The abort decision, the plan's state and the ``run.finished`` event are
    those of :func:`answer_check_in` with ``abort``. Call with the task row
    locked.

    Args:
        engine: Database engine (the pause's state is read through it).
        conn: A connection inside the caller's transaction.
        task_id: The task.
        capability_run_id: The paused run.
        actor: Who asked, for the log.

    Returns:
        Whether the run had an open check-in to abort; ``False`` leaves the
        run to the caller.
    """
    found = pending_pause_for_walk(conn, task_id=task_id, capability_run_id=capability_run_id)
    if found is None:
        return False
    pause = _pending_pause(conn, task_id=task_id, check_in_id=found[0])
    state = build(engine, task_id=task_id, capability_run_id=capability_run_id)
    _persist_abort(conn, task_id=task_id, pause=pause, state=state, actor=actor)
    return True


def _pending_pause(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    check_in_id: uuid.UUID,
) -> _Pause:
    """Return the task's latest undecided pause or raise its domain error."""
    rows = events.read(conn, task_id)
    pause_row = next(
        (
            row
            for row in rows
            if row["event_id"] == check_in_id and row["event_type"] == "steering.pause"
        ),
        None,
    )
    if pause_row is None:
        raise LookupError("check-in does not exist")
    payload = pause_row["payload"]
    capability_run_id = _payload_uuid(payload, "capability_run_id")
    if capability_run_id is None or not isinstance(pause_row["run_id"], uuid.UUID):
        raise LookupError("check-in has malformed durable identity")
    pauses = [
        row
        for row in rows
        if row["event_type"] == "steering.pause"
        and _payload_uuid(row["payload"], "capability_run_id") == capability_run_id
    ]
    if not pauses or pauses[-1]["event_id"] != check_in_id:
        raise LookupError("check-in is not the latest pause for this walk")
    if any(
        row["event_type"] == steering_events.STEERING_DECISION
        and row["sequence"] > pause_row["sequence"]
        and _payload_uuid(row["payload"], "capability_run_id") == capability_run_id
        for row in rows
    ):
        raise AlreadyAnsweredError("check-in has already been answered")
    cap_status = conn.execute(
        select(capability_run.c.status)
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == capability_run_id)
    ).scalar_one_or_none()
    if cap_status != "paused":
        raise LookupError("check-in is not parked")
    latest_run_id = conn.execute(
        select(capability_run.c.capability_run_id)
        .where(capability_run.c.task_id == task_id)
        .order_by(capability_run.c.started_at.desc(), capability_run.c.capability_run_id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if latest_run_id != capability_run_id:
        raise LookupError("check-in does not belong to the task's latest walk")
    return _Pause(
        capability_run_id=capability_run_id,
        event_id=check_in_id,
        run_id=pause_row["run_id"],
        sequence=pause_row["sequence"],
        payload=payload,
    )


def pending_pause_for_walk(
    conn: Connection, *, task_id: uuid.UUID, capability_run_id: uuid.UUID
) -> tuple[uuid.UUID, dict[str, Any]] | None:
    """Return one walk's latest still-undecided pause, if it has one.

    :func:`_pending_pause` answers "may this named check-in be answered"; this
    answers "which check-in is this walk waiting on" — what a Task Agent turn
    taken at a pause needs before it can sort the turn. The
    undecided rule is the same one, read off the same durable events.

    Args:
        conn: Open read connection.
        task_id: Task owning the walk.
        capability_run_id: The parked walk.

    Returns:
        ``(check_in_id, pause_payload)``, or ``None`` when the walk has no
        pause or its latest pause already carries a decision.
    """
    rows = events.read(conn, task_id)
    pauses = [
        row
        for row in rows
        if row["event_type"] == "steering.pause"
        and _payload_uuid(row["payload"], "capability_run_id") == capability_run_id
    ]
    if not pauses:
        return None
    pause_row = pauses[-1]
    if any(
        row["event_type"] == steering_events.STEERING_DECISION
        and row["sequence"] > pause_row["sequence"]
        and _payload_uuid(row["payload"], "capability_run_id") == capability_run_id
        for row in rows
    ):
        return None
    payload = pause_row["payload"]
    if not isinstance(payload, dict):
        return None
    return pause_row["event_id"], payload


def _persist_intent(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    pause: _Pause,
    state: Any,
    intent: tuple[str, Any],
    actor: str,
    option_id: str | None = None,
    decision_extra: dict[str, Any] | None = None,
) -> AnswerResult:
    """Persist one validated canonical-menu intent in the caller transaction.

    ``option_id`` is the card option the person chose; it rides on the
    decision so History can name the choice in the card's words.
    """
    kind, value = intent
    chosen = {"option_id": option_id} if option_id is not None else None
    if kind == "abort":
        # The abort chosen from a card option names it too.
        return _persist_abort(
            conn, task_id=task_id, pause=pause, state=state, actor=actor, extra=chosen
        )
    if kind == "continue":
        decision_id = _append_decision(
            conn,
            task_id=task_id,
            pause=pause,
            state=state,
            response="continue",
            action=None,
            extra={**(chosen or {}), **(decision_extra or {})} or None,
        )
        return _request_continuation(
            conn, task_id=task_id, pause=pause, decision_event_id=decision_id, actor=actor
        )
    if kind == "adjust":
        adjustment = cast(Adjust, value)
        plan_row = _current_plan_row(conn, task_id=task_id, state=state)
        apply_adjustment(
            conn,
            task_id=task_id,
            plan_row=plan_row,
            plan=state.plan,
            adjustment=adjustment,
            completed_components=state.completed_components,
        )
        decision_response: Literal["adjust", "mode_change"] = (
            "mode_change" if adjustment.new_mode is not None else "adjust"
        )
        decision_id = _append_decision(
            conn,
            task_id=task_id,
            pause=pause,
            state=state,
            response=decision_response,
            action=runner_module._interpreted_action(adjustment),
            extra=chosen,
        )
        return _request_continuation(
            conn, task_id=task_id, pause=pause, decision_event_id=decision_id, actor=actor
        )
    if kind == "rerun":
        component, raw_delta = cast(tuple[str, dict[str, Any]], value)
        directive = _merged_rerun_directive(state, component, raw_delta)
        plan_row = _current_plan_row(conn, task_id=task_id, state=state)
        apply_replacement_rerun(
            conn,
            task_id=task_id,
            plan_row=plan_row,
            plan=state.plan,
            component=component,
            directive=directive,
        )
        adjustment = Adjust(directive_deltas=raw_delta)
        decision_id = _append_decision(
            conn,
            task_id=task_id,
            pause=pause,
            state=state,
            response="adjust",
            action=runner_module._interpreted_action(adjustment),
            extra=chosen,
            rerun_mode="replacement",
        )
        return _request_continuation(
            conn, task_id=task_id, pause=pause, decision_event_id=decision_id, actor=actor
        )
    if kind == "segment_reentry":
        reentry = cast(ReEnterSegment, value)
        _validate_segment_bounds(state, reentry, pause.payload)
        plan_row = _current_plan_row(conn, task_id=task_id, state=state)
        apply_segment_reentry(
            conn,
            task_id=task_id,
            plan_row=plan_row,
            plan=state.plan,
            segment_start=reentry.segment_start,
            directive_deltas=reentry.directive_deltas,
        )
        decision_id = _append_decision(
            conn,
            task_id=task_id,
            pause=pause,
            state=state,
            response="adjust",
            action=runner_module._reentry_interpreted_action(reentry, pause.payload["component"]),
            extra=chosen,
            rerun_mode="additive",
        )
        return _request_continuation(
            conn, task_id=task_id, pause=pause, decision_event_id=decision_id, actor=actor
        )
    raise AssertionError(f"unknown validated intent {kind!r}")


def _is_baseline_gate(pause_payload: dict[str, Any]) -> bool:
    """Whether a pause is the options-scoping baseline gate.

    Args:
        pause_payload: The durable ``steering.pause`` payload.

    Returns:
        ``True`` when the pause names ``baseline_confirm`` as its steer point.
    """
    return canonical_steer_point(pause_payload.get("steer_point")) == BASELINE_CONFIRM


def _baseline_gate_decision(pause_payload: dict[str, Any], state: Any) -> dict[str, Any]:
    """The record a baseline-gate decision carries beyond the canonical fields.

    Args:
        pause_payload: The durable pause payload (source of the artefact id the
            card actually showed).
        state: Continuation state for the parked walk.

    Returns:
        The plan version the user answered for and the baseline artefact they
        read; ``artefact_id`` is ``None`` when the bundle could not be built.
    """
    bundle = pause_payload.get("bundle")
    artefact_id = bundle.get("artefact_id") if isinstance(bundle, dict) else None
    return {
        "plan_version": state.plan_version,
        "artefact_id": artefact_id if isinstance(artefact_id, str) else None,
    }


def _persist_change_plan(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    pause: _Pause,
    state: Any,
    actor: str,
) -> AnswerResult:
    """End the walk at the baseline gate and leave the plan editable.

    Everything :func:`_persist_abort` does except the one thing that would make
    the plan unreachable: the plan row is **not** flipped to ``abandoned``,
    because "change the plan" is a request to edit it and
    ``_load_editable_plan`` reads only ``approved`` rows. The walk itself is
    over — status ``aborted``, ``run.finished`` with the reason on it, no
    continuation requested — so history shows it ended by the user's choice to
    change the plan rather than by a plain stop.

    Args:
        conn: Open connection whose transaction this joins.
        task_id: Task owning the parked walk.
        pause: The pending gate pause.
        state: Continuation state for the parked walk.
        actor: Authenticated actor recorded in logs.

    Returns:
        The committed answer result; no continuation is requested.
    """
    decision_id = _append_decision(
        conn,
        task_id=task_id,
        pause=pause,
        state=state,
        response="abort",
        action=None,
        extra={
            "action": "change_plan",
            "option_id": "change_plan",
            **_baseline_gate_decision(pause.payload, state),
        },
    )
    conn.execute(
        update(capability_run)
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == pause.capability_run_id)
        .values(status="aborted", ended_at=datetime.now(UTC))
    )
    events.append(
        conn,
        task_id=task_id,
        run_id=pause.run_id,
        event_type="run.finished",
        payload={
            "capability_run_id": str(pause.capability_run_id),
            "status": "aborted",
            "reason": "change_plan",
        },
    )
    log.info("continuation.change_plan", task_id=str(task_id), actor=actor)
    return AnswerResult(pause.capability_run_id, decision_id, False)


def _persist_confirm_plan(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    pause: _Pause,
    state: Any,
    actor: str,
) -> AnswerResult:
    """End the baseline walk at the gate and ask for the longlist (S3).

    "Confirm plan and build longlist" no longer resumes the walk to let it run
    out: it records the decision (``continue``, with the gate's record), ends
    the walk here — ``run.finished`` with the reason on it — and hands the
    caller the follow-on, which opens the **second walk** after this
    transaction commits. The walk's status is what the walk would have ended
    with had it run out: ``succeeded``, or ``degraded`` when a step failed or
    a flag says so (the runner's own end-of-walk rule).

    This path bypasses ``_finish_run``, so it keeps that function's 029
    invariant itself: the Task Agent conversation closes with the walk, in the
    same transaction (P3). The next Task Agent turn opens a fresh lineage
    seeded from the approved plan, as after 044's post-baseline plan change.

    Args:
        conn: Open connection whose transaction this joins.
        task_id: Task owning the parked walk.
        pause: The pending gate pause.
        state: Continuation state for the parked walk.
        actor: Authenticated actor recorded in logs.

    Returns:
        The committed answer result: no continuation, ``follow_on="longlist"``.
    """
    decision_id = _append_decision(
        conn,
        task_id=task_id,
        pause=pause,
        state=state,
        response="continue",
        action=None,
        extra={
            "action": "confirm_plan",
            "option_id": "confirm_plan",
            **_baseline_gate_decision(pause.payload, state),
        },
    )
    status = (
        "degraded"
        if any(outcome.status in {"failed", "skipped"} for outcome in state.step_outcomes)
        or any(flag.get("status") == "degraded" for flag in state.flagged_events)
        else "succeeded"
    )
    ended_at = datetime.now(UTC)
    conn.execute(
        update(capability_run)
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == pause.capability_run_id)
        .values(status=status, ended_at=ended_at)
    )
    events.append(
        conn,
        task_id=task_id,
        run_id=pause.run_id,
        event_type="run.finished",
        payload={
            "capability_run_id": str(pause.capability_run_id),
            "status": status,
            "reason": "confirm_plan",
        },
    )
    close_task_agent_conversation(conn, task_id=task_id, closed_at=ended_at)
    log.info("continuation.confirm_plan", task_id=str(task_id), actor=actor)
    return AnswerResult(pause.capability_run_id, decision_id, False, follow_on=LONGLIST_PURPOSE)


def _persist_abort(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    pause: _Pause,
    state: Any,
    actor: str,
    extra: dict[str, Any] | None = None,
) -> AnswerResult:
    """Record an abort and terminally mark the parked capability run.

    Mirrors the runner's in-process ``_abort_and_record`` semantics:
    the plan flips to ``abandoned`` in the same
    transaction, and a ``run.finished`` event carries the terminal status so
    SSE replay and the live store see the walk end — without it the workspace
    showed an aborted run as still paused forever. ``extra`` is the
    decision's extra record, as for the other decisions: the chosen card
    option's id when the abort came from one.
    """
    decision_id = _append_decision(
        conn,
        task_id=task_id,
        pause=pause,
        state=state,
        response="abort",
        action=None,
        extra=extra,
    )
    if state.plan_row_id is not None:
        conn.execute(
            task_plan.update()
            .where(task_plan.c.plan_id == state.plan_row_id)
            .where(task_plan.c.task_id == task_id)
            .values(status="abandoned")
        )
    conn.execute(
        update(capability_run)
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == pause.capability_run_id)
        .values(status="aborted", ended_at=datetime.now(UTC))
    )
    events.append(
        conn,
        task_id=task_id,
        run_id=pause.run_id,
        event_type="run.finished",
        payload={"capability_run_id": str(pause.capability_run_id), "status": "aborted"},
    )
    log.info("continuation.aborted", task_id=str(task_id), actor=actor)
    return AnswerResult(pause.capability_run_id, decision_id, False)


def _persist_fanout(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    pause: _Pause,
    state: Any,
    fanout: FanOut,
    user_text: str,
    actor: str,
) -> AnswerResult:
    """Persist the in-process fan-out decision shapes in one API transaction."""
    action = fanout.as_interpreted_action()
    current_state = state
    decision_id: uuid.UUID | None = None
    adjustments = fanout.plan_adjustments
    if adjustments:
        adjustment = Adjust(
            directive_deltas={fragment.component: fragment.delta for fragment in adjustments}
        )
        plan_row = _current_plan_row(conn, task_id=task_id, state=current_state)
        amended, plan_id, version = apply_adjustment(
            conn,
            task_id=task_id,
            plan_row=plan_row,
            plan=current_state.plan,
            adjustment=adjustment,
            completed_components=current_state.completed_components,
        )
        decision_id = _append_decision(
            conn,
            task_id=task_id,
            pause=pause,
            state=current_state,
            response="adjust",
            action=action,
            user_text=user_text,
        )
        # The parked walk's intent record picks its chain (and its
        # context too); _with_plan holds no connection,
        # so both are read here.
        purpose, scope_context = intent_record(
            conn, task_id=task_id, walk_id=pause.capability_run_id
        )
        current_state = _with_plan(
            current_state,
            amended,
            plan_id,
            version,
            capability_of_task(conn, task_id),
            purpose=purpose,
            scope_context=scope_context,
        )
    rerun = fanout.rerun
    if rerun is not None:
        if rerun.kind == "replacement_rerun":
            directive = _merged_rerun_directive(current_state, rerun.component, rerun.delta)
            plan_row = _current_plan_row(conn, task_id=task_id, state=current_state)
            apply_replacement_rerun(
                conn,
                task_id=task_id,
                plan_row=plan_row,
                plan=current_state.plan,
                component=rerun.component,
                directive=directive,
            )
            # current_state, not state: after a preceding adjustment fragment the
            # decision must record the post-amendment plan identity or SSE derives
            # the wrong plan.updated version.
            decision_id = _append_decision(
                conn,
                task_id=task_id,
                pause=pause,
                state=current_state,
                response="adjust",
                action=action,
                user_text=user_text,
                rerun_mode="replacement",
            )
        else:
            segment = ReEnterSegment(directive_deltas={rerun.component: rerun.delta})
            _validate_segment_bounds(current_state, segment, pause.payload)
            plan_row = _current_plan_row(conn, task_id=task_id, state=current_state)
            apply_segment_reentry(
                conn,
                task_id=task_id,
                plan_row=plan_row,
                plan=current_state.plan,
                segment_start=segment.segment_start,
                directive_deltas=segment.directive_deltas,
            )
            decision_id = _append_decision(
                conn,
                task_id=task_id,
                pause=pause,
                state=current_state,
                response="adjust",
                action=action,
                user_text=user_text,
                rerun_mode="additive",
            )
    if decision_id is None:
        raise InvalidResponseError("the compiled steering request has no applicable change")
    return _request_continuation(
        conn, task_id=task_id, pause=pause, decision_event_id=decision_id, actor=actor
    )


def _canonical_intent(option: dict[str, Any], *, params: Any) -> tuple[str, Any]:
    """Translate one offered option into a fail-closed runner intent."""
    option_id = _optional_str(option.get("id"))
    if option_id == "abort":
        if params is not None:
            raise InvalidResponseError("abort does not accept parameters")
        return "abort", None
    if option.get("requires_user_input") is True and not isinstance(params, Mapping):
        raise InvalidResponseError("this option requires parameters")
    allowed_rename_params = isinstance(params, Mapping) and set(params) == {"renames"}
    if (
        option.get("requires_user_input") is not True
        and params is not None
        and not allowed_rename_params
    ):
        raise InvalidResponseError("this option does not accept parameters")
    if option_id == "change_mode":
        mode = _optional_str(params.get("new_mode") if isinstance(params, Mapping) else None)
        if mode not in {"frequent", "moderate", "minimal", "unattended"}:
            raise InvalidResponseError("change_mode requires a supported new_mode")
        return "adjust", Adjust(new_mode=mode)
    delta = copy.deepcopy(option.get("delta", {}))
    if not isinstance(delta, dict):
        raise InvalidResponseError("offered option has malformed delta")
    if option.get("requires_user_input") is True:
        supplied = params.get("delta", params) if isinstance(params, Mapping) else None
        if not isinstance(supplied, Mapping) or not supplied:
            raise InvalidResponseError("this option requires a non-empty delta parameter")
        delta = copy.deepcopy(dict(supplied))
    if not delta:
        return "continue", None
    rerun_component = _optional_str(option.get("_rerun_component"))
    segment_allowed = option.get("_segment_reentry_allowed") is True
    if rerun_component is not None:
        matched = runner_module._match_replacement_delta(rerun_component, delta)
        if matched is not None:
            return "rerun", (rerun_component, matched)
    if segment_allowed and set(delta) == {"acquire"}:
        return "segment_reentry", ReEnterSegment(directive_deltas=delta)
    return "adjust", Adjust(
        directive_deltas=delta,
        authored_by="agent" if option.get("authored") is True else None,
    )


def _validate_offered_authored_delta(
    option: dict[str, Any], *, state: Any, pause_payload: dict[str, Any]
) -> None:
    """Revalidate a persisted authored option immediately before application."""
    if option.get("authored") is not True:
        return
    delta = option.get("delta")
    if not isinstance(delta, dict) or len(delta) != 1:
        raise InvalidResponseError("authored option has malformed delta")
    component, local = next(iter(delta.items()))
    if not isinstance(component, str) or not isinstance(local, dict):
        raise InvalidResponseError("authored option has malformed delta")
    try:
        validate_steering_delta(
            local,
            component,
            SteeringValidationCtx(
                backend_scope=state.plan.backend_scope,
                current_components=set(state.chain.components),
                completed_components=set(state.completed_components),
                rerun_surface=RerunSurface(
                    replacement_component=_optional_str(pause_payload.get("rerun_component")),
                    segment_reentry_available=_bool_affordance(
                        pause_payload, "segment_reentry_allowed"
                    ),
                ),
            ),
        )
    except SteeringDeltaInvalid as exc:
        raise InvalidResponseError(f"authored option refused: {exc}") from exc


def _offered_option(
    pause_payload: dict[str, Any], option_id: str, *, allow_floor: bool = True
) -> dict[str, Any]:
    """Return a durable offered option, including its presentation affordances.

    ``continue`` and ``abort`` are the universal floor at every pause (the
    in-process path accepts them regardless of the rendered option list, and
    a generic ``check_in`` pause may carry no explicit options at all) — they
    validate even when absent from the stored list.

    Args:
        pause_payload: The durable ``steering.pause`` payload.
        option_id: The id being answered with.
        allow_floor: Whether the ``continue``/``abort`` floor applies. The
            options-scoping baseline gate passes ``False``: its two options
            are ends, written out, and the floor's generic ``abort`` abandons
            the plan the gate exists to let the user change.
    """
    options = pause_payload.get("options") or []
    if not isinstance(options, list) or not all(isinstance(option, dict) for option in options):
        raise InvalidResponseError("check-in has malformed options")
    option = next((item for item in options if item.get("id") == option_id), None)
    if option is None and allow_floor and option_id in ("continue", "abort"):
        option = {"id": option_id}
    if option is None:
        if not allow_floor:
            raise InvalidResponseError(_GATE_OPTIONS_ONLY)
        raise InvalidResponseError("option was not offered at this check-in")
    selected = dict(option)
    selected["_rerun_component"] = _optional_str(pause_payload.get("rerun_component"))
    selected["_segment_reentry_allowed"] = _bool_affordance(
        pause_payload, "segment_reentry_allowed"
    )
    return selected


def _theme_renames(params: Any, pause_payload: dict[str, Any]) -> list[tuple[str, str]]:
    """Validate P2-only card-local theme-name edits from one option response."""
    if not isinstance(params, Mapping) or "renames" not in params:
        return []
    if canonical_steer_point(pause_payload.get("steer_point")) != "evidence_search_coverage":
        raise InvalidResponseError("rename_theme is only available at evidence_search_coverage")
    raw = params["renames"]
    if not isinstance(raw, list):
        raise InvalidResponseError("rename_theme requires a renames list")
    result: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, Mapping):
            raise InvalidResponseError("each rename must be an object")
        theme_id, name = item.get("theme_id"), item.get("name")
        if not isinstance(theme_id, str) or not isinstance(name, str) or not name.strip():
            raise InvalidResponseError("each rename requires theme_id and a non-empty name")
        # The same bounds every other user-supplied directive text carries
        # (security lane): the name persists into the
        # characterisation payload and renders task-wide.
        if len(name.strip()) > 200 or has_control_character(name):
            raise InvalidResponseError("theme names must be bounded plain text")
        if theme_id in seen:
            raise InvalidResponseError("each theme may be renamed once")
        seen.add(theme_id)
        result.append((theme_id, name.strip()))
    return result


def _apply_theme_renames(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    pause: _Pause,
    state: Any,
    renames: list[tuple[str, str]],
) -> None:
    """Update P2's persisted theme display names and append their audit event."""
    row = (
        conn.execute(
            select(characterisation_result)
            .where(characterisation_result.c.task_id == task_id)
            # pk tie-break: stub runs mint rows inside one clock tick, and the
            # rename target must be deterministic (review 028 m6).
            .order_by(
                characterisation_result.c.created_at.desc(),
                characterisation_result.c.characterisation_id.desc(),
            )
        )
        .mappings()
        .first()
    )
    if row is None or not isinstance(row["themes"], dict):
        raise InvalidResponseError("rename_theme refused: no current theme map exists")
    payload = dict(row["themes"])
    themes = payload.get("themes")
    if not isinstance(themes, list):
        raise InvalidResponseError("rename_theme refused: current theme map is malformed")
    by_id = {item.get("theme_id"): item for item in themes if isinstance(item, dict)}
    for theme_id, name in renames:
        target = by_id.get(theme_id)
        if target is None:
            raise InvalidResponseError("rename_theme refused: theme is not in this evidence base")
        target["name"] = name
    conn.execute(
        update(characterisation_result)
        .where(characterisation_result.c.characterisation_id == row["characterisation_id"])
        .values(themes=payload)
    )
    events.append(
        conn,
        task_id=task_id,
        run_id=pause.run_id,
        event_type="steering.theme_renamed",
        payload={
            "capability_run_id": str(pause.capability_run_id),
            "plan_id": str(state.plan_id),
            "plan_version": state.plan_version,
            "renames": [{"theme_id": theme_id, "name": name} for theme_id, name in renames],
        },
    )


def _append_decision(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    pause: _Pause,
    state: Any,
    response: Literal["continue", "adjust", "abort", "mode_change"],
    action: Any,
    rerun_mode: Literal["replacement", "additive"] | None = None,
    user_text: str | None = None,
    extra: dict[str, Any] | None = None,
) -> uuid.UUID:
    """Use the shared steering payload builder for one durable decision.

    ``extra`` carries the point-specific record a decision needs beyond the
    canonical attribution fields — at the baseline gate, the plan version and
    the baseline artefact the user answered against. An answer is work on the
    task, so it touches the task's modified time.
    """
    touch_task(conn, task_id)
    base = steering_events.base_payload(
        capability_run_id=pause.capability_run_id,
        plan_id=state.plan_id,
        plan_version=state.plan_version,
        boundary=cast(Literal["after_component", "before_component"], pause.payload["boundary"]),
        component=_optional_str(pause.payload.get("component")),
    )
    payload = steering_events.decision_payload(
        base,
        decided_by="user",
        authored_by="user",
        response=response,
        interpreted_action=action,
        confirmed=True,
        user_text=user_text,
        rerun_mode=rerun_mode,
    )
    if extra:
        payload.update(extra)
    return steering_events.emit(
        conn,
        task_id=task_id,
        run_id=pause.run_id,
        event_type=steering_events.STEERING_DECISION,
        payload=payload,
    )


def _request_continuation(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    pause: _Pause,
    decision_event_id: uuid.UUID,
    actor: str,
) -> AnswerResult:
    """Append the request paired to a decision and put the paused run back in the queue.

    The run goes from ``paused`` to ``queued``; its ``queue_payload`` points at
    the decision, so the worker that claims it continues from the pause. The
    request event stays as history. Call with the task row locked.
    """
    requested_event_id = events.append(
        conn,
        task_id=task_id,
        run_id=pause.run_id,
        event_type="continuation.requested",
        payload={
            "capability_run_id": str(pause.capability_run_id),
            "decision_event_id": str(decision_event_id),
            "requested_at": datetime.now(UTC).isoformat(),
        },
    )
    queue_payload = conn.execute(
        select(capability_run.c.queue_payload)
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == pause.capability_run_id)
    ).scalar_one()
    conn.execute(
        update(capability_run)
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == pause.capability_run_id)
        .where(capability_run.c.status == "paused")
        .values(
            status="queued",
            queue_payload={
                # A deploy's hand-back mark belongs to the run's last claim.
                **{k: v for k, v in (queue_payload or {}).items() if k != "resume"},
                "v": QUEUE_PAYLOAD_VERSION,
                "agent": True,
                "continuation": {
                    "requested_event_id": str(requested_event_id),
                    "decision_event_id": str(decision_event_id),
                    "by": actor,
                },
            },
        )
    )
    log.info(
        "continuation.requested",
        task_id=str(task_id),
        capability_run_id=str(pause.capability_run_id),
        actor=actor,
    )
    return AnswerResult(pause.capability_run_id, decision_event_id, True)


def _current_plan_row(conn: Connection, *, task_id: uuid.UUID, state: Any) -> Any:
    """Read the durable plan row currently represented by continuation state.

    Returns the SQLAlchemy row itself — the steering persistence helpers
    (`_plan_row_value`) read it by ATTRIBUTE access, exactly as the in-process
    runner passes it; a dict here 500s the confirm-apply path.
    """
    if state.plan_row_id is None:
        raise LookupError("parked walk has no persisted plan row")
    row = conn.execute(
        select(task_plan)
        .where(task_plan.c.task_id == task_id)
        .where(task_plan.c.plan_id == state.plan_row_id)
    ).one_or_none()
    if row is None:
        raise LookupError("parked walk plan row does not exist")
    return row


def _with_plan(
    state: Any,
    plan: Any,
    plan_id: uuid.UUID,
    version: int,
    capability: str,
    *,
    purpose: str | None = None,
    scope_context: Mapping[str, Any] | None = None,
) -> Any:
    """Return minimal continuation state with the just-persisted plan identity.

    Args:
        state: The continuation state being replaced.
        plan: The freshly persisted plan.
        plan_id: Its row identity.
        version: Its version number.
        capability: The owning task's capability — it decides which chain the
            plan composes to and which lattice its pauses come from.
        purpose: The parked walk's intent-record purpose, read
            by the caller, which holds the connection.
        scope_context: The parked walk's intent-record context,
            read by the caller beside the purpose.
    """
    chain = compose_plan(capability, plan, purpose=purpose, context=scope_context)
    return type(state)(
        capability_run_id=state.capability_run_id,
        capability=capability,
        plan=plan,
        plan_id=plan_id,
        plan_version=version,
        plan_row_id=plan_id,
        chain=chain,
        pause_points=pause_points(plan.steering_mode, chain, lattice_for(capability)),
        pending_overlays=state.pending_overlays,
        remaining_steps=state.remaining_steps,
        step_outcomes=state.step_outcomes,
        flagged_events=state.flagged_events,
        successful_runs=state.successful_runs,
        attempted_runs=state.attempted_runs,
        blocked_discretionary=state.blocked_discretionary,
        completed_components=state.completed_components,
        last_check_in_payload=state.last_check_in_payload,
        most_recent_attempted_run_id=state.most_recent_attempted_run_id,
        session_id=state.session_id,
    )


def _merged_rerun_directive(state: Any, component: str, delta: dict[str, Any]) -> dict[str, Any]:
    """Reuse the runner's component mapping to derive its persisted fine directive."""
    matched = runner_module._match_replacement_delta(component, delta)
    if matched is None:
        raise InvalidResponseError("replacement re-run delta does not target this pause")
    step = next((item for item in state.chain.steps if item.component == component), None)
    if step is None:
        raise InvalidResponseError("replacement re-run component is not in the chain")
    key = runner_module.REPLACEMENT_RERUNS[component].context_key
    base = step.directive_delta.get(key, {})
    supplied = matched[component].get(key)
    if not isinstance(base, dict) or not isinstance(supplied, dict):
        raise InvalidResponseError("replacement re-run directive has malformed context")
    return {key: {**base, **supplied}}


def _validate_segment_bounds(state: Any, response: ReEnterSegment, payload: dict[str, Any]) -> None:
    """Enforce the durable additive affordance and its exact re-walk segment."""
    if not _bool_affordance(payload, "segment_reentry_allowed"):
        raise InvalidResponseError("segment re-entry was not offered at this check-in")
    boundary = _optional_str(payload.get("component"))
    if boundary is None:
        raise InvalidResponseError("segment re-entry pause has no boundary component")
    segment = set(
        runner_module._segment_components(
            state.chain,
            segment_start=response.segment_start,
            boundary_component=boundary,
            completed_components=state.completed_components,
        )
    )
    if any(component not in segment for component in response.directive_deltas):
        raise InvalidResponseError("segment re-entry delta names a component outside the re-walk")


def _claimed_decision(
    conn: Connection, *, task_id: uuid.UUID, capability_run_id: uuid.UUID
) -> dict[str, Any]:
    """Read the decision referenced by the walk's durable claim."""
    rows = events.read(conn, task_id)
    claim = next(
        (
            row
            for row in reversed(rows)
            if row["event_type"] == "continuation.claimed"
            and _payload_uuid(row["payload"], "capability_run_id") == capability_run_id
        ),
        None,
    )
    if claim is None:
        raise LookupError("capability run has no continuation claim")
    decision_id = _payload_uuid(claim["payload"], "decision_event_id")
    decision = next((row for row in rows if row["event_id"] == decision_id), None)
    if decision is None or decision["event_type"] != steering_events.STEERING_DECISION:
        raise LookupError("continuation claim references no steering decision")
    return decision


def _resume_decision(state: Any, decision: dict[str, Any]) -> ResumeDecision:
    """Reconstruct runner continuation instructions from a durable decision."""
    payload = decision["payload"]
    response = payload.get("response")
    rerun_mode = payload.get("rerun_mode")
    action = payload.get("interpreted_action")
    if response == "continue":
        return ResumeDecision(response="continue")
    if rerun_mode == "replacement":
        if not isinstance(action, dict):
            raise LookupError("replacement decision has no interpreted action")
        deltas = action.get("directive_deltas")
        if isinstance(deltas, dict) and len(deltas) == 1:
            component = next(iter(deltas))
            component_delta = deltas.get(component)
        else:
            fragment = _fanout_rerun_fragment(action, "replacement")
            component = fragment.get("component") if fragment is not None else None
            component_delta = fragment.get("delta") if fragment is not None else None
        if not isinstance(component, str) or not isinstance(component_delta, dict):
            raise LookupError("replacement decision has malformed component delta")
        return ResumeDecision(
            response="rerun",
            component=component,
            directive_delta=_merged_rerun_directive(state, component, {component: component_delta}),
        )
    if rerun_mode == "additive":
        if not isinstance(action, dict):
            raise LookupError("segment decision has no interpreted action")
        start = _optional_str(action.get("segment_start"))
        boundary = _optional_str(action.get("boundary"))
        deltas = action.get("directive_deltas")
        if not isinstance(deltas, dict):
            fragment = _fanout_rerun_fragment(action, "additive")
            component = fragment.get("component") if fragment is not None else None
            delta = fragment.get("delta") if fragment is not None else None
            if isinstance(component, str) and isinstance(delta, dict):
                deltas = {component: delta}
                start = "acquire"
                boundary = _optional_str(payload.get("component"))
        if start is None or boundary is None or not isinstance(deltas, dict):
            raise LookupError("segment decision has malformed interpreted action")
        return ResumeDecision(
            response="segment_reentry",
            component=boundary,
            segment_start=start,
            directive_deltas=deltas,
            boundary=cast(Literal["after_component", "before_component"], payload.get("boundary")),
        )
    if response in {"adjust", "mode_change"}:
        return ResumeDecision(response=cast(Literal["adjust", "mode_change"], response))
    raise LookupError("continuation decision cannot resume a parked walk")


def _fanout_rerun_fragment(action: dict[str, Any], mode: str) -> dict[str, Any] | None:
    """Return the one persisted fan-out re-run fragment for a continuation mode."""
    compiled = action.get("compiled")
    if not isinstance(compiled, list):
        return None
    fragment = next(
        (item for item in compiled if isinstance(item, dict) and item.get("rerun_mode") == mode),
        None,
    )
    return fragment if isinstance(fragment, dict) else None


def _latest_attachment(
    conn: Connection, *, task_id: uuid.UUID, capability_run_id: uuid.UUID
) -> uuid.UUID | None:
    """Find the latest non-null run attachment for a capability walk."""
    for row in reversed(events.read(conn, task_id)):
        if _payload_uuid(row["payload"], "capability_run_id") == capability_run_id and isinstance(
            row["run_id"], uuid.UUID
        ):
            return row["run_id"]
    return None


def _field(value: Any, name: str) -> Any:
    """Read one field from a transport model or mapping."""
    if isinstance(value, Mapping):
        return value.get(name)
    return getattr(value, name, None)


def _require_str(value: Any, name: str) -> str:
    """Return a required non-empty response field."""
    field = _field(value, name)
    if not isinstance(field, str) or not field:
        raise InvalidResponseError(f"{name} must be a non-empty string")
    return field


def _optional_str(value: Any) -> str | None:
    """Return a string value or ``None`` without coercion."""
    return value if isinstance(value, str) else None


def _options(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Read an options list fail-closed from a pause payload."""
    options = payload.get("options", [])
    if not isinstance(options, list) or not all(isinstance(option, dict) for option in options):
        raise InvalidResponseError("check-in has malformed options")
    return options


def _bool_affordance(payload: dict[str, Any], name: str) -> bool:
    """Read required boolean affordances fail-closed from a pause payload."""
    value = payload.get(name)
    if not isinstance(value, bool):
        raise InvalidResponseError(f"check-in has no valid {name} affordance")
    return value


def _payload_uuid(payload: Any, name: str) -> uuid.UUID | None:
    """Decode a UUID field from an event payload without coercing malformed data."""
    if not isinstance(payload, dict):
        return None
    value = payload.get(name)
    if isinstance(value, uuid.UUID):
        return value
    if isinstance(value, str):
        try:
            return uuid.UUID(value)
        except ValueError:
            return None
    return None
