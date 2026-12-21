"""Merge point: the run queue chain and the self-signup and feedback chain.

Both chains descend from ``e7b3a9c5d1f2``. The run queue chain passes through
the join ``2a16b6fcd0fe`` and ends at ``601c880dc411``. The other chain (``a9d2c4e6f8b1`` →
``a3d8e6f1b702`` → ``b9e2c4a7d613``) adds the self-signup switches, the typed
"Something else" use and the "No profession" choice on ``user_profile``, and the
``toc_section`` rating target on ``feedback_event``. They touch different
tables, so either order is safe and this revision only joins the heads. A
database already at either head reaches the other chain's work by upgrading
to head as usual.

This revision changes nothing, so ``compatible_with_previous`` is True; the
deploy path still follows the revisions it joins.

Revision ID: 0e70c4964544
Revises: 601c880dc411, b9e2c4a7d613
"""

from __future__ import annotations

revision = "0e70c4964544"
down_revision = ("601c880dc411", "b9e2c4a7d613")
branch_labels = None
depends_on = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True


def upgrade() -> None:
    """Do nothing: this revision only joins two heads."""


def downgrade() -> None:
    """Do nothing: this revision only joins two heads."""
