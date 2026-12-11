"""Task-scoped serialization primitives for API mutations."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.engine import Connection, RowMapping

from policy_atlas.core.schema import task


def task_lock(conn: Connection, task_id: uuid.UUID) -> RowMapping:
    """Lock one task row for the duration of the caller transaction.

    The lock is ``FOR NO KEY UPDATE``: two holders still wait for each other,
    but a walk that writes a row pointing at the task (its foreign-key check
    takes ``FOR KEY SHARE``) does not wait for the holder. A ``FOR UPDATE``
    here made such a write wait while it held the task's next event number,
    which the holder's own event then waited for: a deadlock.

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
