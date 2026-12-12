"""in-app feedback: a rating on a section of a theory-of-change report

Upgrade
    Adds the target type ``toc_section`` to the closed list of
    ``feedback_event``. No new kind, surface or column. No existing row
    changes. A CHECK cannot be changed, so it is dropped and created again.

Downgrade
    Deletes each ``feedback_event`` row that has the new target type, then
    brings back the old list. That data is lost.

The value list below is a frozen copy of ``FEEDBACK_TARGET_TYPES`` in
``core/schema.py`` before this revision. A later change to the list needs its
own revision.

Revision ID: b9e2c4a7d613
Revises: a3d8e6f1b702
Create Date: 2026-12-10 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "b9e2c4a7d613"
down_revision: str | Sequence[str] | None = "a3d8e6f1b702"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The release before never writes ``toc_section`` and answers a record of a type it
#: does not know with a 404, so it runs on this schema.
compatible_with_previous = True

OLD_TARGET_TYPES = (
    "'document', 'run', 'report', 'claim', 'task', "
    "'chat_answer', 'section', 'finding', 'toc_link', 'assessment', 'source'"
)
NEW_TARGET_TYPE = "'toc_section'"


def _set_target_types(target_types: str) -> None:
    """Replace the target type CHECK of ``feedback_event``.

    Args:
        target_types: The permitted target types, as the SQL text of a value list.
    """
    name = "ck_feedback_event_target_type"
    op.drop_constraint(name, "feedback_event", type_="check")
    op.create_check_constraint(name, "feedback_event", f"target_type IN ({target_types})")


def upgrade() -> None:
    """Accept the new target type."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _set_target_types(f"{OLD_TARGET_TYPES}, {NEW_TARGET_TYPE}")


def downgrade() -> None:
    """Delete the rows with the new target type, then refuse it again."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"DELETE FROM feedback_event WHERE target_type = {NEW_TARGET_TYPE}")
    _set_target_types(OLD_TARGET_TYPES)
