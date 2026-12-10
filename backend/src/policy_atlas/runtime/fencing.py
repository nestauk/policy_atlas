"""Fencing: a worker's writes for a run land only while it still holds the run.

A worker that takes a run raises the run's fencing number (``fence``) and
writes its own id in ``claimed_by``. Every write transaction the walk makes
ends with one check on the run's row (the root of the walk tree): the row must
still name this worker and this number. If another worker has taken the run
since, the check finds no row, the transaction rolls back and
:class:`FenceLost` stops the walk on this worker.

The worker sets the fence for the thread that runs the walk
(:func:`holding`); code that writes for a walk opens its transaction with
:func:`fenced_begin` or :func:`fenced_write`. With no fence set (a test, the
command line, a walk not run by a worker) they behave like ``engine.begin()``.
"""

from __future__ import annotations

import contextvars
import random
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import structlog
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError, OperationalError

from policy_atlas.core import events

log = structlog.get_logger()

#: How long a write the run cannot do without (a step's end, the run's end)
#: keeps trying while the database cannot be reached. Set from
#: ``STEP_END_WRITE_WAIT_SECONDS`` when the process starts.
_write_wait_s = 900.0
#: The longest pause between two tries while the database cannot be reached.
CONNECTION_RETRY_WAIT_S = 5.0
_sleep = time.sleep
_clock = time.monotonic


class FenceLost(BaseException):  # noqa: N818 - named for what happened
    """Another worker holds the run now: this worker stops it and writes nothing more.

    A ``BaseException``, like ``SystemExit``: the walk's own error handling
    catches ``Exception`` to record a failed step, and a run that is no longer
    this worker's must not record anything.
    """


@dataclass(frozen=True)
class Fence:
    """What a worker holds: the run (the root of the walk tree), its id and the number.

    Attributes:
        root_id: The parentless run's ``capability_run_id``.
        worker_id: The worker that claimed it.
        number: The fencing number the claim wrote.
    """

    root_id: uuid.UUID
    worker_id: uuid.UUID
    number: int


_current: contextvars.ContextVar[Fence | None] = contextvars.ContextVar(
    "policy_atlas_fence", default=None
)


def configure(*, write_wait_s: float) -> None:
    """Set how long a step-end write waits for the database (``STEP_END_WRITE_WAIT_SECONDS``)."""
    global _write_wait_s
    _write_wait_s = write_wait_s


def current() -> Fence | None:
    """The fence of the run this thread works for, or ``None``."""
    return _current.get()


@contextmanager
def holding(fence: Fence) -> Iterator[None]:
    """Mark this thread (and threads started with its context) as working for ``fence``."""
    token = _current.set(fence)
    try:
        yield
    finally:
        _current.reset(token)


def check(conn: Connection, fence: Fence | None = None) -> None:
    """Check, inside the caller's transaction, that the worker still holds the run.

    Locks the run's row ``FOR SHARE`` until the transaction ends, so no claim
    can take the run between this check and the commit.

    Args:
        conn: A connection inside the write transaction; call this last.
        fence: The fence to check; ``None`` takes this thread's, and with none
            set nothing is checked.

    Raises:
        FenceLost: The run's row names another worker or a newer number.
    """
    fence = fence if fence is not None else current()
    if fence is None:
        return
    held = conn.execute(
        text(
            "SELECT 1 FROM capability_run WHERE capability_run_id = :root "
            "AND claimed_by = :me AND fence = :number FOR SHARE"
        ),
        {"root": fence.root_id, "me": fence.worker_id, "number": fence.number},
    ).first()
    if held is None:
        log.warning(
            "run.fence_lost",
            capability_run_id=str(fence.root_id),
            worker_id=str(fence.worker_id),
            fence=fence.number,
        )
        raise FenceLost(str(fence.root_id))


@contextmanager
def fenced_begin(engine: Engine) -> Iterator[Connection]:
    """Open a write transaction for a walk whose last statement is the fence check.

    The one way a walk opens a transaction that writes its own rows or appends
    its events. A lost fence rolls the whole transaction back.

    Args:
        engine: The database engine.

    Yields:
        The connection, inside the transaction.

    Raises:
        FenceLost: Another worker holds the run.
    """
    with engine.begin() as conn:
        yield conn
        check(conn)


def connection_lost(exc: BaseException) -> bool:
    """Whether a database error means the database could not be reached."""
    return isinstance(exc, OperationalError) or (
        isinstance(exc, DBAPIError) and exc.connection_invalidated
    )


def fenced_write[T](engine: Engine, write: Callable[[Connection], T], *, name: str) -> T:
    """Run one fenced write transaction that must not be lost to a passing failure.

    While the database cannot be reached the write waits and tries again,
    for up to ``STEP_END_WRITE_WAIT_SECONDS``; then it raises and the step
    fails in the normal way. Other database errors are tried as
    :func:`policy_atlas.core.events.retry_transaction` tries them.

    Args:
        engine: The database engine.
        write: Writes inside the transaction (the fence check follows it).
        name: What is written, for the log line.

    Returns:
        What ``write`` returned.

    Raises:
        FenceLost: Another worker holds the run.
        DBAPIError: The database still failed after the wait or the tries.
    """

    def attempt() -> T:
        with fenced_begin(engine) as conn:
            return write(conn)

    return wait_while_unreachable(attempt, name=name)


def wait_while_unreachable[T](write: Callable[[], T], *, name: str) -> T:
    """Run a whole write transaction; wait and try again while the database is out of reach.

    ``write`` opens and commits its own transaction. While the database cannot
    be reached it is tried again for up to ``STEP_END_WRITE_WAIT_SECONDS``;
    other database errors are tried as
    :func:`policy_atlas.core.events.retry_transaction` tries them.

    Args:
        write: Opens, writes and commits one transaction.
        name: What is written, for the log line.

    Returns:
        What ``write`` returned.

    Raises:
        DBAPIError: The database still failed after the wait or the tries.
    """
    started = _clock()
    while True:
        try:
            return events.retry_transaction(write, name=name, retry=_not_unreachable)
        except DBAPIError as exc:
            if not connection_lost(exc) or _clock() - started >= _write_wait_s:
                raise
            log.warning("run.write_waiting", write=name, error=type(exc).__name__)
            _sleep(random.uniform(0.5, CONNECTION_RETRY_WAIT_S))


def _not_unreachable(exc: DBAPIError) -> bool:
    """Leave a lost connection to :func:`fenced_write`'s own wait."""
    return not connection_lost(exc)
