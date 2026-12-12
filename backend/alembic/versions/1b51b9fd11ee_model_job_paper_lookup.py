"""Let a stored model job be the lookup of a missing paper.

A report of a missing paper looks the paper up (OpenAlex) and finds where it
was lost. The route now answers at once and runs the lookup as a stored job (a
``model_job`` row), like the other routes that wait on an outside service.
This widens the check on ``model_job.kind`` to one more value:
``paper_lookup``. Nothing else changes.

Adding an allowed value changes nothing the release before this one reads or
writes, so ``compatible_with_previous`` is True.

Downgrade
    Deletes every job of the new kind, then narrows the check back. An ended
    job's result already lives in the ``missing_paper_resolution`` row and in
    the task's event log. A job still pending is dropped: its report stays
    pending, and the same report sent again looks the paper up again.

Revision ID: 1b51b9fd11ee
Revises: 2a16b6fcd0fe
Create Date: 2026-12-11 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "1b51b9fd11ee"
down_revision: str | Sequence[str] | None = "2a16b6fcd0fe"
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
        "kind IN ('compile', 'plan_patch', 'review', 'option_design', 'upload', 'paper_lookup')",
    )


def downgrade() -> None:
    """Drop the jobs of the new kind and narrow the check back."""
    bind = op.get_bind()
    bind.execute(sa.text("DELETE FROM model_job WHERE kind = 'paper_lookup'"))
    op.drop_constraint("ck_model_job_kind", "model_job", type_="check")
    op.create_check_constraint(
        "ck_model_job_kind",
        "model_job",
        "kind IN ('compile', 'plan_patch', 'review', 'option_design', 'upload')",
    )
