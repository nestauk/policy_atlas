"""in-app feedback: a rating on a source's pane

Upgrade
    Adds to the closed lists of ``feedback_event``: the surface
    ``source_dossier`` and the target type ``source``. No new kind and no new
    column. No existing row changes.

    A CHECK cannot be changed, so each one is dropped and created again.

Downgrade
    Deletes each ``feedback_event`` row that has the new surface or target
    type, then brings back the old lists. That data is lost.

The value lists below are a frozen copy of the lists in ``core/schema.py`` at
the time of this revision. A later change to a list needs its own revision.

Revision ID: e7b3a9c5d1f2
Revises: c5e8f1a94d27
Create Date: 2026-12-09 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "e7b3a9c5d1f2"
down_revision: str | Sequence[str] | None = "c5e8f1a94d27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True

OLD_SURFACES = (
    "'report_references', 'sources_all', 'report_foot', 'sources_tab', "
    "'screened_out_row', 'report_key_findings', 'report_claim_sidebar', 'app_header', "
    "'toc_result', 'scoping_report', 'tasks_list_follow_up', 'output_follow_up', "
    "'chat_answer', 'report_section', 'findings_row', 'toc_link_panel', 'scoping_assessment'"
)
OLD_TARGET_TYPES = (
    "'document', 'run', 'report', 'claim', 'task', "
    "'chat_answer', 'section', 'finding', 'toc_link', 'assessment'"
)

NEW_SURFACE = "'source_dossier'"
NEW_TARGET_TYPE = "'source'"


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
    """Accept the new surface and target type."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _set_lists(f"{OLD_SURFACES}, {NEW_SURFACE}", f"{OLD_TARGET_TYPES}, {NEW_TARGET_TYPE}")


def downgrade() -> None:
    """Delete the rows with the new value, then refuse the new values again."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        f"DELETE FROM feedback_event WHERE surface = {NEW_SURFACE} "
        f"OR target_type = {NEW_TARGET_TYPE}"
    )
    _set_lists(OLD_SURFACES, OLD_TARGET_TYPES)
