"""Stop the runs before a full-stop deploy.

Run as ``python -m policy_atlas.ops.deploy_stop --wait <seconds>``.

What it does, in plain words: it tells every worker to take no new run (the
one row of ``deploy_state`` gets ``no_claims = true``), and it marks every run
that is waiting, running or paused with the stop flag ``deploy``, unless the
run was already cancelled. A running run sees the flag at the end of its
current step and stops there. The command then waits until no run is held
by a live worker, or until ``--wait`` seconds have passed, and exits 0 either
way: the deploy script stops the processes next.

It needs only ``DATABASE_URL``. It runs from the new image against the
database of the release before, so it touches nothing but
``deploy_state`` and the ``status`` and ``stop_reason`` columns of
``capability_run`` (and reads the workers' heartbeats).
"""

from __future__ import annotations

import argparse
import os
import time
from collections.abc import Callable, Sequence

import structlog
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from policy_atlas.core import run_status
from policy_atlas.core.logging import configure_logging

log = structlog.get_logger()

#: How long a run stays its worker's after the worker's last heartbeat (the
#: default of the ``LEASE_SECONDS`` setting).
LEASE_S = 60.0
#: Seconds between two looks while waiting.
POLL_S = 5.0

_HELD = text(
    """
    SELECT count(*) FROM capability_run r
    WHERE r.parent_capability_run_id IS NULL AND r.status = 'running'
      AND EXISTS (
        SELECT 1 FROM worker w
        WHERE w.worker_id = r.claimed_by
          AND w.heartbeat_at > now() - make_interval(secs => :lease)
      )
    """
)


def engine_from_environment() -> Engine:
    """The database engine from ``DATABASE_URL``, the one setting these commands read.

    Raises:
        RuntimeError: ``DATABASE_URL`` is not set.
    """
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return create_engine(url, hide_parameters=True)


def stop_runs(engine: Engine) -> int:
    """Hold all claims and set the ``deploy`` stop flag on every active run.

    A run that already has the ``cancel`` flag keeps it: a cancel wins.

    Args:
        engine: Database engine.

    Returns:
        How many runs got the flag.
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO deploy_state (id, no_claims) VALUES (1, true) "
                "ON CONFLICT (id) DO UPDATE SET no_claims = true, updated_at = now()"
            )
        )
        return conn.execute(
            text(
                "UPDATE capability_run SET stop_reason = 'deploy' "
                "WHERE parent_capability_run_id IS NULL "
                f"AND status IN {run_status.sql_list(run_status.ACTIVE)} AND stop_reason IS NULL"
            )
        ).rowcount


def held_runs(engine: Engine) -> int:
    """How many runs a live worker still holds."""
    with engine.connect() as conn:
        return int(conn.execute(_HELD, {"lease": LEASE_S}).scalar_one())


def wait_for_runs(
    engine: Engine,
    seconds: float,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Wait until no run is held by a live worker, or until ``seconds`` pass.

    Args:
        engine: Database engine.
        seconds: The longest wait.
        clock: A monotonic clock (tests pass their own).
        sleep: Waits between looks (tests pass their own).

    Returns:
        The runs still held when the wait ended (0 when every run stopped).
    """
    deadline = clock() + seconds
    while True:
        held = held_runs(engine)
        if held == 0 or clock() >= deadline:
            return held
        sleep(min(POLL_S, max(0.0, deadline - clock())))


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command.

    Args:
        argv: Command-line arguments without the program name.

    Returns:
        0 on success (also when the wait ran out), 1 on any failure.
    """
    configure_logging()
    parser = argparse.ArgumentParser(description="Stop the runs before a full-stop deploy.")
    parser.add_argument("--wait", type=float, required=True, help="the longest wait, in seconds")
    arguments = parser.parse_args(argv)
    try:
        engine = engine_from_environment()
        try:
            flagged = stop_runs(engine)
            log.info("deploy_stop.flagged", runs=flagged)
            held = wait_for_runs(engine, arguments.wait)
        finally:
            engine.dispose()
    except Exception as error:  # noqa: BLE001 - the command must return a failure status
        # The class names the cause; the message could carry the database URL.
        log.error("deploy_stop.failed", error_class=type(error).__name__)
        return 1
    log.info("deploy_stop.done", flagged=flagged, still_held=held)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
