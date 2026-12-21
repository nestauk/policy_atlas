"""Only one migration run migrates a database at a time: a second run waits for the lock."""

from __future__ import annotations

import threading
import time

import psycopg
from alembic import command
from sqlalchemy.engine import Engine

from tests.conftest import _alembic_cfg

# The key in backend/alembic/env.py (the env module runs only inside Alembic).
_MIGRATION_LOCK_KEY = 740_740_001


def _waiting_for_lock(conn: psycopg.Connection) -> bool:
    row = conn.execute(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
        "AND classid = 0 AND objid = %s AND database = "
        "(SELECT oid FROM pg_database WHERE datname = current_database())",
        (_MIGRATION_LOCK_KEY,),
    ).fetchone()
    return bool(row and row[0])


def test_a_migration_run_waits_while_another_holds_the_lock(engine: Engine) -> None:
    dsn = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    errors: list[BaseException] = []

    def migrate() -> None:
        try:
            command.upgrade(_alembic_cfg(), "head")
        except BaseException as exc:  # noqa: BLE001 - reported by the main thread
            errors.append(exc)

    with psycopg.connect(dsn, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (_MIGRATION_LOCK_KEY,))
        run = threading.Thread(target=migrate, daemon=True)
        try:
            run.start()
            deadline = time.monotonic() + 10
            while not _waiting_for_lock(holder) and time.monotonic() < deadline:
                time.sleep(0.05)
            assert _waiting_for_lock(holder)
            assert run.is_alive()
        finally:
            holder.execute("SELECT pg_advisory_unlock(%s)", (_MIGRATION_LOCK_KEY,))
        run.join(timeout=30)

    assert not run.is_alive()
    assert errors == []
