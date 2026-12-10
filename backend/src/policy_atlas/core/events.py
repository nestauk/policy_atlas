"""Canonical event-log repository — append-only, ordered by (task_id, sequence).

Append-only is enforced at the repository layer: no update/delete code path exists.
Separate from LangGraph execution checkpoints (audit plane ≠ telemetry plane).

# ponytail: app-side max+1 safe under serial single-writer (v3.0 model);
#            DB trigger / REVOKE is the deferred hardening path.
# Cross-task contamination is enforced by the DB composite FK
# event_log(run_id, task_id) → runs(run_id, task_id) when run_id is set.
"""

import functools
import random
import time
import typing
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import Text, cast, event, func, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError, IntegrityError

from policy_atlas.api import analytics
from policy_atlas.core import metrics
from policy_atlas.core.schema import capability_run, event_log, evidence_scope, task

log = structlog.get_logger()

#: How many times one append re-reads the sequence after a collision. Each
#: retry follows a competing writer's commit (the insert waits on the other
#: transaction's uncommitted row, then collides), so the bound is roughly the
#: number of writers one task can have at once. That is a
#: longlist walk, its option searches (up to four at a time, child walks on
#: the same task) and the API: five was too few — measured on the stub
#: longlist walk, a child's ``run.started`` exhausted it.
APPEND_ATTEMPTS = 32
#: The longest random wait, in seconds, before an append reads the sequence
#: again after a collision. Random, so writers that collided do not read and
#: collide again in step.
APPEND_RETRY_WAIT_S = 0.05
#: Times a whole write transaction is tried by :func:`retry_transaction`.
TRANSACTION_ATTEMPTS = 5
#: The longest random wait, in seconds, before the second try of a whole
#: transaction; each later try may wait up to this much longer again.
TRANSACTION_RETRY_WAIT_S = 0.5

#: The Postgres channel every event notice is sent on.
NOTIFY_CHANNEL = "policy_atlas_events"
#: Events that change a run's status. Their notice also names the task's
#: owner, so a stream of that person's runs needs no query to route it.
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

#: The statuses a run can end with: the values of the ``RunsFinished`` metric's outcome.
RUN_OUTCOMES = frozenset({"succeeded", "degraded", "failed", "interrupted", "aborted"})
#: Key in a connection's ``info``: metrics to publish once its transaction commits.
_AFTER_COMMIT = "policy_atlas_after_commit"

_sleep = time.sleep
_notify = False


def configure(*, notify: bool) -> None:
    """Set whether :func:`append` sends a notice with each event.

    Called once when a process starts (``build_runtime``), from the
    ``EVENTS_NOTIFY`` setting. Off by default.

    Args:
        notify: Send a notice (``pg_notify``) on :data:`NOTIFY_CHANNEL` with
            each appended event.
    """
    global _notify
    _notify = notify


def notify_on() -> bool:
    """Whether this process sends notices (see :func:`configure`)."""
    return _notify


