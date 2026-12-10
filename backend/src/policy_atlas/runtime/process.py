"""What one process needs to run walks, built once at start.

The API builds it in its lifespan; a separate worker process builds the same
thing at its start. Building it also puts the settings that shape every walk
in force for the process: the shared limits and the event notice switch.
"""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import structlog
from sqlalchemy import text
from sqlalchemy.engine import Engine

from policy_atlas.api.deps import runner_backends_for
from policy_atlas.api.settings import Settings
from policy_atlas.core import db, events, limits, tick_store
from policy_atlas.runtime import fencing
from policy_atlas.runtime.runner import RunnerBackends
from policy_atlas.runtime.task_protection import TaskProtection
from policy_atlas.runtime.worker import Worker, WorkerConfig

log = structlog.get_logger()

#: Processes whose heartbeat is younger than the lease: each takes a share of
#: every deployment-wide limit (model calls, search pacing).
_LIVE_WORKERS = text(
    "SELECT count(*) FROM worker WHERE heartbeat_at > now() - make_interval(secs => :lease)"
)


@dataclass(frozen=True)
class WalkRuntime:
    """The process's means of running walks.

    Attributes:
        engine: The database engine (its pool of connections).
        executor: A small pool for work the API runs off the request that is not a
            walk (the Theory of change review); walks run on the worker.
        backends: The model, search and fetch backends, built once and shared by
            the walks this process starts itself.
    """

    engine: Engine
    executor: ThreadPoolExecutor
    backends: RunnerBackends


def build_runtime(settings: Settings) -> WalkRuntime:
    """Build what a process needs to run walks, and put its limits in force.

    Args:
        settings: The process's settings, already read and checked at start.

    Returns:
        The engine, the walk executor and the backends. The caller shuts the
        executor down and disposes of the engine when the process stops.
    """
    limits.install(settings.limits)
    events.configure(notify=settings.events_notify)
    fencing.configure(write_wait_s=settings.step_end_write_wait_seconds)
    # Imported here: the run queue's module reaches the API routers.
    from policy_atlas.api import run_queue

    run_queue.configure(ceiling=settings.run_ceiling, lease_s=settings.lease_seconds)
    # Bound values (user text) are kept out of error logs; each session runs
    # with the connect, lock and idle-in-transaction limits.
    engine = db.create(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
    )
    executor = ThreadPoolExecutor(
        max_workers=settings.run_executor_max,
        thread_name_prefix="policy-atlas-walk",
    )
    backends = runner_backends_for(
        engine, ingest_mode=settings.ingest_mode, ingest_queue_url=settings.ingest_queue_url
    )
    # The process's tick writer copies its walks' live progress to the database.
    tick_store.install(
        settings.database_url, notify=settings.events_notify, start=settings.worker_loop
    )
    if settings.worker_loop:
        _start_share_refresh(
            engine, every_s=settings.heartbeat_seconds, lease_s=settings.lease_seconds
        )
    return WalkRuntime(engine=engine, executor=executor, backends=backends)


def build_worker(
    runtime: WalkRuntime,
    settings: Settings,
    *,
    kind: str,
    runs_walks: bool,
    worker_id: uuid.UUID | None = None,
) -> Worker:
    """Build this process's worker over its runtime (not yet registered or started).

    Args:
        runtime: What :func:`build_runtime` built.
        settings: The process settings.
        kind: ``api`` for the worker inside the API process, ``worker`` for a
            worker process.
        runs_walks: Whether it takes runs (``False`` for an API process in
            ``service`` mode, which only keeps its heartbeat row).
        worker_id: The worker's id; a new one by default.

    Returns:
        The worker; the caller registers, starts and stops it.
    """
    from policy_atlas.api.run_queue import execute_claim

    return Worker(
        runtime.engine,
        WorkerConfig.from_settings(settings),
        execute=lambda worker, claim: execute_claim(
            worker, claim, backends=runtime.backends, run_resume=settings.run_resume
        ),
        kind=kind,
        runs_walks=runs_walks,
        worker_id=worker_id,
        # Only the worker service may protect its task (its role holds the
        # right); the API is stopped and started by deploys as before.
        protection=TaskProtection.from_environment() if kind == "worker" else None,
    )


def refresh_shares(engine: Engine, *, lease_s: float) -> int:
    """Count the live processes and resize this process's shares of the deployment limits.

    Args:
        engine: The database engine.
        lease_s: How old a heartbeat may be and still count as live.

    Returns:
        The live processes counted.
    """
    with engine.connect() as conn:
        live = int(conn.execute(_LIVE_WORKERS, {"lease": lease_s}).scalar_one())
    limits.refresh(live)
    return live


def _start_share_refresh(engine: Engine, *, every_s: float, lease_s: float) -> None:
    """Refresh the shares and publish the queue's load, on a timer that lives with the process."""
    from policy_atlas.api import run_queue

    def loop() -> None:
        while True:
            try:
                refresh_shares(engine, lease_s=lease_s)
            except Exception as exc:  # noqa: BLE001 - the last count stands until the next
                log.warning("limits.refresh_failed", error=type(exc).__name__)
            try:
                run_queue.publish_load(engine, lease_s=lease_s)
            except Exception as exc:  # noqa: BLE001 - the next tick publishes again
                log.warning("metrics.load_failed", error=type(exc).__name__)
            time.sleep(every_s)

    threading.Thread(target=loop, name="policy-atlas-shares", daemon=True).start()
