"""Every advisory lock the product takes, and the order they are taken in.

An advisory lock is a lock Postgres keeps on a number the code chooses, not on
a row: two transactions that ask for the same number take turns. A
``_xact_`` lock is released when its transaction ends; a session lock (the Task
Agent turn's) when it is unlocked or its connection closes.

Each key below is made from a name and an id, so two kinds of lock never share
a number unless two hashes collide, which costs a needless wait and nothing
else. The keys made with ``hashtext`` are 32-bit; ``hashtextextended`` and
the memo key are 64-bit; the event lock uses the two-number form, which never
meets a one-number key.

Lock order. A transaction that takes more than one takes them in this order,
so no two transactions wait for each other in a circle (a deadlock):

1. the worker's claim lock (:func:`claim`), alone in its transaction;
2. a person's run limit (:func:`runs_of`);
3. a person's chat turns (:func:`chat_user`), then the task's chat turns
   (:func:`chat_task`);
4. a task's acquire (:func:`acquire`), then the memo keys of a step's writes
   (:func:`memo`), in sorted order;
5. the task's event numbers (:func:`event_lock`), last of all, at commit
   (:mod:`policy_atlas.core.events`).

The Task Agent turn lock (:func:`turn`) is a session lock held for the whole
turn, outside any transaction; the feature defaults lock (:func:`feature_defaults`)
and the operations sweep's tick lock (:data:`SWEEP_TICK`) are each taken alone.
"""

from __future__ import annotations

import hashlib
import uuid

from sqlalchemy import func, select
from sqlalchemy.engine import Connection
from sqlalchemy.sql.elements import ColumnElement

#: The worker's claim: one claim at a time across the deployment.
CLAIM = 74_001
#: The first half of the two-number lock on a task's event numbers.
EVENT_CLASS = 0x6576
#: The operations sweep's tick: one tick at a time. Outside the 32-bit range of
#: the ``hashtext`` keys.
SWEEP_TICK = 0x5357454550


def take(conn: Connection, key: int | ColumnElement[int]) -> None:
    """Take one transaction-scoped advisory lock; it is released when the transaction ends.

    Args:
        conn: A connection inside a transaction.
        key: A key from this module.
    """
    conn.execute(select(func.pg_advisory_xact_lock(key)))


def runs_of(owner_user_id: str) -> ColumnElement[int]:
    """The lock on a person's run limit: their runs are counted one start at a time."""
    return func.hashtext(f"runs:{owner_user_id}")


def chat_user(user_id: str) -> ColumnElement[int]:
    """The lock on a person's chat turns: their pending turns are counted one at a time."""
    return func.hashtext(f"chat_user:{user_id}")


def chat_task(task_id: uuid.UUID) -> ColumnElement[int]:
    """The lock on a task's chat turns: its pending turns are counted one at a time."""
    return func.hashtext(f"chat:{task_id}")


def turn(task_id: uuid.UUID) -> ColumnElement[int]:
    """The session lock that lets one Task Agent turn of a task run at a time."""
    return func.hashtextextended(f"task_agent_turn:{task_id}", 0)


def acquire(task_id: uuid.UUID) -> ColumnElement[int]:
    """The lock that lets one acquire of a task store its sources at a time."""
    return func.hashtextextended(f"acquire:{task_id}", 0)


def memo(task_id: uuid.UUID, snapshot_id: uuid.UUID | None, fingerprint: str) -> int:
    """The lock on one stored extraction memo key (``uq_ser_memo``), a signed 64-bit number."""
    digest = hashlib.sha256(f"ser_memo:{task_id}:{snapshot_id}:{fingerprint}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def event_lock(task_id: uuid.UUID) -> int:
    """The second half of a task's event-number lock (the first is :data:`EVENT_CLASS`).

    Two tasks can share it: their event writes then take turns, which is safe.

    Args:
        task_id: The task.

    Returns:
        A 32-bit signed integer taken from the task id.
    """
    return int.from_bytes(task_id.bytes[:4], "big", signed=True)


def feature_defaults() -> ColumnElement[int]:
    """The lock that lets one write to the feature defaults run at a time."""
    return func.hashtext("feature_default")
