"""Revision ``a9d2c4e6f8b1``: the self-signup switches.

Covers the round trip and the downgrade's refusal while a domain is off. Every
test moves the shared worker database, so it always leaves it at head and
removes the rows it committed.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from alembic import command
from sqlalchemy import delete, inspect
from sqlalchemy.engine import Engine

from policy_atlas.core.schema import organisation_domain
from tests.api.org_support import make_org
from tests.conftest import _alembic_cfg

pytestmark = pytest.mark.slow

PRE_REVISION = "e7b3a9c5d1f2"
REVISION = "a9d2c4e6f8b1"


def _has_switches(engine: Engine) -> bool:
    with engine.connect() as conn:
        inspector = inspect(conn)
        columns = {column["name"] for column in inspector.get_columns("organisation_domain")}
        return "enabled" in columns and "self_signup_setting" in inspector.get_table_names()


def test_the_revision_round_trips(engine: Engine) -> None:
    cfg = _alembic_cfg()
    try:
        command.downgrade(cfg, PRE_REVISION)
        assert not _has_switches(engine)
        command.upgrade(cfg, REVISION)
        assert _has_switches(engine)
    finally:
        command.upgrade(cfg, "head")


def test_the_downgrade_refuses_while_a_domain_is_off(engine: Engine) -> None:
    """Without the column the domain would be on again, so the downgrade stops first."""
    domain = f"mig-{uuid.uuid4().hex[:8]}.test"
    with engine.begin() as conn:
        conn.execute(
            organisation_domain.insert().values(
                domain=domain, org_id=make_org(conn), created_at=datetime.now(UTC),
                enabled=False,
            )
        )
    cfg = _alembic_cfg()
    try:
        with pytest.raises(RuntimeError, match="self-signup domain"):
            command.downgrade(cfg, PRE_REVISION)
        assert _has_switches(engine)
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            conn.execute(delete(organisation_domain).where(organisation_domain.c.domain == domain))
