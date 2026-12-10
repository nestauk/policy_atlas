"""Merge point: the in-app feedback chain and dev's invite-link revision.

``974c52e17e31`` joined the in-app feedback chain to dev at ``4a1927bf42cf``,
and ``a7e3c5d9b1f4`` (the use outcome and the follow-up) came after it. Dev
then added ``9c5cdd050525`` (``invite_link``, ``invite_link_cohort`` and two
``waitlist_entry`` columns) after ``4a1927bf42cf``, which made a second head.
The invite-link tables and the feedback tables are disjoint, so either order
is safe and this revision only joins the heads. A database already at either
head reaches the other one's work by upgrading to head as usual.

Revision ID: 1d7e5f7d0243
Revises: a7e3c5d9b1f4, 9c5cdd050525
"""

from __future__ import annotations

revision = "1d7e5f7d0243"
down_revision = ("a7e3c5d9b1f4", "9c5cdd050525")
branch_labels = None
depends_on = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True


def upgrade() -> None:
    """Do nothing: this revision only joins two heads."""


def downgrade() -> None:
    """Do nothing: this revision only joins two heads."""
