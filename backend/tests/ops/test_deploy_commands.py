"""The three one-off deploy commands: stop the runs, let them be taken again, take over old data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import Engine

from policy_atlas.core import events
from policy_atlas.core.schema import capability_run, deploy_state, event_log, worker
from policy_atlas.ops import deploy_resume, deploy_stop, takeover
from tests.api.org_support import make_task, seeded
from tests.helpers import delete_task_data, now, seed_walk


@pytest.fixture(autouse=True)
def _quiet(engine: Engine) -> Iterator[None]:
    """Other tests' active runs set aside before and after; the take-over's row, claims open."""

    def set_aside() -> None:
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.status.in_(("queued", "running", "paused")))
                .values(status="interrupted", ended_at=now())
            )
            conn.execute(worker.delete())
            conn.execute(deploy_state.delete())
            conn.execute(deploy_state.insert().values(id=1, no_claims=False))

    set_aside()
    yield
    set_aside()


def _row(engine: Engine, walk_id: uuid.UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(capability_run).where(capability_run.c.capability_run_id == walk_id)
        ).mappings().one()


def _no_claims(engine: Engine) -> bool:
    with engine.connect() as conn:
        return bool(
            conn.execute(text("SELECT no_claims FROM deploy_state WHERE id = 1")).scalar_one()
        )


def _tasks(engine: Engine, count: int) -> list[uuid.UUID]:
    with seeded(engine) as conn:
        return [make_task(conn, owner_user_id=f"owner-{uuid.uuid4()}") for _ in range(count)]


def _drop(engine: Engine, task_ids: list[uuid.UUID]) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.task_id.in_(task_ids))
            .values(status="interrupted", ended_at=now())
        )
        for task_id in task_ids:
            delete_task_data(conn, task_id)


# --- deploy_stop and deploy_resume ---------------------------------------------------


def test_deploy_stop_holds_claims_and_flags_every_active_run_a_cancel_wins(
    engine: Engine,
) -> None:
    tasks = _tasks(engine, 3)
    try:
        with engine.begin() as conn:
            waiting = seed_walk(conn, tasks[0], status="queued").walk_id
            paused = seed_walk(conn, tasks[1], status="paused").walk_id
            cancelled = seed_walk(conn, tasks[2], status="running").walk_id
            child = seed_walk(conn, tasks[2], status="running", parent=cancelled).walk_id
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == cancelled)
                .values(stop_reason="cancel")
            )
        assert deploy_stop.stop_runs(engine) == 2
        assert _no_claims(engine)
        assert [_row(engine, w)["stop_reason"] for w in (waiting, paused, cancelled, child)] == [
            "deploy",
            "deploy",
            "cancel",
            None,
        ]
    finally:
        _drop(engine, tasks)


def test_deploy_stop_waits_while_a_live_worker_holds_a_run_and_no_longer(engine: Engine) -> None:
    (task_id,) = _tasks(engine, 1)
    live = uuid.uuid4()
    clock = [0.0]
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock[0] += seconds

    try:
        with engine.begin() as conn:
            conn.execute(
                worker.insert().values(worker_id=live, kind="worker", runs_walks=True, release=0)
            )
            held = seed_walk(conn, task_id, status="running").walk_id
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == held)
                .values(claimed_by=live, fence=1)
            )
        # The wait runs out with the run still held.
        assert deploy_stop.wait_for_runs(engine, 12, clock=lambda: clock[0], sleep=sleep) == 1
        assert sum(slept) == 12
        # The run stops: the wait ends at once.
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == held)
                .values(status="interrupted", ended_at=now())
            )
        slept.clear()
        assert deploy_stop.wait_for_runs(engine, 600, clock=lambda: clock[0], sleep=sleep) == 0
        assert slept == []
    finally:
        _drop(engine, [task_id])


def test_deploy_stop_counts_a_run_held_by_the_lease_setting(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    (task_id,) = _tasks(engine, 1)
    quiet = uuid.uuid4()
    try:
        with engine.begin() as conn:
            conn.execute(
                worker.insert().values(
                    worker_id=quiet,
                    kind="worker",
                    runs_walks=True,
                    release=0,
                    heartbeat_at=now() - timedelta(seconds=30),
                )
            )
            held = seed_walk(conn, task_id, status="running").walk_id
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == held)
                .values(claimed_by=quiet, fence=1)
            )
        assert deploy_stop.held_runs(engine) == 1  # inside the default 60 s lease
        monkeypatch.setenv("LEASE_SECONDS", "20")
        assert deploy_stop.held_runs(engine) == 0
    finally:
        _drop(engine, [task_id])


def test_the_commands_read_only_the_database_url_and_exit_by_outcome(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert deploy_stop.main(["--wait", "0"]) == 1
    assert deploy_resume.main([]) == 1
    monkeypatch.setenv("DATABASE_URL", engine.url.render_as_string(hide_password=False))
    assert deploy_stop.main(["--wait", "0"]) == 0
    assert _no_claims(engine)
    assert deploy_resume.main([]) == 0
    assert not _no_claims(engine)


def test_the_commands_never_write_the_row_that_records_the_take_over(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(deploy_state.delete())
    with pytest.raises(RuntimeError, match="take-over has not run"):
        deploy_stop.stop_runs(engine)
    with pytest.raises(RuntimeError, match="take-over has not run"):
        deploy_resume.resume_claims(engine)
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(deploy_state)).scalar_one() == 0


def test_the_take_over_writes_its_row_once_and_a_second_run_changes_nothing(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(deploy_state.delete())
    takeover.take_over(engine)
    second = takeover.take_over(engine)
    assert set(second.values()) == {0}
    with engine.connect() as conn:
        assert conn.execute(select(deploy_state.c.id, deploy_state.c.no_claims)).tuples().all() == [
            (1, False)
        ]


# --- takeover ----------------------------------------------------------------------


def _event(conn: Any, task_id: uuid.UUID, event_type: str, payload: dict[str, Any]) -> Any:
    event_id = events.append(
        conn, task_id=task_id, run_id=None, event_type=event_type, payload=payload
    )
    events.flush(conn)
    return conn.execute(
        select(event_log.c.sequence).where(event_log.c.event_id == event_id)
    ).scalar_one(), event_id


def _events_of(engine: Engine, task_id: uuid.UUID, event_type: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(event_log.c.payload)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.event_type == event_type)
            ).scalars()
        )


def test_takeover_brings_each_kind_of_old_shape_data_into_the_queue_and_twice_is_safe(
    engine: Engine,
) -> None:
    from tests.theory_of_change.test_walks import seed_toc

    tasks = _tasks(engine, 5)
    toc_task, _plan_row = seed_toc(engine)
    owners: dict[uuid.UUID, str] = {}
    try:
        with engine.begin() as conn:
            for task_id in tasks:
                owners[task_id] = conn.execute(
                    text("SELECT owner_user_id FROM task WHERE task_id = :t"), {"t": task_id}
                ).scalar_one()
            # A running walk and its running child, as a deploy found them.
            running = seed_walk(conn, tasks[0], status="running").walk_id
            running_child = seed_walk(conn, tasks[0], status="running", parent=running).walk_id
            # A walk an answer moved to running, claimed, with no progress since.
            claimed = seed_walk(conn, tasks[1], status="running", plan_id=uuid.uuid4()).walk_id
            _seq, requested = _event(
                conn, tasks[1], "continuation.requested",
                {"capability_run_id": str(claimed), "decision_event_id": str(uuid.uuid4())},
            )
            _event(
                conn, tasks[1], "continuation.claimed",
                {
                    "capability_run_id": str(claimed),
                    "requested_event_id": str(requested),
                    "decision_event_id": "d-1",
                },
            )
            # A paused walk, left alone.
            paused = seed_walk(conn, tasks[2], status="paused").walk_id
            # A paused walk whose answer nobody picked up.
            answered = seed_walk(conn, tasks[3], status="paused").walk_id
            _seq, unclaimed = _event(
                conn, tasks[3], "continuation.requested",
                {"capability_run_id": str(answered), "decision_event_id": "d-2"},
            )
            # A walk the migration ended, with no event.
            silent = seed_walk(conn, tasks[4], status="interrupted", ended_at=now()).walk_id
            # Two checks of one mode that waited as events.
            for links in (["a"], ["b", "a"]):
                _event(
                    conn, toc_task, "toc.check_queued",
                    {"links": links, "mode": "new_items", "studies": {}, "by": "someone"},
                )

        counts = takeover.take_over(engine)

        assert counts["interrupted"] >= 2 and counts["checks_queued"] >= 1
        assert (_row(engine, running)["status"], _row(engine, running_child)["status"]) == (
            "interrupted",
            "interrupted",
        )
        interrupted = {
            p["capability_run_id"] for p in _events_of(engine, tasks[0], "run.interrupted")
        }
        assert interrupted == {str(running), str(running_child)}

        again = _row(engine, claimed)
        assert again["status"] == "queued"
        assert again["queue_payload"]["continuation"] == {
            "requested_event_id": str(requested),
            "decision_event_id": "d-1",
            "by": owners[tasks[1]],
        }
        assert again["queue_payload"]["agent"] is True
        assert again["queue_payload"]["plan_id"] == str(again["plan_id"])

        assert _row(engine, paused)["status"] == "paused"

        picked_up = _row(engine, answered)
        assert picked_up["status"] == "queued"
        assert picked_up["queue_payload"]["continuation"]["requested_event_id"] == str(unclaimed)
        assert picked_up["queue_payload"]["continuation"]["by"] == owners[tasks[3]]

        assert _events_of(engine, tasks[4], "run.interrupted") == [
            {"capability_run_id": str(silent)}
        ]

        with engine.connect() as conn:
            check = conn.execute(
                text(
                    "SELECT cr.status, es.context FROM capability_run cr "
                    "JOIN evidence_scope es ON es.evidence_scope_id = cr.evidence_scope_id "
                    "WHERE cr.task_id = :t"
                ),
                {"t": toc_task},
            ).one()
        assert check.status == "queued"
        assert check.context["links"] == ["a", "b"] and check.context["mode"] == "new_items"

        assert takeover.take_over(engine) == dict.fromkeys(counts, 0)

        # Later, the new release holds a check behind that queued check run; a
        # takeover run then leaves it where it is.
        from policy_atlas.api.toc_start import queue_check, queued_link_ids

        with engine.begin() as conn:
            active = conn.execute(
                select(capability_run.c.capability_run_id)
                .where(capability_run.c.task_id == toc_task)
                .where(capability_run.c.status == "queued")
            ).scalar_one()
            queue_check(
                conn, task_id=toc_task, walk_id=active, link_ids=["c"], mode="find_more",
                studies=None, user_id="someone",
            )
        assert takeover.take_over(engine) == dict.fromkeys(counts, 0)
        with engine.connect() as conn:
            assert queued_link_ids(conn, toc_task) == ["c"]
            assert conn.execute(
                select(func.count())
                .select_from(capability_run)
                .where(capability_run.c.task_id == toc_task)
            ).scalar_one() == 1
    finally:
        _drop(engine, [*tasks, toc_task])
