"""The task event log: every event of a task, numbered 1, 2, 3, ... in the order they were stored.

Nothing is ever updated or deleted here: the log only grows.

How an event is written:

- **Buffered.** :func:`append` does not write the event at once. It keeps it in a
  list on the database connection (the "buffer") and returns the event's id.
  The event belongs to the open transaction: if the transaction is rolled back,
  or the savepoint (a nested part of a transaction) it was appended in is rolled
  back, the event is dropped with everything else.
- **Flushed at commit.** When the transaction commits, one listener writes the
  buffered events just before the database's COMMIT (the "flush"). For each task
  it first waits for the task row and the attempt rows the events point at to be
  free of conflicting writers, then takes the task's **advisory lock** (a lock
  Postgres keeps on a number we choose, here one per task, not on a row; it is
  released when the transaction ends), reads the task's highest event number,
  and writes the events with the next numbers. Because the number is the last
  lock a transaction takes, a transaction holding it never waits for anything
  else, so the number can never be part of a deadlock (two transactions each
  waiting for the other). The numbers of a task are gap-free and follow commit
  order.
- **Published after commit.** What :func:`on_commit` registered (log lines,
  metrics) runs after the COMMIT has succeeded, from the same listener; a
  failed flush or commit publishes nothing.

Reading: :func:`read` and :func:`read_for_run` also return the connection's own
buffered events (their ``sequence`` is ``None`` until the flush), so a step
that appends and then reads sees what it appended. :func:`flush` writes the
buffer early, for code that must see the rows in ``event_log`` before commit.

Events of one run must belong to that run's task: the database refuses
otherwise (a foreign key from ``event_log(run_id, task_id)`` to ``runs``), and
the refusal now comes at commit.
"""

import contextlib
import functools
import json
import typing
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import event, func, select, text
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api import analytics
from policy_atlas.core import metrics
from policy_atlas.core.schema import capability_run, event_log, evidence_scope, task

log = structlog.get_logger()

#: The Postgres channel every event notice is sent on.
NOTIFY_CHANNEL = "policy_atlas_events"
#: Events that change a run's status. The notice of a parentless run's one
#: also names the task's owner, so a stream of that person's runs needs no
#: query to route it.
RUN_STATUS_EVENTS = frozenset(
    {
        "run.queued",
        "run.opened",
        "run.parked",
        "run.interrupted",
        "run.finished",
        "continuation.claimed",
    }
)
#: Status events that can give a worker work or free a place for a waiting
#: run: their notice says ``"wake": true``, which wakes the workers.
WAKE_EVENTS = frozenset({"run.queued", "run.interrupted", "run.finished"})

#: The statuses a run can end with: the values of the ``RunsFinished`` metric's outcome.
RUN_OUTCOMES = frozenset({"succeeded", "degraded", "failed", "interrupted", "aborted"})
#: The first half of the two-number advisory lock that guards a task's event
#: numbers (the second half is :func:`event_lock_key`). The two-number form
#: never meets the one-number advisory locks used elsewhere.
EVENT_LOCK_CLASS = 0x6576
#: Keys in a connection's ``info``: the buffered events, the callbacks to run
#: after commit, and one (events, callbacks) length pair per open savepoint.
_PENDING = "policy_atlas_events_pending"
_AFTER_COMMIT = "policy_atlas_after_commit"
_MARKS = "policy_atlas_events_marks"

_notify = False


def configure(*, notify: bool) -> None:
    """Set whether a flush sends a notice with each event.

    Called once when a process starts (``build_runtime``), from the
    ``EVENTS_NOTIFY`` setting. Off by default.

    Args:
        notify: Send a notice (``pg_notify``) on :data:`NOTIFY_CHANNEL` with
            each written event.
    """
    global _notify
    _notify = notify


def notify_on() -> bool:
    """Whether this process sends notices (see :func:`configure`)."""
    return _notify


def event_lock_key(task_id: uuid.UUID) -> int:
    """The second half of a task's event-number advisory lock.

    Two tasks can share a key: their flushes then take turns, which is safe.

    Args:
        task_id: The task.

    Returns:
        A 32-bit signed integer taken from the task id.
    """
    return int.from_bytes(task_id.bytes[:4], "big", signed=True)


