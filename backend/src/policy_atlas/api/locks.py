"""Task-scoped serialization primitives for API mutations: the one home of task row locks."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.engine import Connection, RowMapping

from policy_atlas.core.schema import task


def task_lock(conn: Connection, task_id: uuid.UUID) -> RowMapping:
    """Lock one task row for the duration of the caller transaction.

    The lock is ``FOR NO KEY UPDATE``: two holders still wait for each other,
    but a walk that writes a row pointing at the task (its foreign-key check
    takes ``FOR KEY SHARE``, as does the event write at commit, see
    ``core.events``) does not wait for the holder.

    Args:
        conn: Open transaction that owns the lock.
        task_id: Task to serialise mutations for.

    Returns:
        The locked task row.

    Raises:
        LookupError: If the task does not exist.
    """
    row = conn.execute(
        select(task).where(task.c.task_id == task_id).with_for_update(key_share=True)
    ).mappings().one_or_none()
    if row is None:
        raise LookupError(f"unknown task id: {task_id}")
    return row


def task_for_update(conn: Connection, task_id: uuid.UUID) -> RowMapping | None:
    """Lock one task row ``FOR UPDATE`` for the caller's transaction and return it.

    Stronger than :func:`task_lock`: a walk's write that points at the task
    waits for the holder too. For the writes that change the row's own key
    facts (its name, its status, its organisation).

    Args:
        conn: Open transaction that owns the lock.
        task_id: The task.

    Returns:
        The locked task row, or ``None`` when there is no such task.
    """
    return (
        conn.execute(select(task).where(task.c.task_id == task_id).with_for_update())
        .mappings()
        .one_or_none()
    )
