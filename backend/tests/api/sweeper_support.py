"""A process's worker for the lost-job sweep tests, with or without an unbroken heartbeat streak."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.engine import Engine

from policy_atlas.runtime.worker import Worker, WorkerConfig


@contextmanager
def sweeper(engine: Engine, *, streak: bool = True) -> Iterator[Worker]:
    """A registered worker (lease 60 s); with ``streak``, 100 s of unbroken heartbeats.

    Its row is deleted on exit.
    """
    clock = [1000.0]
    made = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=100, lease_s=60),
        execute=lambda _w, _c: None,
        clock=lambda: clock[0],
        heartbeat_engine=engine,
    )
    made.register()
    try:
        if streak:
            for _ in range(10):
                clock[0] += 10
                assert made.heartbeat()
        yield made
    finally:
        made.stop()
