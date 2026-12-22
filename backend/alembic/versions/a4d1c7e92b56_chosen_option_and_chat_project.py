"""Record the option a task was started for, and the chat a project belongs to.

Two nullable columns, both NULL for every existing row:

- ``task_link.source_option_id``: when a task starts from an options-scoping task
  for one of its options (a theory of change for "Housing First"), the link names
  that option. The foreign key ties the option to the link's source task.
- ``project.chat_id``: the Policy Agent chat (a ``labs_object`` id) that made the
  project to keep its tasks together; NULL for a project a person made.

Revision ID: a4d1c7e92b56
Revises: 7e8330e54e13
Create Date: 2026-12-21 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a4d1c7e92b56"
down_revision: str | Sequence[str] | None = "7e8330e54e13"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "task_link",
        sa.Column("source_option_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_task_link_option_source",
        "task_link",
        "option",
        ["source_option_id", "source_task_id"],
        ["option_id", "task_id"],
        match="SIMPLE",
    )
    op.add_column("project", sa.Column("chat_id", sa.Text(), nullable=True))
    op.create_index("ix_project_chat_id", "project", ["chat_id"])


def downgrade() -> None:
    op.drop_index("ix_project_chat_id", table_name="project")
    op.drop_column("project", "chat_id")
    op.drop_constraint("fk_task_link_option_source", "task_link", type_="foreignkey")
    op.drop_column("task_link", "source_option_id")
