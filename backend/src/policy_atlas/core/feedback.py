"""In-app feedback: the event envelope, retraction, and the trace join.

Postgres is the system of record. Every feedback record is one row of
``feedback_event`` with the same envelope columns, whatever its kind. The
Langfuse score that mirrors a record is written by
:func:`policy_atlas.core.tracing.score_feedback` after the row commits.

The functions here take an open connection and do not commit. The caller owns
the transaction, so that a record and its side rows commit together.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, NamedTuple

import structlog
from langfuse import Langfuse
from sqlalchemy import exists, select
from sqlalchemy.engine import Connection

from policy_atlas.core import otel
from policy_atlas.core.schema import FEEDBACK_TOGGLE_KINDS, event_log, feedback_event, runs

log = structlog.get_logger()

#: Where each kind of problem report goes (the brief, element E): errors and
#: stalls to the engineering alert channel, the rest to the eval backlog.
PROBLEM_REPORT_ROUTES: dict[str, str] = {
    "error": "engineering_alert",
    "stalled": "engineering_alert",
    "unusable": "eval_backlog",
    "other": "eval_backlog",
}


class RecordedFeedback(NamedTuple):
    """The result of :func:`record_feedback`.

    Attributes:
        feedback_event_id: The id of the new row.
        trace_id: The Langfuse trace that the new row joins to, if any.
        replaced_id: The id of the active row that the new row replaced (a
            toggle kind only), or ``None``. Its Langfuse score is now stale.
    """

    feedback_event_id: uuid.UUID
    trace_id: str | None
    replaced_id: uuid.UUID | None
    #: The step's observation in the trace (its span id), when the trace has one.
    observation_id: str | None = None


def trace_for(
    conn: Connection,
    *,
    capability_run_id: uuid.UUID,
    component: str | None = None,
    before: datetime | None = None,
) -> tuple[str | None, str | None]:
    """Find the Langfuse trace that a feedback event on a run joins to.

    A user-facing run (``capability_run``) has one component run (``runs`` row)
    for each pipeline step, and each component run has its own trace. The
    step comes from the ``component.started`` event of the component run, not
    from ``runs.component``: rows written before that column existed leave it
    empty, and they still need their trace.

    Args:
        conn: Open database connection.
        capability_run_id: The user-facing run.
        component: The pipeline step that the feedback is about (for example
            ``synthesise``), or ``None`` for the newest component run.
        before: Only runs started at or before this time (a record read later).

    Returns:
        The trace id of the newest matching component run and its step's
        observation id (:func:`step_observation`); ``(None, None)`` when no
        matching run has a stored trace (an old run, or tracing was off).
    """
    query = (
        select(runs.c.trace_id, runs.c.capability_run_id, runs.c.run_id)
        .where(runs.c.capability_run_id == capability_run_id, runs.c.trace_id.is_not(None))
        .order_by(runs.c.started_at.desc())
        .limit(1)
    )
    if before is not None:
        query = query.where(runs.c.started_at <= before)
    if component is not None:
        query = query.where(
            exists().where(
                event_log.c.run_id == runs.c.run_id,
                event_log.c.task_id == runs.c.task_id,
                event_log.c.event_type == "component.started",
                event_log.c.payload["component"].astext == component,
            )
        )
    row = conn.execute(query).first()
    if row is None:
        return None, None
    return row.trace_id, step_observation(row.trace_id, row.capability_run_id, row.run_id)


def trace_id_for(
    conn: Connection, *, capability_run_id: uuid.UUID, component: str | None = None
) -> str | None:
    """The trace id alone of :func:`trace_for`."""
    return trace_for(conn, capability_run_id=capability_run_id, component=component)[0]


def step_observation(trace_id: Any, walk_id: Any, run_id: Any) -> str | None:
    """The observation id of a step try in its walk's trace, or ``None`` for an older trace.

    A walk's trace id is the walk's own id and a step try's span id is made
    from its ``runs.run_id`` (``core.otel``), so the step is found from the
    stored row. A trace stored before that (one trace per step) has no such
    span: then the score goes on the trace, which is the step's own.

    Args:
        trace_id: The stored ``runs.trace_id``.
        walk_id: The row's ``capability_run_id`` (the walk).
        run_id: The row's ``run_id`` (the step try).

    Returns:
        16 hex digits, or ``None``.
    """
    if trace_id is None or walk_id is None or run_id is None:
        return None
    if str(trace_id) != otel.run_trace_id(uuid.UUID(str(walk_id))):
        return None
    return otel.step_span_id(run_id)


def retract_feedback(
    conn: Connection, *, feedback_event_id: uuid.UUID, user_id: str
) -> bool:
    """Retract one feedback record of a user. The row is kept.

    Args:
        conn: Open database connection.
        feedback_event_id: The record to retract.
        user_id: The caller. A user can retract only their own records.

    Returns:
        True when an active record of this user was retracted. False when
        there is no such record (wrong id, another user's record, or the
        record is already retracted).
    """
    retracted = conn.execute(
        feedback_event.update()
        .where(
            feedback_event.c.feedback_event_id == feedback_event_id,
            feedback_event.c.user_id == user_id,
            feedback_event.c.retracted_at.is_(None),
        )
        .values(retracted_at=datetime.now(UTC))
        .returning(feedback_event.c.feedback_event_id)
    ).first()
    return retracted is not None


def record_feedback(
    conn: Connection,
    *,
    user_id: str,
    surface: str,
    kind: str,
    target_type: str,
    target_id: str | None,
    payload: dict[str, Any],
    capability_run_id: uuid.UUID | None = None,
    component: str | None = None,
    trace_id: str | None = None,
    pa_version: str | None = None,
    observation_id: str | None = None,
) -> RecordedFeedback:
    """Insert one feedback record with the full envelope.

    For a toggle kind, a user has at most one active record per target. A new
    submit retracts the active record first and then inserts the new one, so
    the history of changes is kept. The unique partial index
    ``uq_feedback_event_active_toggle`` is the guard against two submits at the
    same time: the second one raises ``IntegrityError``.

    Args:
        conn: Open database connection. The ``app_user`` row of ``user_id``
            must exist.
        user_id: The token ``sub`` of the person who gives the feedback.
        surface: Where in the UI the feedback was given.
        kind: The feedback kind.
        target_type: The type of artefact that the feedback is about.
        target_id: The id of that artefact, or ``None`` for a problem report
            with no run.
        payload: The kind-specific fields, already validated by the caller.
        capability_run_id: The user-facing run, or ``None`` when there is none.
        component: The pipeline step whose trace this kind joins to. See
            :func:`trace_id_for`.
        trace_id: The trace, when the caller knows it (a chat answer's trace
            is in its own payload, with no run). Then no trace is looked up.
        pa_version: The version of the running application, if known.
        observation_id: The step's observation in ``trace_id``, when the
            caller knows the trace and its step.

    Returns:
        The ids that the caller needs to mirror the record to Langfuse.
    """
    replaced_id = None
    if kind in FEEDBACK_TOGGLE_KINDS:
        replaced_id = conn.execute(
            feedback_event.update()
            .where(
                feedback_event.c.user_id == user_id,
                feedback_event.c.target_type == target_type,
                feedback_event.c.target_id == target_id,
                feedback_event.c.kind == kind,
                feedback_event.c.retracted_at.is_(None),
            )
            .values(retracted_at=datetime.now(UTC))
            .returning(feedback_event.c.feedback_event_id)
        ).scalar_one_or_none()

    if trace_id is None and capability_run_id is not None:
        trace_id, observation_id = trace_for(
            conn, capability_run_id=capability_run_id, component=component
        )
    feedback_event_id = uuid.uuid4()
    conn.execute(
        feedback_event.insert().values(
            feedback_event_id=feedback_event_id,
            user_id=user_id,
            capability_run_id=capability_run_id,
            trace_id=trace_id,
            surface=surface,
            kind=kind,
            target_type=target_type,
            target_id=target_id,
            payload=payload,
            pa_version=pa_version,
            created_at=datetime.now(UTC),
        )
    )
    return RecordedFeedback(feedback_event_id, trace_id, replaced_id, observation_id)


def route_problem_report(
    client: Langfuse | None,
    *,
    feedback_event_id: uuid.UUID,
    problem_kind: str,
    trace_id: str | None,
) -> tuple[str, str | None]:
    """Send one problem report to its destination.

    This function is the one seam for routing. The destinations are stubs: the
    repository has no alert channel (no Slack, SNS or Sentry) and no eval
    backlog. Each destination is a structured log line, which CloudWatch
    keeps. To add a real channel, replace the log call for that destination.
    The email copy of a report is separate: the feedback route sends it.

    Args:
        client: Langfuse client, or ``None`` when tracing is off.
        feedback_event_id: The ``feedback_event`` row of the report.
        problem_kind: ``error``, ``stalled``, ``unusable`` or ``other``.
        trace_id: The Langfuse trace of the run, if it has one.

    Returns:
        The destination name, and the direct link to the trace for an
        engineering alert when the run has a trace.
    """
    destination = PROBLEM_REPORT_ROUTES[problem_kind]
    trace_url = None
    if destination == "engineering_alert" and client is not None and trace_id is not None:
        try:
            trace_url = client.get_trace_url(trace_id=trace_id)
        except Exception as exc:  # noqa: BLE001 - the link is a convenience, not the record
            log.warning("feedback.trace_url_failed", error=type(exc).__name__)
    log.warning(
        f"feedback.problem_report.{destination}",
        feedback_event_id=str(feedback_event_id),
        problem_kind=problem_kind,
        trace_id=trace_id,
        trace_url=trace_url,
    )
    return destination, trace_url