def append(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID | None,
    event_type: str,
    payload: dict[str, Any],
) -> uuid.UUID:
    """Add one event to the connection's transaction and return its ID.

    The event is written, and numbered, when the transaction commits (see the
    module docstring); it is dropped if the transaction or the savepoint it was
    appended in rolls back.

    Args:
        conn: A connection; a transaction is begun if none is open.
        task_id: Task the event belongs to; scopes the event number.
        run_id: Run the event belongs to, or ``None`` for a task lifecycle
            audit event.
        event_type: Event name (e.g. ``"run.started"``).
        payload: JSON-serialisable event body.

    Returns:
        The new event's ``event_id``.

    Raises:
        RuntimeError: If the connection is in AUTOCOMMIT mode (each statement
            its own transaction): there is no commit to write the event at.
    """
    if getattr(conn.connection.driver_connection, "autocommit", False):
        raise RuntimeError(
            f"events.append({event_type!r}) on an AUTOCOMMIT connection: an event is"
            " written when its transaction commits, so it needs a transaction"
        )
    if not conn.in_transaction():
        conn.begin()
    event_id = uuid.uuid4()
    conn.info.setdefault(_PENDING, []).append(
        {
            "event_id": event_id,
            "run_id": run_id,
            "task_id": task_id,
            "sequence": None,
            "event_type": event_type,
            "occurred_at": datetime.now(UTC),
            "payload": payload,
        }
    )
    if event_type in ("run.finished", "run.interrupted"):
        _on_run_end(conn, payload)
    return event_id


