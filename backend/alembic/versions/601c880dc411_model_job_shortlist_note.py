"""Let a stored model job be the rewrite of the shortlist's not-covered note.

The shortlist note route now answers at once and writes the note as a stored
job (a ``model_job`` row), like the other routes that wait on a model. This
widens the check on ``model_job.kind`` to one more value: ``shortlist_note``.
Nothing else changes.

Adding an allowed value changes nothing the release before this one reads or
writes, so ``compatible_with_previous`` is True.

Downgrade
    Deletes every job of the new kind, then narrows the check back. An ended
    job's note already lives on the longlist row and in the task's event log.
    A job still pending is dropped: the note stays stale, and the shortlist
    page asks for it again.

Revision ID: 601c880dc411
Revises: ad1f84ef6d8b
Create Date: 2026-12-11 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "601c880dc411"
down_revision: str | Sequence[str] | None = "ad1f84ef6d8b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True


def upgrade() -> None:
    """Allow the new job kind."""
    op.drop_constraint("ck_model_job_kind", "model_job", type_="check")
    op.create_check_constraint(
        "ck_model_job_kind",
        "model_job",
        "kind IN ('compile', 'plan_patch', 'review', 'option_design', 'upload',"
        " 'paper_lookup', 'shortlist_note')",
    )


def downgrade() -> None:
    """Drop the jobs of the new kind and narrow the check back."""
    bind = op.get_bind()
    bind.execute(sa.text("DELETE FROM model_job WHERE kind = 'shortlist_note'"))
    op.drop_constraint("ck_model_job_kind", "model_job", type_="check")
    op.create_check_constraint(
        "ck_model_job_kind",
        "model_job",
        "kind IN ('compile', 'plan_patch', 'review', 'option_design', 'upload', 'paper_lookup')",
    )
