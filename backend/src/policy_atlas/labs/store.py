"""Read and write Labs objects (table ``labs_object``), with one audit event per change.

Every create and update appends ``labs.<kind>.<verb>`` to the task's event log
(``core/events.py``) with ``{"object_id", "actor": {"user_id", "agent"}}``, so the
History tab shows who did what. An update names the revision it was made against;
a newer row refuses it (compare-and-apply), and every object built on the changed
one is marked stale.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, select, update
from sqlalchemy.engine import Connection

from policy_atlas.core import events
from policy_atlas.core.schema import labs_object


class LabsError(Exception):
    """A Labs refusal the caller can act on; the API turns it into the error envelope.

    Args:
        status: HTTP status (404, 409 or 422).
        code: Machine-readable error code.
        message: What happened and what to do, in plain words.
    """

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _of_task(task_id: uuid.UUID | None) -> ColumnElement[bool]:
    """Rows of this task, or the task-less rows (a person's own chats) for ``None``.

    Task-less rows carry no grade of their own: the caller checks that the person
    made the row (``created_by_user_id``) before acting on it.
    """
    if task_id is None:
        return labs_object.c.task_id.is_(None)
    return labs_object.c.task_id == task_id


def _new_id(kind: str) -> str:
    """A short unguessable id prefixed by the kind's initials, e.g. ``vm_3f9a0c1b2d4e``."""
    prefix = "".join(word[0] for word in kind.split("_") if word) or "x"
    return f"{prefix}_{secrets.token_hex(6)}"


def _event(
    conn: Connection,
    row: dict[str, Any],
    verb: str,
    *,
    user_id: str,
    agent: str | None,
    extra: dict[str, Any] | None = None,
) -> None:
    if row["task_id"] is None:  # the event log is per task; a task-less row has none
        return
    events.append(
        conn,
        task_id=row["task_id"],
        run_id=None,
        event_type=f"labs.{row['kind']}.{verb}",
        payload={
            "object_id": row["id"],
            "title": row["title"],
            "actor": {"user_id": user_id, "agent": agent},
            **(extra or {}),
        },
    )


def create(
    conn: Connection,
    *,
    task_id: uuid.UUID | None,
    kind: str,
    user_id: str,
    agent: str | None = None,
    payload: dict[str, Any] | None = None,
    title: str | None = None,
    status: str | None = None,
    parent_id: str | None = None,
    depends_on: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Insert one object and record ``labs.<kind>.created``.

    Args:
        conn: Open connection inside the caller's transaction.
        task_id: The task the object belongs to, or ``None`` for a person's own chat.
        kind: Free-text kind, e.g. ``value_model`` or ``proposal``.
        user_id: The person acting (or the person an agent acts for).
        agent: The agent acting, or ``None`` for the person.
        payload: The object's content.
        title: A short label.
        status: An optional status word.
        parent_id: The object this one hangs off, if any.
        depends_on: ``{"kind", "id", "revision"}`` entries it was built from.

    Returns:
        The stored row as a dict.
    """
    now = datetime.now(UTC)
    row = (
        conn.execute(
            labs_object.insert()
            .values(
                id=_new_id(kind),
                task_id=task_id,
                kind=kind,
                parent_id=parent_id,
                status=status,
                title=title,
                payload=payload or {},
                created_by_user_id=user_id,
                created_by_agent=agent,
                depends_on=depends_on or [],
                created_at=now,
                updated_at=now,
            )
            .returning(labs_object)
        )
        .mappings()
        .one()
    )
    out = dict(row)
    _event(conn, out, "created", user_id=user_id, agent=agent)
    return out


def get(conn: Connection, task_id: uuid.UUID | None, object_id: str) -> dict[str, Any]:
    """Return one object of this task.

    Raises:
        LabsError: 404 when the task holds no such object.
    """
    row = (
        conn.execute(
            select(labs_object).where(_of_task(task_id), labs_object.c.id == object_id)
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise LabsError(404, "labs_not_found", f"No Labs object {object_id!r} on this task.")
    return dict(row)


def list_objects(
    conn: Connection,
    task_id: uuid.UUID | None,
    kind: str | None = None,
    *,
    status: str | None = None,
    parent_id: str | None = None,
) -> list[dict[str, Any]]:
    """Return a task's objects, newest first, optionally narrowed.

    Args:
        conn: Open connection.
        task_id: The task.
        kind: Only this kind, when given.
        status: Only this status, when given.
        parent_id: Only children of this object, when given.

    Returns:
        Rows as dicts.
    """
    query = select(labs_object).where(_of_task(task_id))
    if kind is not None:
        query = query.where(labs_object.c.kind == kind)
    if status is not None:
        query = query.where(labs_object.c.status == status)
    if parent_id is not None:
        query = query.where(labs_object.c.parent_id == parent_id)
    rows = conn.execute(query.order_by(labs_object.c.created_at.desc(), labs_object.c.id))
    return [dict(row) for row in rows.mappings()]


def update_object(
    conn: Connection,
    task_id: uuid.UUID | None,
    object_id: str,
    *,
    user_id: str,
    agent: str | None = None,
    expected_revision: int | None = None,
    verb: str = "updated",
    **values: Any,
) -> dict[str, Any]:
    """Change columns of one object, bump its revision and mark its dependants stale.

    Args:
        conn: Open connection inside the caller's transaction.
        task_id: The task.
        object_id: The object to change.
        user_id: The person acting.
        agent: The agent acting, or ``None``.
        expected_revision: The revision the caller read; ``None`` skips the
            check (for system writes such as a run finishing).
        verb: The event's last word, e.g. ``updated`` or ``accepted``.
        **values: Columns to set (``payload``, ``status``, ``title``, ``stale``…).

    Returns:
        The updated row.

    Raises:
        LabsError: 404 when absent; 409 ``labs_stale_revision`` when the row
            moved on since ``expected_revision``.
    """
    query = (
        update(labs_object)
        .where(_of_task(task_id), labs_object.c.id == object_id)
        .values(**values, revision=labs_object.c.revision + 1, updated_at=datetime.now(UTC))
        .returning(labs_object)
    )
    if expected_revision is not None:
        query = query.where(labs_object.c.revision == expected_revision)
    row = conn.execute(query).mappings().one_or_none()
    if row is None:
        current = get(conn, task_id, object_id)  # raises 404 when absent
        raise LabsError(
            409,
            "labs_stale_revision",
            f"{object_id} is at revision {current['revision']}, not {expected_revision}; "
            "read it again and retry.",
        )
    out = dict(row)
    _event(conn, out, verb, user_id=user_id, agent=agent)
    mark_stale_dependants(conn, task_id, object_id, user_id=user_id, agent=agent)
    return out


def mark_stale_dependants(
    conn: Connection,
    task_id: uuid.UUID | None,
    object_id: str,
    *,
    user_id: str,
    agent: str | None = None,
) -> list[str]:
    """Flag every object built (directly or not) on ``object_id`` as stale.

    Nothing re-runs: the person decides what to redo.

    Returns:
        The ids newly marked stale.
    """
    marked: list[str] = []
    frontier = [object_id]
    while frontier:
        parent = frontier.pop()
        rows = (
            conn.execute(
                update(labs_object)
                .where(
                    _of_task(task_id),
                    labs_object.c.stale.is_(False),
                    labs_object.c.depends_on.contains([{"id": parent}]),
                )
                .values(stale=True, updated_at=datetime.now(UTC))
                .returning(labs_object)
            )
            .mappings()
            .all()
        )
        for row in rows:
            out = dict(row)
            _event(conn, out, "stale", user_id=user_id, agent=agent, extra={"because": parent})
            marked.append(out["id"])
            frontier.append(out["id"])
    return marked
