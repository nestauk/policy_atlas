"""Each process's share of the deployment limits follows the live worker count."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import delete, insert, text
from sqlalchemy.engine import Engine

from policy_atlas.core import limits
from policy_atlas.core.schema import worker
from policy_atlas.runtime.process import refresh_shares


@pytest.fixture
def workers(engine: Engine) -> Iterator[list[uuid.UUID]]:
    ids: list[uuid.UUID] = []
    yield ids
    with engine.begin() as conn:
        conn.execute(delete(worker).where(worker.c.worker_id.in_(ids)))
    limits.refresh(1)
    limits.install(limits.Limits())


def _add(engine: Engine, ids: list[uuid.UUID], *, age_s: float) -> None:
    worker_id = uuid.uuid4()
    ids.append(worker_id)
    with engine.begin() as conn:
        conn.execute(
            insert(worker).values(
                worker_id=worker_id,
                kind="worker",
                runs_walks=True,
                release=0,
                heartbeat_at=text(f"now() - interval '{age_s} seconds'"),
            )
        )


def test_a_refresh_counts_only_live_workers_and_resizes_the_share(
    engine: Engine, workers: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(limits.WIDEST_CALL_SITE, "standard", 1)
    limits.install(limits.Limits(standard_calls=12))
    before = refresh_shares(engine, lease_s=60)
    _add(engine, workers, age_s=0)
    _add(engine, workers, age_s=0)
    _add(engine, workers, age_s=600)
    live = refresh_shares(engine, lease_s=60)
    assert live == before + 2
    limiter = limits.model_limiter("standard")
    assert limiter is not None
    assert limiter.places == max(1, 12 // live)


@pytest.mark.parametrize(("limit", "widest"), [(12, 1), (13, 1), (20, 16)])
def test_two_processes_hold_at_most_the_limit_and_one_share_between_them(
    limit: int, widest: int
) -> None:
    """Each process sized for two live workers, every call wanting a place at once.

    As built a share is never below the tier's widest call site, so the two can
    pass the limit (20 and 16: 32 places) by at most one share.
    """
    places = limits.share(limit, 2, widest)
    processes = [limits.FairLimiter(places) for _ in range(2)]
    release = threading.Event()

    def call(limiter: limits.FairLimiter) -> None:
        with limiter.slot(uuid.uuid4()):
            release.wait(timeout=30)

    callers = [
        threading.Thread(target=call, args=(limiter,), daemon=True)
        for limiter in processes
        for _ in range(limit + 1)
    ]
    for caller in callers:
        caller.start()
    deadline = time.monotonic() + 10
    try:
        while any(limiter.in_flight < limiter.places for limiter in processes):
            assert time.monotonic() < deadline, "the places were not all taken"
            time.sleep(0.01)
        held = sum(limiter.in_flight for limiter in processes)
    finally:
        release.set()
        for caller in callers:
            caller.join(timeout=30)
    assert held == 2 * places
    assert held <= limit + places
