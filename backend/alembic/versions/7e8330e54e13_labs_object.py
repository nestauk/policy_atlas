"""Add labs_object: one generic table for objects made in Labs.

Labs is the in-app space for trying new features before they get tables of their
own. Every Labs object (a value model, a chat, a run, a proposal, a comment) is
one row here. Most belong to a task; a Policy Agent chat started from the New page
belongs to its person alone (no task).

It also allows three more task kinds, made from Labs: critical review, stakeholder
mapping and value for money.

Revision ID: 7e8330e54e13
Revises: 9c5cdd050525
Create Date: 2026-12-19 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7e8330e54e13"
down_revision: str | Sequence[str] | None = "9c5cdd050525"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_KINDS = "'evidence_search', 'options_scoping', 'theory_of_change'"
_LABS_KINDS = "'critical_review', 'stakeholder_mapping', 'value_for_money'"


def _task_kinds(kinds: str) -> None:
    op.drop_constraint("ck_task_capability", "task", type_="check")
    op.create_check_constraint("ck_task_capability", "task", f"capability IN ({kinds})")


def upgrade() -> None:
    """Allow the Labs task kinds; create the table and its (task, kind) index."""
    _task_kinds(f"{_KINDS}, {_LABS_KINDS}")
    op.create_table(
        "labs_object",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "task_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("task.task_id"),
            nullable=True,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column(
            "parent_id",
            sa.Text(),
            sa.ForeignKey("labs_object.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("status", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column(
            "payload", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("created_by_user_id", sa.Text(), nullable=False),
        sa.Column("created_by_agent", sa.Text(), nullable=True),
        sa.Column(
            "depends_on",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("stale", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_labs_object_task_kind", "labs_object", ["task_id", "kind"])


def downgrade() -> None:
    """Drop the index and the table, refusing while any Labs object or Labs task is stored.

    Raises:
        RuntimeError: When the table holds rows or a task is of a Labs kind; the
            downgrade would lose them.
    """
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM labs_object LIMIT 1")).first():
        raise RuntimeError("labs_object holds rows; delete them before downgrading")
    if bind.execute(sa.text(f"SELECT 1 FROM task WHERE capability IN ({_LABS_KINDS})")).first():
        raise RuntimeError("tasks of a Labs kind exist; delete them before downgrading")
    _task_kinds(_KINDS)
    op.drop_index("ix_labs_object_task_kind", table_name="labs_object")
    op.drop_table("labs_object")
