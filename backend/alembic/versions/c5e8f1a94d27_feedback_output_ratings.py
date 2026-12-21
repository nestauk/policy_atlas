"""in-app feedback: a rating on five more outputs

Upgrade
    Adds to the closed lists of ``feedback_event``: the surfaces
    ``chat_answer``, ``report_section``, ``findings_row``, ``toc_link_panel``
    and ``scoping_assessment``, and the target types ``chat_answer``,
    ``section``, ``finding``, ``toc_link`` and ``assessment``. No new kind and
    no new column. No existing row changes.

    A CHECK cannot be changed, so each one is dropped and created again.

Downgrade
    Deletes each ``feedback_event`` row that has a new surface or target type,
    then brings back the old lists. That data is lost.

The value lists below are a frozen copy of the lists in ``core/schema.py`` at
the time of this revision. A later change to a list needs its own revision.

Revision ID: c5e8f1a94d27
Revises: a7d1e4b62c93
Create Date: 2026-12-09 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "c5e8f1a94d27"
down_revision: str | Sequence[str] | None = "a7d1e4b62c93"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True

OLD_SURFACES = (
    "'report_references', 'sources_all', 'report_foot', 'sources_tab', "
    "'screened_out_row', 'report_key_findings', 'report_claim_sidebar', 'app_header', "
    "'toc_result', 'scoping_report', 'tasks_list_follow_up', 'output_follow_up'"
)
OLD_TARGET_TYPES = "'document', 'run', 'report', 'claim', 'task'"

NEW_SURFACES = (
    "'chat_answer', 'report_section', 'findings_row', 'toc_link_panel', 'scoping_assessment'"
)
NEW_TARGET_TYPES = "'chat_answer', 'section', 'finding', 'toc_link', 'assessment'"


def _set_lists(surfaces: str, target_types: str) -> None:
    """Replace the surface CHECK and the target type CHECK of ``feedback_event``.

    Args:
        surfaces: The permitted surfaces, as the SQL text of a value list.
        target_types: The permitted target types.
    """
    for column, values in (("surface", surfaces), ("target_type", target_types)):
        name = f"ck_feedback_event_{column}"
        op.drop_constraint(name, "feedback_event", type_="check")
        op.create_check_constraint(name, "feedback_event", f"{column} IN ({values})")


def upgrade() -> None:
    """Accept the new surfaces and target types."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _set_lists(f"{OLD_SURFACES}, {NEW_SURFACES}", f"{OLD_TARGET_TYPES}, {NEW_TARGET_TYPES}")


def downgrade() -> None:
    """Delete the rows with a new value, then refuse the new values again."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        f"DELETE FROM feedback_event WHERE surface IN ({NEW_SURFACES}) "
        f"OR target_type IN ({NEW_TARGET_TYPES})"
    )
    _set_lists(OLD_SURFACES, OLD_TARGET_TYPES)
