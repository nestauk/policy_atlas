"""Advisory lock keys: one person's or task's locks of different kinds never share a number."""

import uuid

from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core import advisory_locks


def test_the_lock_kinds_of_one_id_have_different_keys(conn: Connection) -> None:
    same = str(uuid.uuid4())
    keys = conn.execute(
        select(
            advisory_locks.runs_of(same),
            advisory_locks.chat_user(same),
            advisory_locks.chat_task(uuid.UUID(same)),
            advisory_locks.turn(uuid.UUID(same)),
            advisory_locks.acquire(uuid.UUID(same)),
        )
    ).one()
    assert len(set(keys)) == len(keys)
