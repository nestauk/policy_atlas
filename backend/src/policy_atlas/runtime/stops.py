"""The stop flag: ``capability_run.stop_reason`` tells a walk to stop.

There is one flag, with a reason. ``cancel`` means a person cancelled the run
(or stopped a Theory of change check), or a parent walk stopped its child.
``deploy`` means a deploy is stopping the processes. A cancel wins: it is
written over a deploy stop, never the other way round.

A walk reads the flag before each step and at each look of a join (a join
ends at once). A worker reads it when it claims a run.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core import run_status
from policy_atlas.core.schema import capability_run

#: A person cancelled the run, or a parent stopped its child walk.
CANCEL = "cancel"
#: A deploy is stopping the processes.
DEPLOY = "deploy"
#: The event a person's cancel of a running run writes: the run still runs to
#: its step end, but every open view of the task re-reads it at once (the task
#: stream sends it as a bare ``task.updated``). Not a status event, and no
#: read model shows it.
STOP_REQUESTED_EVENT = "run.stop_requested"


class WalkStopped(Exception):  # noqa: N818 - named for what happened
    """A walk saw its stop flag; it ends here.

    Args:
        reason: ``cancel`` or ``deploy``.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def reason(engine: Engine, *, capability_run_id: uuid.UUID) -> str | None:
    """Read a walk's stop flag now.

    Args:
        engine: Database engine.
        capability_run_id: The walk.

    Returns:
        ``cancel``, ``deploy`` or ``None``.
    """
    with engine.connect() as conn:
        return conn.execute(
            select(capability_run.c.stop_reason).where(
                capability_run.c.capability_run_id == capability_run_id
            )
        ).scalar_one_or_none()


def run_handed_back(engine: Engine) -> bool:
    """Whether the run this thread works for is being given back by its worker.

    A child walk asks this before each step and at each look of a join: when
    its run has the ``deploy`` flag, has gone back to the queue, or is held by
    another worker now, the child leaves without ending its row, and the
    worker that takes the run next takes the child as it finds it. With no
    fence set (a walk not run by a worker) the answer is ``False``.

    Args:
        engine: Database engine.

    Returns:
        Whether the child should leave now.
    """
    from policy_atlas.runtime import fencing

    held = fencing.current()
    if held is None:
        return False
    with engine.connect() as conn:
        row = conn.execute(
            select(
                capability_run.c.status,
                capability_run.c.stop_reason,
                capability_run.c.claimed_by,
                capability_run.c.fence,
            ).where(capability_run.c.capability_run_id == held.root_id)
        ).one_or_none()
    return row is not None and _handed_back(row, held)


def _handed_back(row: Any, held: Any) -> bool:
    """Whether the run's row says its worker is giving it back (see :func:`run_handed_back`)."""
    return bool(
        row.stop_reason == DEPLOY
        or row.status == "queued"
        or row.claimed_by != held.worker_id
        or row.fence != held.number
    )


def join_look(conn: Connection, *, capability_run_id: uuid.UUID) -> str | None:
    """Why a walk waiting on its children must stop now, in one read.

    Reads the walk's row and its run's row together: the walk's own stop flag
    (:func:`reason`), else ``deploy`` when its run is being given back
    (:func:`run_handed_back`).

    Args:
        conn: Open database connection.
        capability_run_id: The waiting walk.

    Returns:
        ``cancel``, ``deploy`` or ``None``.
    """
    from policy_atlas.runtime import fencing

    held = fencing.current()
    wanted = {capability_run_id} | ({held.root_id} if held is not None else set())
    rows = {
        row.capability_run_id: row
        for row in conn.execute(
            select(
                capability_run.c.capability_run_id,
                capability_run.c.status,
                capability_run.c.stop_reason,
                capability_run.c.claimed_by,
                capability_run.c.fence,
            ).where(capability_run.c.capability_run_id.in_(wanted))
        )
    }
    walk = rows.get(capability_run_id)
    if walk is not None and walk.stop_reason is not None:
        return str(walk.stop_reason)
    root = rows.get(held.root_id) if held is not None else None
    if root is not None and _handed_back(root, held):
        return DEPLOY
    return None


def flag_held_runs(conn: Connection, *, worker_id: uuid.UUID) -> int:
    """Set ``deploy`` on the running runs a worker holds; a cancel keeps its flag.

    Args:
        conn: A connection inside the caller's transaction.
        worker_id: The worker.

    Returns:
        How many runs got the flag.
    """
    return conn.execute(
        text(
            "UPDATE capability_run SET stop_reason = 'deploy' "
            "WHERE claimed_by = :me AND parent_capability_run_id IS NULL "
            "AND status = 'running' AND stop_reason IS NULL"
        ),
        {"me": worker_id},
    ).rowcount


#: A run and every walk under it, at any depth.
_TREE = """
    WITH RECURSIVE tree AS (
        SELECT capability_run_id FROM capability_run WHERE capability_run_id = :root
        UNION ALL
        SELECT c.capability_run_id FROM capability_run c
        JOIN tree ON c.parent_capability_run_id = tree.capability_run_id
    )
"""


def cancel_tree(conn: Connection, *, root_id: uuid.UUID) -> None:
    """Set ``cancel`` on a run and on every walk under it that has not ended.

    Call with the task row locked; the update locks each run row it changes.

    Args:
        conn: A connection inside the caller's transaction.
        root_id: The run (or a walk whose children are stopped with it).
    """
    conn.execute(
        text(
            _TREE
            + f"""
            UPDATE capability_run r SET stop_reason = 'cancel'
            FROM tree WHERE r.capability_run_id = tree.capability_run_id
              AND r.status IN {run_status.sql_list(run_status.ACTIVE)}
            """
        ),
        {"root": root_id},
    )


def active_descendants(conn: Connection, *, root_id: uuid.UUID) -> list[uuid.UUID]:
    """The walks under a run, at any depth, that have not ended.

    Args:
        conn: Open database connection.
        root_id: The run.

    Returns:
        Their ids.
    """
    return list(
        conn.execute(
            text(
                _TREE
                + f"""
                SELECT r.capability_run_id FROM capability_run r JOIN tree USING (capability_run_id)
                WHERE r.capability_run_id <> :root
                  AND r.status IN {run_status.sql_list(run_status.ACTIVE)}
                """
            ),
            {"root": root_id},
        ).scalars()
    )
