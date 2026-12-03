"""Feature access: settings for people, cohorts and organisations, and the defaults.

Upgrade
    ``feature_access``    an operator's on or off for one feature on one person,
                          cohort or organisation (exactly one of the three). One
                          row at most for each feature and subject; the row is
                          deleted with its subject.
    ``feature_default``   a feature's stored default and its position on the New
                          page, one row for each feature an operator changed.
    The ops server's login (``pa_ops``) may read and write both tables, and
    delete settings. No rows are written.

Downgrade
    Refuses while either table holds a row, because the rows are operator
    decisions. Delete the rows of both tables as the database owner (the ops
    pages cannot remove a stored default), then run the downgrade again.

Revision ID: 4a1927bf42cf
Revises: d4e7a2c9f1b6
Create Date: 2026-12-03 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "4a1927bf42cf"
down_revision: str | Sequence[str] | None = "d4e7a2c9f1b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UUID = postgresql.UUID(as_uuid=True)

# This revision's own copy of the feature keys; a later feature widens it in a new revision.
_FEATURE_CHECK = "feature IN ('evidence_search', 'options_scoping', 'theory_of_change')"


def upgrade() -> None:
    """Add the two tables and the ops login's grants on them."""
    op.create_table(
        "feature_access",
        sa.Column("feature", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=True),
        sa.Column("cohort_id", _UUID, nullable=True),
        sa.Column("org_id", _UUID, nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app_user.user_id"], name="feature_access_user_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["cohort_id"], ["cohort.cohort_id"], name="feature_access_cohort_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organisation.org_id"], name="feature_access_org_id_fkey",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(_FEATURE_CHECK, name="ck_feature_access_feature"),
        sa.CheckConstraint(
            "num_nonnulls(user_id, cohort_id, org_id) = 1", name="ck_feature_access_one_subject"
        ),
    )
    for subject, column in (("user", "user_id"), ("cohort", "cohort_id"), ("org", "org_id")):
        op.create_index(
            f"uq_feature_access_{subject}",
            "feature_access",
            [column, "feature"],
            unique=True,
            postgresql_where=sa.text(f"{column} IS NOT NULL"),
        )

    op.create_table(
        "feature_default",
        sa.Column("feature", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("feature", name="feature_default_pkey"),
        sa.CheckConstraint(_FEATURE_CHECK, name="ck_feature_default_feature"),
    )

    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON feature_access TO pa_ops")
    # No DELETE: a default goes back to the starting value by a null, not by removing the row.
    op.execute("GRANT SELECT, INSERT, UPDATE ON feature_default TO pa_ops")


def downgrade() -> None:
    """Drop both tables (their grants go with them), refusing first while either holds a row."""
    conn = op.get_bind()
    counts = {
        table: conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608
        for table in ("feature_access", "feature_default")
    }
    held = {name: n for name, n in counts.items() if n}
    if held:
        raise RuntimeError(
            f"refusing to downgrade 4a1927bf42cf: operator decisions would be lost ({held}). "
            "Delete the rows of feature_access and feature_default as the database owner, "
            "then run the downgrade again."
        )

    op.drop_table("feature_default")
    op.drop_table("feature_access")  # its indexes go with it
