"""What one process needs to run walks, built once at start.

The API builds it in its lifespan; a separate worker process builds the same
thing at its start. Building it also puts the settings that shape every walk
in force for the process: the shared limits and the event notice switch.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from policy_atlas.api.deps import runner_backends_for
from policy_atlas.api.settings import Settings
from policy_atlas.core import events, limits
from policy_atlas.runtime.runner import RunnerBackends


@dataclass(frozen=True)
class WalkRuntime:
    """The process's means of running walks.

    Attributes:
        engine: The database engine (its pool of connections).
        executor: The walk executor: one thread per walk, ``run_executor_max`` wide.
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
    engine = create_engine(
        settings.database_url,
        pool_pre_ping=True,
        hide_parameters=True,  # keep bound values (user text) out of error logs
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
    return WalkRuntime(engine=engine, executor=executor, backends=backends)