def _on_run_end(conn: Connection, payload: dict[str, Any]) -> None:
    """Log, count and report to analytics a parentless run's end, once the end commits.

    Every path that ends a run writes ``run.finished`` or ``run.interrupted``
    in the transaction that sets its end status, so this is the one place
    that sees them all. A walk under another run is neither logged nor
    counted. The line names the run, its task, who started it (the opaque
    user id of the sign-in token, never a name), the capability and where the
    run was started. The product analytics event (``run_completed`` or
    ``run_failed``) goes to the task's owner.
    """
    row = conn.execute(
        select(
            capability_run.c.status,
            capability_run.c.parent_capability_run_id,
            capability_run.c.task_id,
            capability_run.c.capability,
            capability_run.c.started_by,
            capability_run.c.start_surface,
            task.c.owner_user_id,
            evidence_scope.c.purpose,
        )
        .select_from(
            capability_run.join(task, task.c.task_id == capability_run.c.task_id).outerjoin(
                evidence_scope,
                (evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
                & (evidence_scope.c.task_id == capability_run.c.task_id),
            )
        )
        .where(capability_run.c.capability_run_id == payload.get("capability_run_id"))
    ).one_or_none()
    if row is None or row.parent_capability_run_id is not None or row.status not in RUN_OUTCOMES:
        return
    on_commit(
        conn,
        functools.partial(
            log.info,
            "run.ended",
            capability_run_id=str(payload["capability_run_id"]),
            task_id=str(row.task_id),
            user_id=row.started_by,
            capability=row.capability,
            entry_point=row.start_surface,
            outcome=row.status,
        ),
    )
    on_commit(
        conn,
        functools.partial(
            metrics.count, "RunsFinished", outcome=typing.cast("metrics.Outcome", row.status)
        ),
    )
    # The chat verb *add*'s option search has no parent but is not a run the
    # user started: it ends inside the longlist the user is watching.
    if row.purpose != "targeted":
        on_commit(
            conn,
            functools.partial(
                analytics.capture_run_finished,
                owner_user_id=row.owner_user_id,
                task_id=row.task_id,
                status=row.status,
            ),
        )


def on_commit(conn: Connection, publish: Callable[[], object]) -> None:
    """Call ``publish`` once the connection's transaction commits; never if it rolls back.

    For a log line or a metric that must say only what was stored. A callback
    registered inside a savepoint that is rolled back is dropped with it.

    Args:
        conn: A connection inside the transaction.
        publish: What to call after the commit.
    """
    conn.info.setdefault(_AFTER_COMMIT, []).append(publish)


def flush(conn: Connection) -> None:
    """Write the connection's buffered events now, inside its open transaction.

    The commit does this anyway; call it only where rows must be in
    ``event_log`` before the commit. The numbers it gives are final.

    Args:
        conn: A connection inside the transaction, not inside a savepoint
            (a rollback of the savepoint would drop events appended before it).

    Raises:
        RuntimeError: If called inside a savepoint.
    """
    if conn.in_nested_transaction():
        raise RuntimeError("events.flush inside a savepoint")
    _write(conn, conn.info.pop(_PENDING, None) or [])


def _write(conn: Connection, pending: list[dict[str, Any]]) -> None:
    """Lock, number and insert ``pending``, one block per task (see the module docstring)."""
    if not pending:
        return
    by_task: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for row in pending:
        by_task.setdefault(row["task_id"], []).append(row)
    tasks = sorted(by_task, key=str)
    # 1. Wait for the rows the inserts' foreign keys will check, before any number.
    owners: dict[uuid.UUID, str | None] = {}
    for task_id in tasks:
        owners[task_id] = conn.execute(
            select(task.c.owner_user_id)
            .where(task.c.task_id == task_id)
            .with_for_update(read=True, key_share=True)
        ).scalar_one_or_none()
        run_ids = sorted({str(r["run_id"]) for r in by_task[task_id] if r["run_id"] is not None})
        if run_ids:
            conn.execute(
                text(
                    "SELECT 1 FROM runs WHERE task_id = :t AND run_id = ANY(CAST(:r AS uuid[]))"
                    " ORDER BY run_id FOR KEY SHARE"
                ),
                {"t": task_id, "r": run_ids},
            )
    # Which runs of the status events have no parent: only theirs name the owner.
    status_runs = {
        run_id
        for r in pending
        if r["event_type"] in RUN_STATUS_EVENTS
        and (run_id := _run_of(r["payload"])) is not None
    }
    parentless: set[uuid.UUID] = set()
    if _notify and status_runs:
        parentless = set(
            conn.execute(
                select(capability_run.c.capability_run_id)
                .where(capability_run.c.capability_run_id.in_(sorted(status_runs, key=str)))
                .where(capability_run.c.parent_capability_run_id.is_(None))
            ).scalars()
        )
    # 2. The numbers: one advisory lock per task, in key order, last.
    for key in sorted({event_lock_key(task_id) for task_id in tasks}):
        conn.execute(
            text("SELECT pg_advisory_xact_lock(:c, :k)"), {"c": EVENT_LOCK_CLASS, "k": key}
        )
    # 3. Number, stamp and insert; the notices go out when Postgres commits.
    occurred_at = datetime.now(UTC)
    notices: list[str] = []
    for task_id in tasks:
        current = conn.execute(
            select(func.coalesce(func.max(event_log.c.sequence), 0)).where(
                event_log.c.task_id == task_id
            )
        ).scalar_one()
        rows = by_task[task_id]
        for offset, row in enumerate(rows, start=1):
            row["sequence"] = current + offset
            row["occurred_at"] = occurred_at
            notice: dict[str, Any] = {"task_id": str(task_id), "sequence": row["sequence"]}
            if row["event_type"] in RUN_STATUS_EVENTS:
                if _run_of(row["payload"]) in parentless:
                    notice["user_id"] = owners[task_id]
                if row["event_type"] in WAKE_EVENTS:
                    notice["wake"] = True
            notices.append(json.dumps(notice))
        conn.execute(event_log.insert().values(rows))
    if _notify:
        conn.execute(
            text(
                "SELECT pg_notify(:c, n)"
                " FROM unnest(CAST(:ns AS text[])) WITH ORDINALITY AS t(n, i) ORDER BY i"
            ),
            {"c": NOTIFY_CHANNEL, "ns": notices},
        )


def _run_of(payload: Any) -> uuid.UUID | None:
    """The run a status event's payload names, or ``None``."""
    try:
        return uuid.UUID(str(payload["capability_run_id"]))
    except (KeyError, TypeError, ValueError):
        return None


# SQLAlchemy Core has no event after the database's COMMIT: its "commit" event
# fires inside the transaction, just before it (see Connection._commit_impl in
# SQLAlchemy 2.0), and listener order is not something to rely on. So this one
# listener does both halves in order: write the events, COMMIT itself when there
# is something to publish, then publish. SQLAlchemy's own COMMIT that follows
# finds no open transaction and does nothing.
@event.listens_for(Engine, "commit")
def _flush_then_publish(conn: Connection) -> None:
    pending = conn.info.pop(_PENDING, None)
    publish = conn.info.pop(_AFTER_COMMIT, None)
    conn.info.pop(_MARKS, None)
    try:
        _write(conn, pending or [])
    except BaseException:
        # After a failed "commit" event SQLAlchemy neither rolls back nor lets
        # the pool reset the connection: end the aborted transaction here.
        with contextlib.suppress(Exception):
            conn.connection.driver_connection.rollback()  # type: ignore[union-attr]
        raise
    if not publish:
        return
    conn.exec_driver_sql("COMMIT")
    for each in publish:
        each()


@event.listens_for(Engine, "begin")
@event.listens_for(Engine, "rollback")
def _drop_buffer(conn: Connection) -> None:
    # On begin too: a commit whose flush raised fires no "rollback" event.
    for key in (_PENDING, _AFTER_COMMIT, _MARKS):
        conn.info.pop(key, None)


@event.listens_for(Engine, "savepoint")
def _mark(conn: Connection, _name: Any) -> None:
    conn.info.setdefault(_MARKS, []).append(
        (len(conn.info.get(_PENDING, ())), len(conn.info.get(_AFTER_COMMIT, ())))
    )


@event.listens_for(Engine, "rollback_savepoint")
def _drop_to_mark(conn: Connection, _name: Any, _context: Any) -> None:
    marks = conn.info.get(_MARKS)
    if not marks:
        return
    events_at, callbacks_at = marks.pop()
    del conn.info.get(_PENDING, [])[events_at:]
    del conn.info.get(_AFTER_COMMIT, [])[callbacks_at:]


@event.listens_for(Engine, "release_savepoint")
def _keep_to_mark(conn: Connection, _name: Any, _context: Any) -> None:
    marks = conn.info.get(_MARKS)
    if marks:
        marks.pop()


def unwritten(
    conn: Connection, task_id: uuid.UUID, event_types: Sequence[str] | None = None
) -> list[dict[str, Any]]:
    """The connection's buffered events of a task, not yet written, in append order.

    For a reader that queries ``event_log`` itself and must also count what its
    own transaction appended (:func:`read` already includes them).

    Args:
        conn: A connection inside the transaction.
        task_id: The task.
        event_types: When given, only these ``event_type`` values.

    Returns:
        Event rows as dicts, ``sequence`` ``None``.
    """
    return [
        dict(row)
        for row in conn.info.get(_PENDING, ())
        if row["task_id"] == task_id and (event_types is None or row["event_type"] in event_types)
    ]


def read(
    conn: Connection,
    task_id: uuid.UUID,
    event_types: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Return events for a task ordered by sequence (not occurred_at).

    Args:
        conn: Open database connection.
        task_id: Task whose events to read.
        event_types: When given, restrict the read to these ``event_type``
            values (pushed into the SQL ``WHERE``, not a post-filter) —
            callers that only ever want a fixed vocabulary avoid a full
            task-history scan. ``None`` (default) reads every event,
            unchanged from prior behaviour.

    Returns:
        Event rows as dicts, ordered by ascending sequence, then the
        connection's own buffered events of the task (``sequence`` ``None``).
    """
    query = select(event_log).where(event_log.c.task_id == task_id)
    if event_types is not None:
        query = query.where(event_log.c.event_type.in_(event_types))
    rows = conn.execute(query.order_by(event_log.c.sequence))
    return [dict(row._mapping) for row in rows] + unwritten(conn, task_id, event_types)


def read_for_run(
    conn: Connection, task_id: uuid.UUID, run_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Return all events for one run within a task, ordered by sequence.

    Args:
        conn: Open database connection.
        task_id: Task whose events to read.
        run_id: Run to scope the read to.

    Returns:
        Event rows as dicts, ordered by ascending sequence, then the
        connection's own buffered events of the run (``sequence`` ``None``).
    """
    rows = conn.execute(
        select(event_log)
        .where(event_log.c.task_id == task_id)
        .where(event_log.c.run_id == run_id)
        .order_by(event_log.c.sequence)
    )
    return [dict(row._mapping) for row in rows] + [
        row for row in unwritten(conn, task_id) if row["run_id"] == run_id
    ]
