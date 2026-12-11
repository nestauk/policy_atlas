"""Fencing: a worker's writes for a run land only while it still holds the run.

A worker that takes a run raises the run's fencing number (``fence``) and
writes its own id in ``claimed_by``. Every write transaction the walk makes
ends with one check on the run's row (the root of the walk tree): the row must
still name this worker and this number. If another worker has taken the run
since, the check finds no row, the transaction rolls back and
:class:`FenceLost` stops the walk on this worker.

The worker sets the fence for the thread that runs the walk
(:func:`holding`); code that writes for a walk opens its transaction with
:func:`fenced_write` (or, for a write it may lose, :func:`fenced_begin`).
With no fence set (a test, the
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
from typing import Literal

import structlog
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError, OperationalError

log = structlog.get_logger()

#: How long a walk's write keeps trying while the database cannot be reached. Set from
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

    Tried once: for a write the walk can do without (a timing or progress
    event). A write the walk needs goes through :func:`fenced_write`. A lost
    fence rolls the whole transaction back.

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


#: SQLSTATEs of a transaction the database ended to break a conflict between
#: two writers: a deadlock (40P01) or a serialisation failure (40001).
_CONFLICT_STATES = frozenset({"40P01", "40001"})
#: SQLSTATE of a statement that waited for a lock longer than ``lock_timeout``.
_LOCK_TIMEOUT_STATE = "55P03"
#: SQLSTATEs that say the server is out of reach for now: shutting down
#: (57P01, 57P02), starting or in recovery (57P03), out of connections
#: (53300), or it closed a session left idle in a transaction (25P03).
#: Every connection error (class 08) counts too.
_UNREACHABLE_STATES = frozenset({"57P01", "57P02", "57P03", "53300", "25P03"})

#: Tries of a write that loses a conflict (it runs again almost at once).
CONFLICT_TRIES = 5
#: Tries of a write whose statement waited ``lock_timeout`` (60 s for a walk) for a lock.
LOCK_TIMEOUT_TRIES = 3
#: The longest random pause, in seconds, before the second try after a
#: conflict or a lock time-out; each later try may wait this much longer again.
CONFLICT_RETRY_WAIT_S = 0.2

#: What a database error means for a write that can be run again:
#: ``conflict`` (another writer won: try again at once), ``lock_timeout`` (a
#: lock was held too long: try again a few times), ``unreachable`` (wait for
#: the database, then try again) or ``other`` (a fault: raise).
ErrorKind = Literal["conflict", "lock_timeout", "unreachable", "other"]
_TRIES: dict[ErrorKind, int] = {"conflict": CONFLICT_TRIES, "lock_timeout": LOCK_TIMEOUT_TRIES}


def classify(exc: BaseException) -> ErrorKind:
    """Sort a database error into what a write that can be run again should do about it.

    Postgres names most errors with a five-character code (SQLSTATE); this
    reads that code first. The psycopg driver files a deadlock, a
    serialisation failure and a lock time-out under the same class as a lost
    connection (``OperationalError``), so the class alone cannot tell them
    apart. Only an error with no code (the connection broke before the server
    could answer) is judged by its class.

    Args:
        exc: The error a write raised.

    Returns:
        The error's kind (see :data:`ErrorKind`).
    """
    if not isinstance(exc, DBAPIError):
        return "other"
    state = getattr(exc.orig, "sqlstate", None)
    if state in _CONFLICT_STATES:
        return "conflict"
    if state == _LOCK_TIMEOUT_STATE:
        return "lock_timeout"
    if exc.connection_invalidated or state in _UNREACHABLE_STATES:
        return "unreachable"
    if state is None:
        return "unreachable" if isinstance(exc, OperationalError) else "other"
    return "unreachable" if state.startswith("08") else "other"


def fenced_write[T](engine: Engine, write: Callable[[Connection], T], *, name: str) -> T:
    """Run one fenced write transaction, tried again after a passing database failure.

    ``write`` must be safe to run more than once: every value it writes is
    worked out before it, and it changes no Python state a second run would
    change again. What happens after an error depends on its kind
    (:func:`classify`): a conflict is tried again at once, a lock time-out a
    few times, and while the database cannot be reached the write waits and
    tries again for up to ``STEP_END_WRITE_WAIT_SECONDS``. Any other error is
    raised at once.

    Args:
        engine: The database engine.
        write: Writes inside the transaction (the fence check follows it).
        name: What is written, for the log line.

    Returns:
        What ``write`` returned.

    Raises:
        FenceLost: Another worker holds the run.
        DBAPIError: Another kind of error, or the tries or the wait ran out.
    """

    def attempt() -> T:
        with fenced_begin(engine) as conn:
            return write(conn)

    return retry_write(attempt, name=name)


def retry_write[T](write: Callable[[], T], *, name: str) -> T:
    """Run a whole write transaction, tried again as :func:`fenced_write` tries it.

    For a write whose transaction is opened by ``write`` itself (it opens,
    writes and commits one transaction each time it is called).

    Args:
        write: Opens, writes and commits one transaction.
        name: What is written, for the log line.

    Returns:
        What ``write`` returned.

    Raises:
        DBAPIError: Another kind of error, or the tries or the wait ran out.
    """
    started = _clock()
    tries: dict[ErrorKind, int] = {}
    while True:
        try:
            return write()
        except DBAPIError as exc:
            kind = classify(exc)
            tries[kind] = tries.get(kind, 0) + 1
            if kind == "unreachable":
                if _clock() - started >= _write_wait_s:
                    raise
                log.warning("run.write_waiting", write=name, error=type(exc).__name__)
                _sleep(random.uniform(0.5, CONNECTION_RETRY_WAIT_S))
                continue
            if kind == "other" or tries[kind] >= _TRIES[kind]:
                raise
            log.warning("run.write_retried", write=name, kind=kind, attempt=tries[kind])
            _sleep(random.uniform(0.0, CONFLICT_RETRY_WAIT_S * tries[kind]))
