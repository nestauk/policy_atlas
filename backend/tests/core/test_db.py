"""Every session the app opens runs with a connect, a lock and an idle-in-transaction limit."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine

from policy_atlas.core import db


def test_a_new_session_has_the_three_time_limits(engine: Engine) -> None:
    own = db.create(engine.url)
    try:
        with own.connect() as conn:
            lock = conn.execute(text("SHOW lock_timeout")).scalar_one()
            idle = conn.execute(text("SHOW idle_in_transaction_session_timeout")).scalar_one()
            raw = conn.connection.dbapi_connection
            assert raw is not None
            parameters = raw.info.get_parameters()
    finally:
        own.dispose()
    assert (lock, idle) == ("1min", "10min")
    assert parameters["connect_timeout"] == "10"
