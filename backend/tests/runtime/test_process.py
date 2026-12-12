"""A process's walk runtime: closing it stops what building it started."""

from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from policy_atlas.api.dev_issuer import init
from policy_atlas.api.settings import Settings
from policy_atlas.core import limits, tick_store
from policy_atlas.core.liveness import tick_hub
from policy_atlas.core.schema import live_tick
from policy_atlas.runtime.process import build_runtime
from tests.api.test_sse import _owned_seed
from tests.helpers import delete_task_data, seed_walk


def test_closing_stops_the_share_refresh_and_writes_the_last_ticks(
    engine: Engine, tmp_path: Path
) -> None:
    settings = Settings(
        "http://dev-issuer.local",
        "process-test",
        None,
        init(tmp_path / "issuer"),
        "http://app.example.test",
        os.environ["DATABASE_URL"],
        worker_loop=True,
        heartbeat_seconds=600.0,
    )
    task_id, _ = _owned_seed(engine, "owner-process")
    try:
        with engine.begin() as conn:
            walk = seed_walk(conn, task_id, capability="evidence_search", status="running").walk_id
        runtime = build_runtime(settings)
        assert runtime.refresh is not None and runtime.refresh.is_alive()
        tick_hub.begin_run(task_id, walk)
        tick_hub.publish_tick(task_id, stage="acquire", activity="The last line")

        runtime.close()

        assert not runtime.refresh.is_alive()
        with engine.connect() as conn:
            stored = conn.execute(
                select(func.count()).select_from(live_tick).where(
                    live_tick.c.capability_run_id == walk
                )
            ).scalar_one()
        assert stored == 1
        tick_store.flush()  # the writer is gone: nothing to do, no error
    finally:
        tick_hub.end_run(task_id, walk)
        limits.install(limits.Limits())
        with engine.begin() as conn:
            delete_task_data(conn, task_id)
