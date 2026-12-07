"""Document handles: the short names analysts and writers give documents.

A handle is ``D`` followed by the first eight hex digits of the document's
``task_source_snapshot_id``, upper case (``D3F9A2C1``). It is computed from the
row's own id, so it never changes for the life of the task, needs no stored
column, and is resolved back by a prefix match on that id within the task.

A rank by creation order (``D001``, ``D002`` ...) is not stable here: walks of
one task add documents at the same time (option searches, assessments), each
stamping its rows when its transaction starts, so a row committed later can
carry an earlier time and shift every rank after it. A wrong citation would
then point at another document without any error.

Two documents of one task share a handle with a chance of about one in
4,000 for a task of 1,500 documents; :func:`resolve_handle` then returns
``None`` for it rather than guess.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Collection

from sqlalchemy import String, cast, select
from sqlalchemy.engine import Connection

from policy_atlas.core.schema import task_source_snapshot

_HEX_DIGITS = 8
_HANDLE = re.compile(rf"^D([0-9A-F]{{{_HEX_DIGITS}}})$", re.IGNORECASE)


def document_handle(task_source_snapshot_id: uuid.UUID) -> str:
    """Return the handle of one of a task's documents.

    Args:
        task_source_snapshot_id: The task's document row.

    Returns:
        ``D`` and eight upper-case hex digits.
    """
    return "D" + task_source_snapshot_id.hex[:_HEX_DIGITS].upper()


def resolve_handle(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    handle: str,
    held: Collection[uuid.UUID] | None = None,
) -> uuid.UUID | None:
    """Return the task's document a handle names.

    Args:
        conn: Open connection.
        task_id: The task; a document of another task is never returned.
        handle: The handle, in any case, with or without surrounding spaces.
        held: When given, only these document rows can be named.

    Returns:
        The ``task_source_snapshot_id``, or ``None`` when the handle is malformed,
        names no document of the task (or none in ``held``), or names two.
    """
    match = _HANDLE.match(handle.strip())
    if match is None:
        return None
    tss = task_source_snapshot
    query = (
        select(tss.c.task_source_snapshot_id)
        .where(tss.c.task_id == task_id)
        .where(cast(tss.c.task_source_snapshot_id, String).like(match.group(1).lower() + "%"))
        .limit(2)
    )
    if held is not None:
        query = query.where(tss.c.task_source_snapshot_id.in_(list(held)))
    found = conn.execute(query).scalars().all()
    return found[0] if len(found) == 1 else None
