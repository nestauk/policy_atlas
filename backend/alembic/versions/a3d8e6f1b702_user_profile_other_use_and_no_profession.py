"""onboarding profile: the typed "Something else" use, and "No profession"

Upgrade
    Adds ``user_profile.jobs_other``: what the user typed for the use
    ``other``, or NULL. Adds ``none`` ("No profession") to the professions
    that ``user_profile.profession`` accepts. A CHECK cannot be changed, so it
    is dropped and created again. No stored answer changes.

Downgrade
    Changes each stored ``none`` to NULL, brings back the old list, then
    drops the column. Each typed use is lost.

The value list below is a frozen copy of ``PROFILE_PROFESSIONS`` in
``core/schema.py`` before this revision. A later change to the list needs its
own revision.

Revision ID: a3d8e6f1b702
Revises: a9d2c4e6f8b1
Create Date: 2026-12-10 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3d8e6f1b702"
down_revision: str | Sequence[str] | None = "a9d2c4e6f8b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The release before reads a profile through a closed list of professions: a stored
#: ``none`` written by this release would fail that read, so it does not run on this schema.
compatible_with_previous = False

OLD_PROFESSIONS = (
    "'operational_delivery', 'policy', "
    # Functional professions.
    "'actuary', 'commercial', 'communications', 'counter_fraud', 'cyber', 'debt', "
    "'digital_and_data', 'economics', 'finance', 'geography', 'grants', "
    "'human_resources', 'internal_audit', 'legal', 'project_delivery', 'property', "
    "'operational_research', 'risk_management', 'security', 'social_research', "
    "'statistics', "
    # Specialist professions.
    "'corporate_finance', 'intelligence_analysis', "
    "'knowledge_and_information_management', 'clinical', 'occupational_psychology', "
    "'planning', 'planning_inspection', 'science_and_engineering', 'tax', 'veterinary'"
)


def _set_professions(professions: str) -> None:
    """Replace the CHECK on ``profession``.

    Args:
        professions: The permitted professions, as the SQL text of a value list.
    """
    op.drop_constraint("ck_user_profile_profession", "user_profile", type_="check")
    op.create_check_constraint(
        "ck_user_profile_profession", "user_profile", f"profession IN ({professions})"
    )


def upgrade() -> None:
    """Add the typed use and accept the ``none`` profession."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("user_profile", sa.Column("jobs_other", sa.Text(), nullable=True))
    _set_professions(f"'none', {OLD_PROFESSIONS}")


def downgrade() -> None:
    """Change each ``none`` to NULL, refuse ``none`` again, and drop the typed use."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("UPDATE user_profile SET profession = NULL WHERE profession = 'none'")
    _set_professions(OLD_PROFESSIONS)
    op.drop_column("user_profile", "jobs_other")
