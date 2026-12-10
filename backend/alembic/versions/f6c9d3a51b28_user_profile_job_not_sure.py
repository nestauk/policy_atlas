"""onboarding profile: the ``not_sure`` use ("I'm not sure yet")

Upgrade
    Adds ``not_sure`` to the uses that ``user_profile.jobs`` accepts. A CHECK
    cannot be changed, so it is dropped and created again. No stored answer
    changes.

Downgrade
    Changes each stored ``not_sure`` to ``other``, then brings back the old
    list. A profile must keep one use or more to stay completed, so the use
    is replaced and not removed.

The value list below is a frozen copy of ``PROFILE_JOBS`` in
``core/schema.py`` before this revision. A later change to the list needs its
own revision.

Revision ID: f6c9d3a51b28
Revises: e5b8c2f49a17
Create Date: 2026-12-02 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "f6c9d3a51b28"
down_revision: str | Sequence[str] | None = "e5b8c2f49a17"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True

OLD_JOBS = "'j1', 'j2', 'j3', 'j4', 'j5', 'j6', 'j7', 'other'"


def _set_jobs(jobs: str) -> None:
    """Replace the CHECK on ``jobs``.

    Args:
        jobs: The permitted uses, as the SQL text of a value list.
    """
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint("ck_user_profile_jobs", "user_profile", type_="check")
    op.create_check_constraint(
        "ck_user_profile_jobs", "user_profile", f"jobs <@ ARRAY[{jobs}]::text[]"
    )


def upgrade() -> None:
    """Accept the ``not_sure`` use."""
    _set_jobs(f"{OLD_JOBS}, 'not_sure'")


def downgrade() -> None:
    """Change each ``not_sure`` to ``other`` and refuse ``not_sure`` again."""
    op.execute(
        "UPDATE user_profile SET jobs = array_replace(jobs, 'not_sure', 'other') "
        "WHERE 'not_sure' = ANY(jobs)"
    )
    _set_jobs(OLD_JOBS)
