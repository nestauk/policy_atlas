"""Index each findings table by task, then newest first, so a findings page reads only its rows.

The findings page sorts a task's findings newest first (equal times by id) and
cuts one page in the database. With an index on ``(task_id, created_at,
finding_id)`` in each of the two findings tables, the database walks the two
indexes in that order and stops after the page, instead of reading every
finding of the task and sorting them. Query plans on a laptop copy with 40,000
findings in one task showed both indexes used and about a fifth of the pages
read.

Adding an index changes nothing the release before this one reads or writes,
so ``compatible_with_previous`` is True.

Revision ID: b7d41e0c9a15
Revises: 216c9b734c10
Create Date: 2026-12-10 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "b7d41e0c9a15"
down_revision: str | Sequence[str] | None = "216c9b734c10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True

#: The indexes the query plans justified: (name, table, columns).
_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ix_iof_task_created", "intervention_outcome_finding", ("task_id", "created_at", "finding_id")),
    (
        "ix_icf_task_created",
        "implementation_context_finding",
        ("task_id", "created_at", "finding_id"),
    ),
)


def upgrade() -> None:
    """Add the two findings-order indexes."""
    for name, table, columns in _INDEXES:
        op.create_index(name, table, list(columns))


def downgrade() -> None:
    """Drop the two findings-order indexes."""
    for name, table, _ in reversed(_INDEXES):
        op.drop_index(name, table_name=table)
