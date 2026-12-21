"""Merge point: the in-app feedback chain and the dev chain.

Both chains hang off ``a3c9e1f7b2d4``. The in-app feedback chain
(``a4c7e19d5b32`` → ``f6c9d3a51b28``) adds ``feedback_event``,
``missing_paper_resolution`` and ``user_profile``. The dev chain
(``6727acd9234c`` → ``d4e7a2c9f1b6``) adds the announcement tables, the
options-scoping read and baseline tables, the option assessment and the scoping
report, and changes ``app_user``, ``option`` and ``task_source_snapshot``. They
touch disjoint tables, so either order is safe and this revision only joins the
heads. A database already at either head reaches the other chain's work by
upgrading to head as usual.

Revision ID: b1d5e8a37c94
Revises: f6c9d3a51b28, d4e7a2c9f1b6
"""

from __future__ import annotations

revision = "b1d5e8a37c94"
down_revision = ("f6c9d3a51b28", "d4e7a2c9f1b6")
branch_labels = None
depends_on = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True


def upgrade() -> None:
    """Do nothing: this revision only joins two heads."""


def downgrade() -> None:
    """Do nothing: this revision only joins two heads."""
