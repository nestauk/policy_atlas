"""Two indexes for the stream of a person's run statuses.

That stream asks, each time a run of the person changes status: "which run
status events of the tasks this person owns happened since my last read?".
Without an index Postgres reads the whole ``event_log`` table to answer it.

``ix_event_log_run_status``
    A partial index (an index that holds only the rows matching a condition):
    ``event_log (task_id, occurred_at)`` for the run status event types (and
    ``run.resumed``, a handed-back run running again) only, so the read jumps
    straight to each task's recent status events.
``ix_task_owner``
    ``task (owner_user_id)``: finds the person's tasks without reading every task.

Adding an index changes nothing the release before this one reads or writes,
so ``compatible_with_previous`` is True.

Online-safe and rerun-safe
    Both indexes are built ``CONCURRENTLY`` (without blocking the app's writes)
    outside a transaction. An index left half-built by a crash is dropped and
    rebuilt when the revision runs again.

Downgrade
    Drops the two indexes. Nothing else changes.

Revision ID: ad1f84ef6d8b
Revises: 1b51b9fd11ee
Create Date: 2026-12-11 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "ad1f84ef6d8b"
down_revision: str | Sequence[str] | None = "1b51b9fd11ee"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True

# Frozen here, not imported: the index must keep meaning what it meant at this revision.
_INDEXES = {
    "ix_event_log_run_status": (
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_event_log_run_status "
        "ON event_log (task_id, occurred_at) "
        "WHERE event_type IN ('run.queued', 'run.opened', 'run.parked', "
        "'run.interrupted', 'run.finished', 'continuation.claimed', 'run.resumed')"
    ),
    "ix_task_owner": "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_task_owner ON task (owner_user_id)",
}


def upgrade() -> None:
    """Build the two indexes without blocking writes."""
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '10s'")
        conn = op.get_bind()
        for name, create_sql in _INDEXES.items():
            # A crashed CONCURRENTLY build leaves an INVALID index that IF NOT
            # EXISTS would skip: drop it first so the rerun builds it again.
            invalid = conn.execute(
                text(
                    "SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                    "WHERE c.relname = :name AND NOT i.indisvalid"
                ),
                {"name": name},
            ).first()
            if invalid is not None:
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(create_sql)
        op.execute("RESET lock_timeout")


def downgrade() -> None:
    """Drop the two indexes."""
    op.execute("DROP INDEX IF EXISTS ix_event_log_run_status")
    op.execute("DROP INDEX IF EXISTS ix_task_owner")
