"""Revision ``b8d2f4a6c1e3``: document reads, the stored baseline and the option status.

Covers the round trip (the tables and columns are gone one revision down and come
back on upgrade) and the downgrade's refusal while a stored card would be lost.
Both tests move the shared worker database, so they always leave it at head.
"""

from __future__ import annotations

import pytest
from alembic import command
from sqlalchemy import inspect, update
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core.schema import task_source_snapshot
from tests.conftest import _alembic_cfg
from tests.helpers import delete_task_data, seed_source, seed_task_and_run

pytestmark = pytest.mark.slow

PRE_REVISION = "6727acd9234c"
REVISION = "b8d2f4a6c1e3"

_NEW_TABLES = {
    "document_read",
    "scoping_paper",
    "baseline_measure",
    "baseline_driver",
    "baseline_power",
}
_OPTION_COLUMNS = {"status", "status_also_in", "would_be_new", "status_basis"}


def _columns(conn: Connection, table: str) -> set[str]:
    return {str(c["name"]) for c in inspect(conn).get_columns(table)}


def test_the_revision_round_trips(engine: Engine) -> None:
    cfg = _alembic_cfg()
    try:
        command.upgrade(cfg, REVISION)
        command.downgrade(cfg, PRE_REVISION)
        with engine.connect() as conn:
            assert not (_NEW_TABLES & set(inspect(conn).get_table_names()))
            assert not (_OPTION_COLUMNS & _columns(conn, "option"))
            assert "card" not in _columns(conn, "task_source_snapshot")
        command.upgrade(cfg, REVISION)
        with engine.connect() as conn:
            assert set(inspect(conn).get_table_names()) >= _NEW_TABLES
            assert _columns(conn, "option") >= _OPTION_COLUMNS
            assert "card" in _columns(conn, "task_source_snapshot")
    finally:
        command.upgrade(cfg, "head")


def test_the_downgrade_refuses_while_a_card_is_stored(engine: Engine) -> None:
    cfg = _alembic_cfg()
    with engine.begin() as conn:
        task_id, _run_id = seed_task_and_run(conn)
        _snap_id, tss_id = seed_source(conn, task_id)
        conn.execute(
            update(task_source_snapshot)
            .where(task_source_snapshot.c.task_source_snapshot_id == tss_id)
            .values(card="A short card.")
        )
    try:
        command.upgrade(cfg, REVISION)
        with pytest.raises(RuntimeError, match="ops_remove_scoping_tasks"):
            command.downgrade(cfg, PRE_REVISION)
        with engine.connect() as conn:
            assert "card" in _columns(conn, "task_source_snapshot")
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            delete_task_data(conn, task_id)
