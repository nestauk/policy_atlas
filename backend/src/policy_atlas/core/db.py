"""Database engine factory and the time limits every database session runs with.

Reads DATABASE_URL from the environment (psycopg v3 driver).

Each session (each connection the app opens) gets three limits, so that no
connection can wait or sit for ever:

- connect timeout: a connection attempt that gets no answer gives up;
- lock timeout: a statement that waits for a row or table another session
  has locked gives up (a request's connection waits less, see
  ``api.app.limit_request_lock_waits``);
- idle-in-transaction timeout: the database closes a connection that has an
  open transaction and sends nothing for this long. Every step does its slow
  work (model calls, searches, fetch waits) holding no transaction, so only a
  stuck process reaches it.
"""

import os
from typing import Any

from sqlalchemy import create_engine, make_url
from sqlalchemy.engine import Engine

#: Seconds a new connection may take to be made.
CONNECT_TIMEOUT_S = 10
#: Milliseconds a statement may wait for a lock (a request's own limit is shorter).
LOCK_TIMEOUT_MS = 60_000
#: Milliseconds a session may sit idle inside an open transaction.
IDLE_IN_TRANSACTION_TIMEOUT_MS = 600_000


def session_limits() -> dict[str, Any]:
    """The connect arguments that set the three session limits.

    Returns:
        ``connect_args`` for ``sqlalchemy.create_engine`` (psycopg).
    """
    return {
        "connect_timeout": CONNECT_TIMEOUT_S,
        "options": (
            f"-c lock_timeout={LOCK_TIMEOUT_MS} "
            f"-c idle_in_transaction_session_timeout={IDLE_IN_TRANSACTION_TIMEOUT_MS}"
        ),
    }


def create(url: Any, **kwargs: Any) -> Engine:
    """Create an engine whose sessions run with :func:`session_limits`.

    Bound values are hidden from error messages (they can carry user text).

    Args:
        url: The database URL.
        **kwargs: More ``create_engine`` arguments (pool size and the like).

    Returns:
        The engine.
    """
    # The limits are Postgres settings; another driver (a test's SQLite) refuses them.
    if make_url(url).get_backend_name() == "postgresql":
        kwargs.setdefault("connect_args", session_limits())
    return create_engine(url, hide_parameters=True, **kwargs)


def get_engine() -> Engine:
    """Create a SQLAlchemy engine from the ``DATABASE_URL`` environment variable.

    Returns:
        A SQLAlchemy ``Engine`` bound to ``DATABASE_URL`` (psycopg v3 driver).

    Raises:
        RuntimeError: If ``DATABASE_URL`` is not set.
    """
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL environment variable is not set")
    return create(url)