def append(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID | None,
    event_type: str,
    payload: dict[str, Any],
) -> uuid.UUID:
    """Append one event to a task's log and return its ID.

    Assigns ``sequence = max+1`` per task with a bounded SAVEPOINT retry on
    collision: since 025 the walk executor and the API's task-locked
    mutations are two unserialized writer families, so concurrent appenders can
    read the same max — the ``(task_id, sequence)`` unique constraint turns
    that into an ``IntegrityError`` we retry, never silent misordering. An
    append that needed retries logs ``event_log.append_retried`` with the count.
    Each retry first waits a short random time (up to
    :data:`APPEND_RETRY_WAIT_S`).

    Args:
        conn: Open database connection.
        task_id: Task the event belongs to; scopes the sequence counter.
        run_id: Run the event belongs to, or ``None`` for a task lifecycle
            audit event.
        event_type: Event name (e.g. ``"run.started"``).
        payload: JSON-serialisable event body.

    Returns:
        The new event's ``event_id``.
    """
    # Two writer families exist per task (the walk executor and
    # API mutations under the task row lock), so the max+1 read can race —
    # retry the insert under a SAVEPOINT so an (task_id, sequence) collision
    # re-reads instead of poisoning the caller's transaction or failing a
    # component commit. Collisions stay hard
    # errors after the bounded retries; misordering remains impossible.
    # A third family is a longlist walk's child walks, which run
    # concurrently on the same task (see ``APPEND_ATTEMPTS``).
    event_id = uuid.uuid4()
    for attempt in range(APPEND_ATTEMPTS):
        current_max = conn.execute(
            select(func.coalesce(func.max(event_log.c.sequence), 0)).where(
                event_log.c.task_id == task_id
            )
        ).scalar_one()
        savepoint = conn.begin_nested()
        try:
            insert = event_log.insert().values(
                event_id=event_id,
                run_id=run_id,
                task_id=task_id,
                sequence=current_max + 1,
                event_type=event_type,
                occurred_at=datetime.now(UTC),
                payload=payload,
            )
            conn.execute(_with_notice(insert, event_type) if _notify else insert)
            savepoint.commit()
            if event_type in ("run.finished", "run.interrupted"):
                _on_run_end(conn, payload)
            if attempt:
                log.info(
                    "event_log.append_retried",
                    retries=attempt,
                    task_id=str(task_id),
                    event_type=event_type,
                )
            return event_id
        except IntegrityError:
            savepoint.rollback()
            if attempt == APPEND_ATTEMPTS - 1:
                raise
            metrics.count("events.number_retries")
            _sleep(random.uniform(0.0, APPEND_RETRY_WAIT_S))
    raise AssertionError("unreachable")  # pragma: no cover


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

    For a log line or a metric that must say only what was stored.

    Args:
        conn: A connection inside the transaction.
        publish: What to call after the commit.
    """
    conn.info.setdefault(_AFTER_COMMIT, []).append(publish)


# shortcut: SQLAlchemy's "commit" event fires just before the database commits, so a
# commit that itself fails would still be counted; no case of that is known.
@event.listens_for(Engine, "commit")
def _publish_after_commit(conn: Connection) -> None:
    for publish in conn.info.pop(_AFTER_COMMIT, ()):
        publish()


@event.listens_for(Engine, "rollback")
def _drop_after_rollback(conn: Connection) -> None:
    conn.info.pop(_AFTER_COMMIT, None)


def _with_notice(insert: Any, event_type: str) -> Any:
    """The insert and its notice as one statement (one round trip to the database).

    The notice carries ids only: the task and the event number, and for a
    run-status event the task owner's user id. Postgres sends it when the
    transaction commits, and never when it rolls back.
    """
    appended = insert.returning(event_log.c.task_id, event_log.c.sequence).cte("appended")
    fields: list[Any] = ["task_id", appended.c.task_id, "sequence", appended.c.sequence]
    if event_type in RUN_STATUS_EVENTS:
        owner = (
            select(task.c.owner_user_id)
            .where(task.c.task_id == appended.c.task_id)
            .scalar_subquery()
        )
        fields += ["user_id", owner]
    notice = cast(func.json_build_object(*fields), Text)
    return select(func.pg_notify(NOTIFY_CHANNEL, notice)).select_from(appended)


def retry_transaction[T](
    write: Callable[[], T],
    *,
    name: str,
    retry: Callable[[DBAPIError], bool] | None = None,
) -> T:
    """Run a whole write transaction, trying it again after a database error.

    For a write that must not be lost to a passing failure, such as the end of
    a run: an event number that stayed taken through every append retry, or a
    dropped connection. ``write`` opens and commits its own transaction, so a
    failed try leaves nothing behind. Each try after the first waits a random
    time that grows with the try number.

    Args:
        write: Opens, writes and commits one transaction.
        name: What is written, for the log line.
        retry: Which database errors are worth another try; ``None`` tries
            every one. An error it refuses is raised at once.

    Returns:
        What ``write`` returned.

    Raises:
        DBAPIError: The last try's database error, after
            :data:`TRANSACTION_ATTEMPTS` tries.
    """
    for attempt in range(1, TRANSACTION_ATTEMPTS + 1):
        try:
            return write()
        except DBAPIError as exc:
            if attempt == TRANSACTION_ATTEMPTS or (retry is not None and not retry(exc)):
                raise
            log.warning(
                "event_log.transaction_retried",
                write=name,
                attempt=attempt,
                error=type(exc).__name__,
            )
            _sleep(random.uniform(0.0, TRANSACTION_RETRY_WAIT_S * attempt))
    raise AssertionError("unreachable")  # pragma: no cover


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
        Event rows as dicts, ordered by ascending sequence.
    """
    query = select(event_log).where(event_log.c.task_id == task_id)
    if event_types is not None:
        query = query.where(event_log.c.event_type.in_(event_types))
    rows = conn.execute(query.order_by(event_log.c.sequence))
    return [dict(row._mapping) for row in rows]


def read_for_run(
    conn: Connection, task_id: uuid.UUID, run_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Return all events for one run within a task, ordered by sequence.

    Args:
        conn: Open database connection.
        task_id: Task whose events to read.
        run_id: Run to scope the read to.

    Returns:
        Event rows as dicts, ordered by ascending sequence.
    """
    rows = conn.execute(
        select(event_log)
        .where(event_log.c.task_id == task_id)
        .where(event_log.c.run_id == run_id)
        .order_by(event_log.c.sequence)
    )
    return [dict(row._mapping) for row in rows]
