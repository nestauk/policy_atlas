"""in-app feedback: the ``rating`` kind (thumbs-up, thumbs-down on an output)

Upgrade
    Adds ``rating`` to the kinds that ``feedback_event`` accepts, and to the
    toggle kinds of the unique index (one active rating per user and output).
    A CHECK and the WHERE of a partial index cannot be changed, so each one is
    dropped and created again.

Downgrade
    Deletes each ``rating`` record, then brings back the old lists. All rating
    data is lost.

The value lists below are a frozen copy of the lists in ``core/schema.py`` at
the time of this revision. A later change to a list needs its own revision.

Revision ID: d2f4b6a81c39
Revises: c8e2a5f71d46
Create Date: 2026-12-02 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d2f4b6a81c39"
down_revision: str | Sequence[str] | None = "c8e2a5f71d46"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True

OLD_KINDS = (
    "'citation_flag', 'missing_paper', 'screening_override', "
    "'use_intent', 'claim_flag', 'problem_report'"
)
OLD_TOGGLE_KINDS = "'citation_flag', 'screening_override', 'use_intent', 'claim_flag'"


def _set_kinds(kinds: str, toggle_kinds: str) -> None:
    """Replace the CHECK on ``kind`` and the unique index of the toggle kinds.

    Args:
        kinds: The permitted kinds, as the SQL text of a value list.
        toggle_kinds: The kinds with one active record per user and target.
    """
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint("ck_feedback_event_kind", "feedback_event", type_="check")
    op.create_check_constraint("ck_feedback_event_kind", "feedback_event", f"kind IN ({kinds})")
    op.drop_index("uq_feedback_event_active_toggle", table_name="feedback_event")
    op.create_index(
        "uq_feedback_event_active_toggle",
        "feedback_event",
        ["user_id", "target_type", "target_id", "kind"],
        unique=True,
        postgresql_where=sa.text(f"retracted_at IS NULL AND kind IN ({toggle_kinds})"),
    )


def upgrade() -> None:
    """Accept the ``rating`` kind, as a toggle."""
    _set_kinds(f"{OLD_KINDS}, 'rating'", f"{OLD_TOGGLE_KINDS}, 'rating'")


def downgrade() -> None:
    """Delete the ratings and refuse the ``rating`` kind again."""
    op.execute("DELETE FROM feedback_event WHERE kind = 'rating'")
    _set_kinds(OLD_KINDS, OLD_TOGGLE_KINDS)
