"""Revision ``d4e7a2c9f1b6``: the option assessment, the report and the ``assessment`` purpose.

Covers the round trip (the tables, the purpose and the paper's key are gone one
revision down and come back on upgrade) and the downgrade's refusal while an
assessment intent record would be lost. Both tests move the shared worker
database, so they always leave it at head.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from alembic import command
from sqlalchemy import inspect
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core.schema import evidence_scope
from tests.conftest import _alembic_cfg
from tests.helpers import delete_task_data, seed_task_and_run

pytestmark = pytest.mark.slow

PRE_REVISION = "b8d2f4a6c1e3"
REVISION = "d4e7a2c9f1b6"

_NEW_TABLES = {"option_assessment", "scoping_report"}


def _paper_fks(conn: Connection) -> set[str]:
    return {str(fk["name"]) for fk in inspect(conn).get_foreign_keys("scoping_paper")}


def _purpose_check(conn: Connection) -> str:
    return next(
        str(ck["sqltext"])
        for ck in inspect(conn).get_check_constraints("evidence_scope")
        if ck["name"] == "ck_scope_purpose"
    )


def test_the_revision_round_trips(engine: Engine) -> None:
    cfg = _alembic_cfg()
    try:
        command.upgrade(cfg, REVISION)
        command.downgrade(cfg, PRE_REVISION)
        with engine.connect() as conn:
            assert not (_NEW_TABLES & set(inspect(conn).get_table_names()))
            assert "fk_spaper_assessment_task" not in _paper_fks(conn)
            assert "assessment" not in _purpose_check(conn)
        command.upgrade(cfg, REVISION)
        with engine.connect() as conn:
            assert set(inspect(conn).get_table_names()) >= _NEW_TABLES
            assert "fk_spaper_assessment_task" in _paper_fks(conn)
            assert "assessment" in _purpose_check(conn)
    finally:
        command.upgrade(cfg, "head")


def test_the_downgrade_refuses_while_an_assessment_scope_is_stored(engine: Engine) -> None:
    cfg = _alembic_cfg()
    with engine.begin() as conn:
        task_id, _run_id = seed_task_and_run(conn)
        conn.execute(
            evidence_scope.insert().values(
                evidence_scope_id=uuid.uuid4(),
                task_id=task_id,
                intent="assess",
                context={},
                created_at=datetime.now(UTC),
                purpose="assessment",
            )
        )
    try:
        command.upgrade(cfg, REVISION)
        with pytest.raises(RuntimeError, match="ops_remove_scoping_tasks"):
            command.downgrade(cfg, PRE_REVISION)
        with engine.connect() as conn:
            assert set(inspect(conn).get_table_names()) >= _NEW_TABLES
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            delete_task_data(conn, task_id)
