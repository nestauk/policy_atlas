"""Merge point: the in-app feedback chain and dev's feature access revision.

``b1d5e8a37c94`` joined the in-app feedback chain to dev at ``d4e7a2c9f1b6``.
Dev then added ``4a1927bf42cf`` (``feature_access`` and ``feature_default``)
after ``d4e7a2c9f1b6``, which made a second head. The feature tables and the
feedback tables are disjoint, so either order is safe and this revision only
joins the heads. A database already at either head reaches the other one's
work by upgrading to head as usual.

Revision ID: 974c52e17e31
Revises: b1d5e8a37c94, 4a1927bf42cf
"""

from __future__ import annotations

revision = "974c52e17e31"
down_revision = ("b1d5e8a37c94", "4a1927bf42cf")
branch_labels = None
depends_on = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True


def upgrade() -> None:
    """Do nothing: this revision only joins two heads."""


def downgrade() -> None:
    """Do nothing: this revision only joins two heads."""
