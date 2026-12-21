"""Who holds runs: the queries the worker, the queue and the deploy commands share.

A worker "holds" a run while the run is ``running`` with its id in
``claimed_by`` and the worker's heartbeat is younger than the lease (the
``LEASE_SECONDS`` setting). A deploy stops new claims by setting
``no_claims`` on the one row of ``deploy_state``. The first deploy's take-over
(``ops/takeover.py``) writes that row; until then nothing holds claims.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Connection

#: A worker row ``w`` whose heartbeat is younger than ``:lease`` seconds.
LIVE_WORKER = "w.heartbeat_at > now() - make_interval(secs => :lease)"
#: Parentless runs that are running under a live lease: what the ceiling counts.
LIVE_RUNS_SQL = f"""
    SELECT count(*) FROM capability_run r
    WHERE r.parent_capability_run_id IS NULL AND r.status = 'running'
      AND EXISTS (SELECT 1 FROM worker w WHERE w.worker_id = r.claimed_by AND {LIVE_WORKER})
"""
#: Whether a live worker that runs walks exists.
WALK_WORKER_SQL = f"EXISTS (SELECT 1 FROM worker w WHERE w.runs_walks AND {LIVE_WORKER})"


def live_runs(conn: Connection, *, lease_s: float) -> int:
    """How many parentless runs a live worker holds.

    Args:
        conn: Open database connection.
        lease_s: How old a heartbeat may be and still count as live.

    Returns:
        The count.
    """
    return int(conn.execute(text(LIVE_RUNS_SQL), {"lease": lease_s}).scalar_one())


def claims_held(conn: Connection) -> bool:
    """Whether a deploy holds all claims (``deploy_state.no_claims``; no row: no)."""
    return bool(
        conn.execute(text("SELECT no_claims FROM deploy_state WHERE id = 1")).scalar_one_or_none()
    )


def hold_claims(conn: Connection, *, held: bool) -> None:
    """Set whether workers may take runs (``deploy_state.no_claims``), in the caller's transaction.

    It never writes the row itself: the row is the record that the first
    deploy's take-over ran, which the deploy's path check reads.

    Args:
        conn: A connection inside a transaction.
        held: ``True`` stops new claims; ``False`` lets workers claim again.

    Raises:
        RuntimeError: ``deploy_state`` has no row: the take-over has not run.
    """
    changed = conn.execute(
        text("UPDATE deploy_state SET no_claims = :held, updated_at = now() WHERE id = 1"),
        {"held": held},
    ).rowcount
    if not changed:
        raise RuntimeError("deploy_state has no row: the first deploy's take-over has not run")
