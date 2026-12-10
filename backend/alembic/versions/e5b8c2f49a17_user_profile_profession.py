"""onboarding profile: the optional government profession

Upgrade
    Adds ``user_profile.profession``: one code from a closed list, or NULL.
    No stored answer changes.

Downgrade
    Drops the column. Each stored profession is lost.

The value list below is a frozen copy of ``PROFILE_PROFESSIONS`` in
``core/schema.py`` at the time of this revision. A later change to the list
needs its own revision.

Revision ID: e5b8c2f49a17
Revises: d2f4b6a81c39
Create Date: 2026-12-02 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5b8c2f49a17"
down_revision: str | Sequence[str] | None = "d2f4b6a81c39"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True

PROFESSIONS = (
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


def upgrade() -> None:
    """Add the optional profession, limited to the closed list."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("user_profile", sa.Column("profession", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_user_profile_profession", "user_profile", f"profession IN ({PROFESSIONS})"
    )


def downgrade() -> None:
    """Drop the profession. DROP COLUMN also drops the CHECK that names it."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column("user_profile", "profession")
