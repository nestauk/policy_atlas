"""in-app feedback: the ``strength_flag`` kind (disagree with a document's strength)

Upgrade
    Adds ``strength_flag`` to the kinds that ``feedback_event`` accepts, and to
    the toggle kinds of the unique index (one active flag per user and
    document). A CHECK and the WHERE of a partial index cannot be changed, so
    each one is dropped and created again.

Downgrade
    Deletes each ``strength_flag`` record, then brings back the old lists. All
    strength flag data is lost.

The value lists below are a frozen copy of the lists in ``core/schema.py`` at
the time of this revision. A later change to a list needs its own revision.

Revision ID: a7d1e4b62c93
Revises: 1d7e5f7d0243
Create Date: 2026-12-09 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7d1e4b62c93"
down_revision: str | Sequence[str] | None = "1d7e5f7d0243"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True

OLD_KINDS = (
    "'citation_flag', 'missing_paper', 'screening_override', "
    "'use_intent', 'claim_flag', 'problem_report', 'rating', 'use_outcome'"
)
OLD_TOGGLE_KINDS = (
    "'citation_flag', 'screening_override', 'use_intent', 'claim_flag', 'rating', 'use_outcome'"
)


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
    """Accept the ``strength_flag`` kind, as a toggle."""
    _set_kinds(f"{OLD_KINDS}, 'strength_flag'", f"{OLD_TOGGLE_KINDS}, 'strength_flag'")


def downgrade() -> None:
    """Delete the strength flags and refuse the ``strength_flag`` kind again."""
    op.execute("DELETE FROM feedback_event WHERE kind = 'strength_flag'")
    _set_kinds(OLD_KINDS, OLD_TOGGLE_KINDS)
