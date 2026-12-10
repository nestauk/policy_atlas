"""The three-week follow-up: which output it is about, and when it is due.

Three weeks after an output is completed, the owner of the task is asked "Did
you use this in your work?" (the feedback kind ``use_outcome``). There is no
scheduler and no email: a follow-up is *due* when a read at this moment says
so. The list of due follow-ups and the submit of an answer both use the
functions here, so the two cannot disagree.

The output of a task, and the time when it was completed:

- Evidence search: the report of the latest ``synthesis_result`` (the Result
  tab's rule); ``artefact.created_at``.
- Options scoping: the comparison report with the highest ``generation``;
  ``scoping_report.created_at``.
- Theory of change: the task itself (a theory has no report row); the end of
  the latest check walk that wrote the report.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any, NamedTuple

from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection

from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import (
    artefact,
    capability_run,
    event_log,
    evidence_scope,
    feedback_event,
    follow_up_shown,
    runs,
    scoping_report,
    synthesis_result,
    task,
)
from policy_atlas.runtime.capability_registry import (
    EVIDENCE_SEARCH,
    OPTIONS_SCOPING,
    THEORY_OF_CHANGE,
)
from policy_atlas.runtime.toc_plan import TOC_PURPOSE, TOC_WALK_CHECK, TOC_WALK_KEY


class Output(NamedTuple):
    """The latest completed output of a task.

    Attributes:
        target_type: ``report``, or ``task`` for a theory of change.
        target_id: The report's ``artefact_id``, or the ``task_id``.
        capability_run_id: The walk that wrote the output.
        completed_at: When the output was completed.
    """

    target_type: str
    target_id: str
    capability_run_id: uuid.UUID
    completed_at: datetime


class FollowUp(NamedTuple):
    """One due follow-up of a user.

    Attributes:
        task_id: The task.
        task_name: The name of the task.
        capability: The capability of the task.
        output: The output that the question is about.
        outcome_event_id: The user's active ``use_outcome`` record on the
            output, or ``None`` when the question is not answered.
    """

    task_id: uuid.UUID
    task_name: str
    capability: str
    output: Output
    outcome_event_id: uuid.UUID | None


def toc_report_walk(conn: Connection, task_id: uuid.UUID) -> Any | None:
    """Return the walk that wrote the report of a theory of change.

    This is the latest successful check walk whose ``toc_report`` step
    completed. A check of named links ("Check again", "Find more evidence")
    is also a successful check walk, but it does not rewrite the report and
    has no ``toc_report`` trace, so it is not returned.

    Args:
        conn: Open database connection.
        task_id: The theory-of-change task.

    Returns:
        A row with ``capability_run_id`` and ``ended_at``, or ``None`` when no
        check has written a report.
    """
    wrote_report = exists().where(
        runs.c.capability_run_id == capability_run.c.capability_run_id,
        event_log.c.run_id == runs.c.run_id,
        event_log.c.task_id == runs.c.task_id,
        event_log.c.event_type == "component.completed",
        event_log.c.payload["component"].astext == "toc_report",
    )
    return conn.execute(
        select(capability_run.c.capability_run_id, capability_run.c.ended_at)
        .select_from(
            capability_run.join(
                evidence_scope,
                (evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
                & (evidence_scope.c.task_id == capability_run.c.task_id),
            )
        )
        .where(
            capability_run.c.task_id == task_id,
            capability_run.c.parent_capability_run_id.is_(None),
            capability_run.c.status.in_(("succeeded", "degraded")),
            evidence_scope.c.purpose == TOC_PURPOSE,
            evidence_scope.c.context[TOC_WALK_KEY].astext == TOC_WALK_CHECK,
            wrote_report,
        )
        .order_by(capability_run.c.started_at.desc())
        .limit(1)
    ).first()


def _report_output(row: Any | None) -> Output | None:
    """Build the output from a row of a report query, or ``None`` when it has no report."""
    if row is None or row.artefact_id is None or row.capability_run_id is None:
        return None
    return Output("report", str(row.artefact_id), row.capability_run_id, row.completed_at)


def _search_output(conn: Connection, task_id: uuid.UUID) -> Output | None:
    """Return the latest report of an Evidence search task."""
    return _report_output(
        conn.execute(
            select(
                artefact.c.artefact_id,
                artefact.c.capability_run_id,
                artefact.c.created_at.label("completed_at"),
            )
            .select_from(
                synthesis_result.join(
                    artefact, artefact.c.artefact_id == synthesis_result.c.artefact_id
                )
            )
            .where(synthesis_result.c.task_id == task_id)
            .order_by(
                synthesis_result.c.created_at.desc(), synthesis_result.c.synthesis_result_id.desc()
            )
            .limit(1)
        ).first()
    )


def _scoping_output(conn: Connection, task_id: uuid.UUID) -> Output | None:
    """Return the latest comparison report of an Options scoping task.

    The walk is the walk of the report's artefact, as for a use-intent answer.
    A report row with no artefact is not readable, so it is no output.
    """
    return _report_output(
        conn.execute(
            select(
                artefact.c.artefact_id,
                artefact.c.capability_run_id,
                scoping_report.c.created_at.label("completed_at"),
            )
            .select_from(
                scoping_report.outerjoin(
                    artefact, artefact.c.artefact_id == scoping_report.c.artefact_id
                )
            )
            .where(scoping_report.c.task_id == task_id)
            .order_by(scoping_report.c.generation.desc())
            .limit(1)
        ).first()
    )


def _toc_output(conn: Connection, task_id: uuid.UUID) -> Output | None:
    """Return a theory of change as an output: the task, completed when its report was written."""
    walk = toc_report_walk(conn, task_id)
    if walk is None or walk.ended_at is None:
        return None
    return Output("task", str(task_id), walk.capability_run_id, walk.ended_at)


#: The read of the latest output, for each capability. A new capability has no
#: follow-up until it has a line here.
_LATEST_OUTPUT: dict[str, Callable[[Connection, uuid.UUID], Output | None]] = {
    EVIDENCE_SEARCH: _search_output,
    OPTIONS_SCOPING: _scoping_output,
    THEORY_OF_CHANGE: _toc_output,
}


def latest_output(conn: Connection, capability: str, task_id: uuid.UUID) -> Output | None:
    """Return the latest completed output of a task.

    Args:
        conn: Open database connection.
        capability: The capability of the task.
        task_id: The task.

    Returns:
        The output, or ``None`` when the task has no completed output.
    """
    return _LATEST_OUTPUT[capability](conn, task_id)


def is_due(settings: Settings, completed_at: datetime, at: datetime) -> bool:
    """Say whether the follow-up on an output is due at one moment.

    Due from ``follow_up_delay_days`` after the output was completed, until
    ``follow_up_window_days`` after it. The first moment is included and the
    last is not: with 21 and 60, due at 21 days and not due at 60. An output
    from before the release date is never due.

    Args:
        settings: The application settings (the delay, the window, the release date).
        completed_at: When the output was completed.
        at: The moment to decide for.

    Returns:
        True when the follow-up is due. False with no release date.
    """
    if settings.follow_up_release_date is None:
        return False
    released = datetime.combine(settings.follow_up_release_date, time.min, tzinfo=UTC)
    opens = completed_at + timedelta(days=settings.follow_up_delay_days)
    closes = completed_at + timedelta(days=settings.follow_up_window_days)
    return completed_at >= released and opens <= at < closes


def active_record_id(conn: Connection, user_id: str, kind: str, output: Output) -> uuid.UUID | None:
    """Return the id of a user's active record of one toggle kind on an output.

    Args:
        conn: Open database connection.
        user_id: The user.
        kind: ``use_intent`` or ``use_outcome``.
        output: The output that the record is about.

    Returns:
        The ``feedback_event_id``, or ``None`` when the user has no such record.
    """
    return conn.execute(
        select(feedback_event.c.feedback_event_id).where(
            feedback_event.c.user_id == user_id,
            feedback_event.c.kind == kind,
            feedback_event.c.target_type == output.target_type,
            feedback_event.c.target_id == output.target_id,
            feedback_event.c.retracted_at.is_(None),
        )
    ).scalar_one_or_none()


def follow_ups(
    conn: Connection, settings: Settings, user_id: str, *, task_id: uuid.UUID | None = None
) -> list[FollowUp]:
    """List the follow-ups that are due for a user at this moment.

    A user has a follow-up only on a task that they own and that is not
    archived, and only about the latest output of that task.

    Args:
        conn: Open database connection.
        settings: The application settings.
        user_id: The user.
        task_id: Read one task only. The follow-up of that task is then
            returned while it is due, answered or not, so that the output page
            can let the owner change the answer.

    Returns:
        The due follow-ups, newest output first. With no ``task_id``, an
        answered or dismissed follow-up is left out.
    """
    owned = select(task.c.task_id, task.c.name, task.c.capability).where(
        task.c.owner_user_id == user_id, task.c.status == "active"
    )
    if task_id is not None:
        owned = owned.where(task.c.task_id == task_id)
    at = datetime.now(UTC)
    found = []
    # ponytail: up to three small queries for each task that the user owns. The
    # task quota is 50 a year. Make it one query for each capability if the
    # tasks list gets slow.
    for row in conn.execute(owned).all():
        output = latest_output(conn, row.capability, row.task_id)
        if output is None or not is_due(settings, output.completed_at, at):
            continue
        outcome_event_id = active_record_id(conn, user_id, "use_outcome", output)
        if outcome_event_id is None or task_id is not None:
            found.append(FollowUp(row.task_id, row.name, row.capability, output, outcome_event_id))
    return sorted(found, key=lambda follow_up: follow_up.output.completed_at, reverse=True)


def mark_shown(conn: Connection, user_id: str, output: Output, at: datetime) -> datetime:
    """Store that a follow-up was shown to a user, and return the first time.

    The primary key of ``follow_up_shown`` keeps one row for each user and
    output, so a later show does not change the stored time.

    Args:
        conn: Open database connection. The ``app_user`` row of ``user_id``
            must exist.
        user_id: The user.
        output: The output that the follow-up is about.
        at: The moment of this show.

    Returns:
        When the follow-up was first shown: ``at``, or the stored earlier time.
    """
    key = {"user_id": user_id, "target_type": output.target_type, "target_id": output.target_id}
    conn.execute(insert(follow_up_shown).values(**key, shown_at=at).on_conflict_do_nothing())
    shown_at: datetime = conn.execute(
        select(follow_up_shown.c.shown_at).filter_by(**key)
    ).scalar_one()
    return shown_at
