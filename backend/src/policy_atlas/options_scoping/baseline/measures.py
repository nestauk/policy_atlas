"""The user's corrections to the measures ledger, while the baseline check-in is open.

While the baseline walk is parked at its check-in and the check-in is not yet
answered, the user can add a measure, change one (any field of
:data:`CORRECTABLE_FIELDS`) or remove one. Each change is stored as the
user's: an added row has origin ``user``; a changed or removed row keeps its
origin and stores the values before its first change in ``changed_from``; a
removed row is kept with ``removed`` set. After the check-in is answered the
list is read-only, so no later status or page can go stale.

The caller holds the task's row lock (``api/locks.py``) before it asks
:func:`check_in_open`, so the answer cannot change under the write.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core import events
from policy_atlas.core.schema import baseline_measure, capability_run
from policy_atlas.options_scoping.baseline.ledger import parse_date
from policy_atlas.options_scoping.baseline.short_form import stored_baseline
from policy_atlas.runtime import steering_events
from policy_atlas.runtime.scoping_plan import BASELINE_CONFIRM
from policy_atlas.runtime.task_plan import canonical_steer_point

#: The stored fields a user may correct.
CORRECTABLE_FIELDS: tuple[str, ...] = (
    "name",
    "what_it_does",
    "responsible_body",
    "applies_in",
    "tier",
    "state",
    "events",
)


class CheckInNotOpen(Exception):
    """The baseline check-in is not open, so the list of measures is read-only."""


class MeasureNotFound(LookupError):
    """No measure of the task's current baseline has this id."""


def check_in_open(conn: Connection, task_id: uuid.UUID) -> uuid.UUID | None:
    """Return the baseline walk when its check-in is open, else ``None``.

    Open means: the walk that wrote the task's latest baseline is the task's
    latest walk, it is parked (``paused``), its latest pause is the baseline
    check-in, and no decision follows that pause.

    Args:
        conn: Open connection, holding the task's row lock for a write.
        task_id: The scoping task.

    Returns:
        The baseline walk's id, or ``None``.
    """
    baseline = stored_baseline(conn, task_id)
    if baseline is None:
        return None
    latest = conn.execute(
        select(capability_run.c.capability_run_id, capability_run.c.status)
        .where(capability_run.c.task_id == task_id)
        .order_by(capability_run.c.started_at.desc(), capability_run.c.capability_run_id.desc())
        .limit(1)
    ).one_or_none()
    if latest is None or latest.capability_run_id != baseline.walk_id or latest.status != "paused":
        return None
    walk = str(baseline.walk_id)
    rows = [
        row
        for row in events.read(
            conn,
            task_id,
            event_types=[steering_events.STEERING_PAUSE, steering_events.STEERING_DECISION],
        )
        if isinstance(row["payload"], Mapping) and row["payload"].get("capability_run_id") == walk
    ]
    pauses = [row for row in rows if row["event_type"] == steering_events.STEERING_PAUSE]
    if not pauses:
        return None
    pause = pauses[-1]
    if canonical_steer_point(pause["payload"].get("steer_point")) != BASELINE_CONFIRM:
        return None
    if any(
        row["event_type"] == steering_events.STEERING_DECISION
        and row["sequence"] > pause["sequence"]
        for row in rows
    ):
        return None
    return baseline.walk_id


def _checked(values: Mapping[str, Any]) -> dict[str, Any]:
    """The correctable fields given; every event date must name a real day, month or year."""
    changes = {field: values[field] for field in CORRECTABLE_FIELDS if field in values}
    for event in changes.get("events") or []:
        if parse_date(str(event.get("date"))) is None:
            raise ValueError(f"not a date: {event.get('date')!r}")
    return changes


def _open_walk(conn: Connection, task_id: uuid.UUID) -> uuid.UUID:
    walk = check_in_open(conn, task_id)
    if walk is None:
        raise CheckInNotOpen("the baseline check-in is not open")
    return walk


def _row(conn: Connection, task_id: uuid.UUID, walk: uuid.UUID, measure_id: uuid.UUID) -> Any:
    row = conn.execute(
        select(baseline_measure)
        .where(baseline_measure.c.task_id == task_id)
        .where(baseline_measure.c.capability_run_id == walk)
        .where(baseline_measure.c.baseline_measure_id == measure_id)
    ).one_or_none()
    if row is None:
        raise MeasureNotFound(str(measure_id))
    return row


def _before(row: Any) -> dict[str, Any] | None:
    """The values to keep in ``changed_from``: the first change only, of a model row."""
    if row.changed_from is not None:
        return dict(row.changed_from)
    if row.origin != "model":
        return None
    return {
        **{field: getattr(row, field) for field in CORRECTABLE_FIELDS},
        "removed": row.removed,
    }


def add_measure(conn: Connection, *, task_id: uuid.UUID, values: Mapping[str, Any]) -> uuid.UUID:
    """Add a measure as the user's, after every stored one.

    Args:
        conn: Open transaction holding the task's row lock.
        task_id: The scoping task.
        values: The measure's fields (``name`` and any of :data:`CORRECTABLE_FIELDS`),
            already validated.

    Returns:
        The new measure's id.

    Raises:
        CheckInNotOpen: If the baseline check-in is not open.
        ValueError: If an event's date names no real day, month or year.
    """
    changes = _checked(values)
    walk = _open_walk(conn, task_id)
    now = datetime.now(UTC)
    measure_id = uuid.uuid4()
    conn.execute(
        baseline_measure.insert().values(
            baseline_measure_id=measure_id,
            task_id=task_id,
            capability_run_id=walk,
            events=[],
            sources=[],
            origin="user",
            removed=False,
            created_at=now,
            updated_at=now,
            **changes,
        )
    )
    return measure_id


def change_measure(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    measure_id: uuid.UUID,
    values: Mapping[str, Any],
) -> None:
    """Change a stored measure as the user's correction.

    Args:
        conn: Open transaction holding the task's row lock.
        task_id: The scoping task.
        measure_id: The measure.
        values: The fields to replace (keys of :data:`CORRECTABLE_FIELDS`),
            already validated.

    Raises:
        CheckInNotOpen: If the baseline check-in is not open.
        MeasureNotFound: If the measure is not one of the current baseline's.
        ValueError: If an event's date names no real day, month or year.
    """
    changes = _checked(values)
    walk = _open_walk(conn, task_id)
    row = _row(conn, task_id, walk, measure_id)
    if not changes:
        return
    conn.execute(
        baseline_measure.update()
        .where(baseline_measure.c.baseline_measure_id == measure_id)
        .values(**changes, changed_from=_before(row), updated_at=datetime.now(UTC))
    )


def remove_measure(conn: Connection, *, task_id: uuid.UUID, measure_id: uuid.UUID) -> None:
    """Mark a measure removed; the row is kept.

    Args:
        conn: Open transaction holding the task's row lock.
        task_id: The scoping task.
        measure_id: The measure.

    Raises:
        CheckInNotOpen: If the baseline check-in is not open.
        MeasureNotFound: If the measure is not one of the current baseline's.
    """
    walk = _open_walk(conn, task_id)
    row = _row(conn, task_id, walk, measure_id)
    if row.removed:
        return
    conn.execute(
        baseline_measure.update()
        .where(baseline_measure.c.baseline_measure_id == measure_id)
        .values(removed=True, changed_from=_before(row), updated_at=datetime.now(UTC))
    )
