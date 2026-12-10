"""in-app feedback: use-intent on a theory and an options report, and the follow-up

Upgrade
    Adds to the closed lists of ``feedback_event``: the kind ``use_outcome``
    (a toggle kind), the surfaces ``toc_result``, ``scoping_report``,
    ``tasks_list_follow_up`` and ``output_follow_up``, and the target type
    ``task``. Creates ``follow_up_shown`` (the first time a follow-up was shown,
    once per user and target). No existing row changes.

    A CHECK and the WHERE of a partial index cannot be changed, so each one is
    dropped and created again.

Downgrade
    Deletes each ``feedback_event`` row that has a new kind, surface or target
    type, drops ``follow_up_shown``, then brings back the old lists. That data
    is lost.

The value lists below are a frozen copy of the lists in ``core/schema.py`` at
the time of this revision. A later change to a list needs its own revision.

Revision ID: a7e3c5d9b1f4
Revises: 974c52e17e31
Create Date: 2026-12-03 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7e3c5d9b1f4"
down_revision: str | Sequence[str] | None = "974c52e17e31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True

OLD_KINDS = (
    "'citation_flag', 'missing_paper', 'screening_override', "
    "'use_intent', 'claim_flag', 'problem_report', 'rating'"
)
OLD_TOGGLE_KINDS = "'citation_flag', 'screening_override', 'use_intent', 'claim_flag', 'rating'"
OLD_SURFACES = (
    "'report_references', 'sources_all', 'report_foot', 'sources_tab', "
    "'screened_out_row', 'report_key_findings', 'report_claim_sidebar', 'app_header'"
)
OLD_TARGET_TYPES = "'document', 'run', 'report', 'claim'"

NEW_KIND = "'use_outcome'"
NEW_SURFACES = "'toc_result', 'scoping_report', 'tasks_list_follow_up', 'output_follow_up'"
NEW_TARGET_TYPE = "'task'"
FOLLOW_UP_TARGET_TYPES = "'report', 'task'"


def _set_lists(kinds: str, toggle_kinds: str, surfaces: str, target_types: str) -> None:
    """Replace the three CHECKs of ``feedback_event`` and its toggle index.

    Args:
        kinds: The permitted kinds, as the SQL text of a value list.
        toggle_kinds: The kinds with one active record per user and target.
        surfaces: The permitted surfaces.
        target_types: The permitted target types.
    """
    for column, values in (("kind", kinds), ("surface", surfaces), ("target_type", target_types)):
        name = f"ck_feedback_event_{column}"
        op.drop_constraint(name, "feedback_event", type_="check")
        op.create_check_constraint(name, "feedback_event", f"{column} IN ({values})")
    op.drop_index("uq_feedback_event_active_toggle", table_name="feedback_event")
    op.create_index(
        "uq_feedback_event_active_toggle",
        "feedback_event",
        ["user_id", "target_type", "target_id", "kind"],
        unique=True,
        postgresql_where=sa.text(f"retracted_at IS NULL AND kind IN ({toggle_kinds})"),
    )


def upgrade() -> None:
    """Accept the new values and create ``follow_up_shown``."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _set_lists(
        f"{OLD_KINDS}, {NEW_KIND}",
        f"{OLD_TOGGLE_KINDS}, {NEW_KIND}",
        f"{OLD_SURFACES}, {NEW_SURFACES}",
        f"{OLD_TARGET_TYPES}, {NEW_TARGET_TYPE}",
    )
    op.create_table(
        "follow_up_shown",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column("shown_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "target_type", "target_id"),
        sa.ForeignKeyConstraint(["user_id"], ["app_user.user_id"]),
        sa.CheckConstraint(
            f"target_type IN ({FOLLOW_UP_TARGET_TYPES})", name="ck_follow_up_shown_target_type"
        ),
    )


def downgrade() -> None:
    """Delete the rows with a new value, drop the table, refuse the new values again."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_table("follow_up_shown")
    op.execute(
        f"DELETE FROM feedback_event WHERE kind = {NEW_KIND} "
        f"OR surface IN ({NEW_SURFACES}) OR target_type = {NEW_TARGET_TYPE}"
    )
    _set_lists(OLD_KINDS, OLD_TOGGLE_KINDS, OLD_SURFACES, OLD_TARGET_TYPES)
