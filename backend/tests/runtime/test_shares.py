"""Each process's share of the deployment limits follows the live worker count."""

from __future__ import annotations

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
