"""The fast guard of the migration chain: the newest revision and the schema at head.

Every worker builds its database from the first revision to head, so each
upgrade runs on every test run. Here the newest revision also goes down and up
again, and the database at head must match the schema the code declares. The
round trips of older revisions cross every later revision twice and run in the
full suite only (they are marked ``slow``).
"""

from __future__ import annotations

from typing import Any

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util import to_tuple
from sqlalchemy import inspect
from sqlalchemy.engine import Engine

from policy_atlas.core.schema import metadata
from tests.conftest import _alembic_cfg


def _differences(engine: Engine) -> list[Any]:
    """What the database lacks or has beyond the declared schema; views are left out."""
    with engine.connect() as conn:
        views = set(inspect(conn).get_view_names())
        found = compare_metadata(MigrationContext.configure(conn), metadata)
    return [
        each
        for each in found
        if not (each[0] in ("add_table", "remove_table") and each[1].name in views)
    ]


def _current(engine: Engine) -> set[str]:
    with engine.connect() as conn:
        return set(MigrationContext.configure(conn).get_current_heads())


def test_the_database_at_head_has_the_declared_schema(engine: Engine) -> None:
    assert _differences(engine) == []


def test_the_newest_revision_goes_down_and_up_again(engine: Engine) -> None:
    cfg = _alembic_cfg()
    newest = ScriptDirectory.from_config(cfg).get_revision("head")
    assert newest is not None
    try:
        # To one parent, not "-1": a merge revision as head makes "-1" ambiguous.
        command.downgrade(cfg, to_tuple(newest.down_revision)[0])
        assert _current(engine) == set(to_tuple(newest.down_revision))
    finally:
        command.upgrade(cfg, "head")
    assert _current(engine) == {newest.revision}
    assert _differences(engine) == []
