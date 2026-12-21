"""One Task Agent turn for each task at a time, across every API process.

The lock is a Postgres advisory lock (a named lock the database holds for a
connection), keyed by the task. It is held on a connection of its own, opened
outside the request pool, for as long as the turn runs, and freed when that
connection closes: when the turn ends, or when the process that held it dies.
"""

from __future__ import annotations

import threading
import uuid

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import NullPool

from policy_atlas.core import advisory_locks

_engines: dict[str, Engine] = {}
_engines_lock = threading.Lock()


def _lock_engine(engine: Engine) -> Engine:
    """An engine with no pool on the same database, so a held lock never takes a pooled slot."""
    url = engine.url.render_as_string(hide_password=False)
    with _engines_lock:
        if url not in _engines:
            _engines[url] = create_engine(engine.url, poolclass=NullPool, hide_parameters=True)
        return _engines[url]


class TurnLock:
    """A held turn lock; :meth:`release` frees it.

    Args:
        conn: The connection the advisory lock is held on.
    """

    def __init__(self, conn: Connection) -> None:
        self._conn: Connection | None = conn

    def release(self) -> None:
        """Free the lock by closing its connection (safe to call twice)."""
        conn, self._conn = self._conn, None
        if conn is not None:
            conn.close()


def try_hold(engine: Engine, task_id: uuid.UUID) -> TurnLock | None:
    """Take the task's turn lock if no process holds it.

    Args:
        engine: The application's database engine (its address is reused).
        task_id: The task whose Task Agent turn is about to run.

    Returns:
        The held lock, or ``None`` when another turn of this task holds it.
    """
    conn = _lock_engine(engine).connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        held = bool(
            conn.execute(
                select(func.pg_try_advisory_lock(advisory_locks.turn(task_id)))
            ).scalar_one()
        )
    except BaseException:
        conn.close()
        raise
    if not held:
        conn.close()
        return None
    return TurnLock(conn)
