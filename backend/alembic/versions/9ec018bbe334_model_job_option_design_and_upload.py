"""Let a stored model job be an option's design or the read of an uploaded diagram.

Adding an option by hand and uploading a Theory of change diagram both wait
on a model. Their routes now answer at once and run the model call as a stored
job (a ``model_job`` row), like the other routes that do so. This widens the
check on ``model_job.kind`` to two more values: ``option_design`` and
``upload``. Nothing else changes.

Adding allowed values changes nothing the release before this one reads or
writes, so ``compatible_with_previous`` is True.

Downgrade
    Refuses while a job of either new kind is still pending (work in flight
    that the older release could not end). Deletes the ended jobs of the two
    kinds: their results already live in the option or upload row and in the
    task's event log. Then narrows the check back.

Revision ID: 9ec018bbe334
Revises: b7d41e0c9a15
Create Date: 2026-12-10 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9ec018bbe334"
down_revision: str | Sequence[str] | None = "b7d41e0c9a15"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True

_NEW_KINDS = "('option_design', 'upload')"


def upgrade() -> None:
    """Allow the two new job kinds."""
    op.drop_constraint("ck_model_job_kind", "model_job", type_="check")
    op.create_check_constraint(
        "ck_model_job_kind",
        "model_job",
        "kind IN ('compile', 'plan_patch', 'review', 'option_design', 'upload')",
    )


def downgrade() -> None:
    """Narrow the check back, refusing while a job of a new kind is pending."""
    bind = op.get_bind()
    pending = bind.execute(
        sa.text(
            f"SELECT count(*) FROM model_job WHERE kind IN {_NEW_KINDS} AND status = 'pending'"
        )
    ).scalar_one()
    if pending:
        raise RuntimeError(
            f"refusing to downgrade 9ec018bbe334: {pending} option design or upload job(s) "
            "are still running. Wait for them to end, or for the sweep to fail them."
        )
    bind.execute(sa.text(f"DELETE FROM model_job WHERE kind IN {_NEW_KINDS}"))
    op.drop_constraint("ck_model_job_kind", "model_job", type_="check")
    op.create_check_constraint(
        "ck_model_job_kind", "model_job", "kind IN ('compile', 'plan_patch', 'review')"
    )
