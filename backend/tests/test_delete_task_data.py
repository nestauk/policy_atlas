"""The test cleanup gives up on a lock a live walk holds instead of hanging."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from psycopg.errors import LockNotAvailable
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

from policy_atlas.core.schema import artefact
from tests.helpers import delete_task_data
from tests.runtime.test_runner import _cleanup, _seed_task


def test_a_cleanup_under_a_live_write_fails_on_its_lock_timeout(engine: Engine) -> None:
    task_id, _scope_id = _seed_task(engine)
    try:
        with engine.connect() as walk:
            # A walk's open transaction: an artefact written, not yet committed.
            held = walk.begin()
            walk.execute(
                artefact.insert().values(
                    artefact_id=uuid.uuid4(),
                    task_id=task_id,
                    title="Report",
                    created_at=datetime.now(UTC),
                )
            )
            with pytest.raises(OperationalError) as refused, engine.begin() as conn:
                delete_task_data(conn, task_id, lock_timeout="200ms")
            assert isinstance(refused.value.orig, LockNotAvailable)
            held.rollback()
    finally:
        _cleanup(engine, task_id)
