"""Revision ``4a1927bf42cf``: the feature settings and defaults tables.

Covers the round trip on empty tables and the downgrade's refusal while either
table holds a row. Every test moves the shared worker database, so it always
leaves it at head and removes the rows it committed.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from alembic import command
from sqlalchemy import Connection, delete, func, inspect, select
from sqlalchemy.engine import Engine

from policy_atlas.core.schema import app_user, feature_access, feature_default
from tests.api.org_support import make_user
from tests.conftest import _alembic_cfg

pytestmark = pytest.mark.slow

PRE_REVISION = "d4e7a2c9f1b6"
REVISION = "4a1927bf42cf"
_TABLES = {"feature_access", "feature_default"}


def _tables(engine: Engine) -> set[str]:
    with engine.connect() as conn:
        return set(inspect(conn).get_table_names())


def _row_count(engine: Engine) -> int:
    with engine.connect() as conn:
        return sum(
            conn.execute(select(func.count()).select_from(table)).scalar_one()
            for table in (feature_access, feature_default)
        )


def test_the_revision_round_trips_on_empty_tables(engine: Engine) -> None:
    cfg = _alembic_cfg()
    try:
        command.downgrade(cfg, PRE_REVISION)
        assert not _TABLES & _tables(engine)
        command.upgrade(cfg, REVISION)
        assert _tables(engine) >= _TABLES
        assert _row_count(engine) == 0
    finally:
        command.upgrade(cfg, "head")


def _setting(conn: Connection) -> str:
    user_id = make_user(conn)
    conn.execute(
        feature_access.insert().values(
            feature="theory_of_change", user_id=user_id, enabled=True,
            updated_at=datetime.now(UTC),
        )
    )
    return user_id


def _default(conn: Connection) -> None:
    conn.execute(
        feature_default.insert().values(
            feature="options_scoping", enabled=False, updated_at=datetime.now(UTC)
        )
    )


def _refuses_with_a_row(engine: Engine, seed: Callable[[Connection], str | None]) -> None:
    cfg = _alembic_cfg()
    with engine.begin() as conn:
        user_id = seed(conn)
    try:
        with pytest.raises(RuntimeError, match="refusing to downgrade 4a1927bf42cf"):
            command.downgrade(cfg, PRE_REVISION)
        assert _tables(engine) >= _TABLES
        assert _row_count(engine) == 1
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            conn.execute(delete(feature_access))
            conn.execute(delete(feature_default))
            if user_id is not None:
                conn.execute(delete(app_user).where(app_user.c.user_id == user_id))


def test_the_downgrade_refuses_while_a_setting_is_stored(engine: Engine) -> None:
    _refuses_with_a_row(engine, _setting)


def test_the_downgrade_refuses_while_a_default_is_stored(engine: Engine) -> None:
    _refuses_with_a_row(engine, _default)
