"""Merge point: the run queue chain and the in-app feedback chain.

Both chains hang off ``9c5cdd050525``. The run queue chain (``216c9b734c10``
→ ``9ec018bbe334``) lets runs wait in a queue and be taken by workers, adds
the live-tick, model-job, token-day, deploy-state and worker tables, the step
and slot columns on ``runs`` and two findings indexes. The in-app feedback
chain (``a7e3c5d9b1f4`` → ``e7b3a9c5d1f2``, joined at ``1d7e5f7d0243``) adds
the feedback tables and the ``trace_id`` column on ``runs``. They touch
different tables and different columns of ``runs``, so either order is safe
and this revision only joins the heads. A database already at either head
reaches the other chain's work by upgrading to head as usual.

This revision changes nothing, so ``compatible_with_previous`` is True; the
deploy path still follows the revisions it joins.

Revision ID: 2a16b6fcd0fe
Revises: 9ec018bbe334, e7b3a9c5d1f2
"""

from __future__ import annotations

revision = "2a16b6fcd0fe"
down_revision = ("9ec018bbe334", "e7b3a9c5d1f2")
branch_labels = None
depends_on = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = True


def upgrade() -> None:
    """Do nothing: this revision only joins two heads."""


def downgrade() -> None:
    """Do nothing: this revision only joins two heads."""
