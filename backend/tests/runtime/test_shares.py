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


#: The lease the refreshes below count live heartbeats by.
_LEASE_S = 60


@pytest.fixture
def one_live_worker(
    engine: Engine, workers: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> limits.FairLimiter:
    """This process alone in the worker table, its standard-tier limiter sized for 1 worker."""
    with engine.begin() as conn:
        conn.execute(delete(worker))
    monkeypatch.setitem(limits.WIDEST_CALL_SITE, "standard", 1)
    limits.install(limits.Limits(standard_calls=12))
    _add(engine, workers, age_s=0)
    assert refresh_shares(engine, lease_s=_LEASE_S) == 1
    limiter = limits.model_limiter("standard")
    assert limiter is not None
    assert limiter.places == 12
    return limiter


def _age(engine: Engine, worker_id: uuid.UUID, seconds: float) -> None:
    with engine.begin() as conn:
        conn.execute(
            worker.update()
            .where(worker.c.worker_id == worker_id)
            .values(heartbeat_at=text(f"now() - interval '{seconds} seconds'"))
        )


def test_a_refresh_after_a_worker_joins_halves_the_share_and_after_its_lease_gives_it_back(
    engine: Engine, workers: list[uuid.UUID], one_live_worker: limits.FairLimiter
) -> None:
    _add(engine, workers, age_s=0)
    refresh_shares(engine, lease_s=_LEASE_S)
    assert one_live_worker.places == 6
    _age(engine, workers[-1], _LEASE_S + 1)
    refresh_shares(engine, lease_s=_LEASE_S)
    assert one_live_worker.places == 12


def test_a_dead_worker_keeps_the_living_below_the_limit_until_its_lease_runs_out(
    engine: Engine, workers: list[uuid.UUID], one_live_worker: limits.FairLimiter
) -> None:
    """After a death the living stay at the smaller share: under the limit, never over it."""
    _add(engine, workers, age_s=0)
    refresh_shares(engine, lease_s=_LEASE_S)
    _age(engine, workers[-1], _LEASE_S - 5)
    refresh_shares(engine, lease_s=_LEASE_S)
    assert one_live_worker.places == 6


def test_until_the_others_refresh_a_joining_worker_passes_the_limit_by_its_own_share_only(
    engine: Engine, workers: list[uuid.UUID], one_live_worker: limits.FairLimiter
) -> None:
    """The joiner counts itself at its first refresh; the other still holds the share for 1.

    One process plays both: its places before the joiner's row are the older
    process's (not yet refreshed), its places after the refresh are the joiner's.
    """
    older = one_live_worker.places
    _add(engine, workers, age_s=0)
    refresh_shares(engine, lease_s=_LEASE_S)
    joiner = one_live_worker.places
    assert (older, joiner) == (12, 6)
    assert older + joiner == 12 + joiner > 12
