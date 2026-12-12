"""What follows a walk is stored with the walk's end: a worker that dies after it loses nothing."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from policy_atlas.api import toc_start
from policy_atlas.api.run_queue import execute_claim, queue_run
from policy_atlas.core.schema import (
    capability_run,
    deploy_state,
    event_log,
    option,
    task,
    task_plan,
    worker,
)
from policy_atlas.runtime import fencing, runner
from policy_atlas.runtime.capability_registry import latest_approved_plan_row
from policy_atlas.runtime.worker import Worker, WorkerConfig
from tests.helpers import delete_task_data, now, run_queued, seed_walk


class _Killed(BaseException):
    """The worker's process ends here: nothing after this point runs."""


@pytest.fixture(autouse=True)
def _quiet_queue(engine: Engine) -> Iterator[None]:
    """Other tests' waiting runs and worker rows set aside; claims open."""
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.status.in_(("queued", "running")))
            .values(status="interrupted", ended_at=now())
        )
        conn.execute(worker.delete())
        conn.execute(deploy_state.delete())
    yield


@pytest.fixture
def walks(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Walks that end at once through the runner's own end.

    ``first`` sets how the next walk ends (``status``, ``follow_on``) and
    whether its worker dies just after the end commits (``kill``). Every
    walk's id is recorded in ``walked``.
    """
    state: dict[str, Any] = {"walked": [], "status": "succeeded", "follow_on": None, "kill": False}

    def walk(engine: Engine, **kwargs: Any) -> Any:
        state["walked"].append(kwargs["capability_run_id"])
        outcome = runner._finish_run(
            engine,
            [],
            [],
            status=state["status"],
            capability_run_id=kwargs["capability_run_id"],
            task_id=kwargs["task_id"],
            follow_on=state["follow_on"],
        )
        if state["kill"]:
            state["kill"] = False
            raise _Killed
        state["status"], state["follow_on"] = "succeeded", None
        return outcome

    monkeypatch.setattr(runner, "run_plan", walk)
    return state


def _first_worker_dies_after_its_walk(engine: Engine, walks: dict[str, Any]) -> uuid.UUID:
    """A worker claims the waiting run, its walk ends, and the worker dies at once."""
    first = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=100),
        execute=lambda _w, _c: None,
        heartbeat_engine=engine,
    )
    first.register()
    try:
        claim = first.claim()
        assert claim is not None
        walks["kill"] = True
        with fencing.holding(claim.held), pytest.raises(_Killed):
            execute_claim(first, claim, backends=None, run_resume=False)
    finally:
        first.stop(remove=False)
    return claim.capability_run_id


def _second_worker_runs_what_waits(engine: Engine, task_id: uuid.UUID) -> None:
    second = Worker(
        engine,
        WorkerConfig(cap=1, ceiling=100),
        execute=lambda w, c: execute_claim(w, c, backends=None, run_resume=False),
        heartbeat_engine=engine,
    )
    second.register()
    try:
        run_queued(second, task_id)
    finally:
        second.stop()


def _runs(engine: Engine, task_id: uuid.UUID) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(
                    capability_run.c.capability_run_id,
                    capability_run.c.status,
                    capability_run.c.start_surface,
                )
                .where(capability_run.c.task_id == task_id)
                .where(capability_run.c.parent_capability_run_id.is_(None))
                .order_by(capability_run.c.started_at)
            )
        )


def _queue_first(engine: Engine, task_id: uuid.UUID, scope_id: Any, plan_row: Any) -> uuid.UUID:
    with engine.begin() as conn:
        return queue_run(
            conn,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan_row=plan_row,
            started_by="owner-1",
            start_surface="start",
        )


def _assert_follow_on_survives_and_runs(
    engine: Engine, walks: dict[str, Any], task_id: uuid.UUID
) -> None:
    first = _first_worker_dies_after_its_walk(engine, walks)
    after_death = _runs(engine, task_id)
    assert after_death[0].capability_run_id == first
    assert after_death[0].status in ("succeeded", "failed")
    assert [(r.status, r.start_surface) for r in after_death[1:]] == [("queued", "follow_on")]
    follow_on = after_death[1].capability_run_id
    _second_worker_runs_what_waits(engine, task_id)
    assert follow_on in walks["walked"]


# --- each follow-on ------------------------------------------------------------


def test_the_check_after_a_theory_of_change_draft_survives_the_worker_dying(
    engine: Engine, walks: dict[str, Any]
) -> None:
    from tests.theory_of_change.test_walks import seed_toc

    task_id, plan_row = seed_toc(engine)
    try:
        _queue_first(engine, task_id, plan_row["evidence_scope_id"], plan_row)
        _assert_follow_on_survives_and_runs(engine, walks, task_id)
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_a_check_that_waited_behind_a_walk_survives_the_worker_dying(
    engine: Engine, walks: dict[str, Any]
) -> None:
    from tests.theory_of_change.test_walks import seed_toc

    task_id, plan_row = seed_toc(engine)
    try:
        first = _queue_first(engine, task_id, plan_row["evidence_scope_id"], plan_row)
        with engine.begin() as conn:
            toc_start.queue_check(
                conn, task_id=task_id, walk_id=first, link_ids=["l1"], mode="new_items",
                studies=None, user_id="owner-1",
            )
        # The draft fails: no check follows it, but the one that waited is queued.
        walks["status"] = "failed"
        _assert_follow_on_survives_and_runs(engine, walks, task_id)
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_a_check_queued_behind_a_walk_after_its_claim_runs_after_a_deploy_hand_back(
    engine: Engine, walks: dict[str, Any]
) -> None:
    from policy_atlas.api.run_queue import release_for_deploy
    from tests.theory_of_change.test_walks import seed_toc

    task_id, plan_row = seed_toc(engine)
    try:
        first = _queue_first(engine, task_id, plan_row["evidence_scope_id"], plan_row)
        holder = Worker(
            engine, WorkerConfig(cap=1, ceiling=100), execute=lambda _w, _c: None,
            heartbeat_engine=engine,
        )
        holder.register()
        try:
            claim = holder.claim()
            assert claim is not None
            with engine.begin() as conn:
                toc_start.queue_check(
                    conn, task_id=task_id, walk_id=first, link_ids=["l1"], mode="new_items",
                    studies=None, user_id="owner-1",
                )
            with fencing.holding(claim.held):
                release_for_deploy(engine, claim, run_resume=True)
        finally:
            holder.stop()
        # The resumed draft fails: no check follows it, but the one that waited is queued.
        walks["status"] = "failed"
        second = Worker(
            engine, WorkerConfig(cap=1, ceiling=100),
            execute=lambda w, c: execute_claim(w, c, backends=None, run_resume=True),
            heartbeat_engine=engine,
        )
        second.register()
        try:
            run_queued(second, task_id)
        finally:
            second.stop()
        runs = _runs(engine, task_id)
        assert [(r.status, r.start_surface) for r in runs] == [
            ("failed", "start"),
            ("succeeded", "follow_on"),
        ]
        assert runs[1].capability_run_id in walks["walked"]
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_the_longlist_after_a_baseline_survives_the_worker_dying(
    engine: Engine, walks: dict[str, Any]
) -> None:
    from tests.runtime.test_baseline_gate import (
        insert_scoping_plan_row,
        scoping_plan,
        seed_scoping_task,
    )

    task_id, scope_id = seed_scoping_task(engine)
    try:
        insert_scoping_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=scoping_plan())
        with engine.connect() as conn:
            plan_row = latest_approved_plan_row(conn, task_id)
        _queue_first(engine, task_id, scope_id, plan_row)
        walks["follow_on"] = "longlist"
        _assert_follow_on_survives_and_runs(engine, walks, task_id)
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)


def test_the_assessment_after_a_longlist_survives_the_worker_dying_and_no_limit_refuses_it(
    engine: Engine, walks: dict[str, Any]
) -> None:
    """The unattended assessment is stored through the queue, though its owner is at
    the limit for each person: a follow-on is never refused by it."""
    from tests.api.test_longlist_routes import _build

    owner = f"owner-{uuid.uuid4()}"
    built = _build(engine, owner=owner, linked=False)
    others: list[uuid.UUID] = []
    try:
        with engine.begin() as conn:
            conn.execute(
                option.update()
                .where(option.c.option_id == built.options["Youth guarantee"])
                .values(shortlist_state="added_by_you")
            )
            row = latest_approved_plan_row(conn, built.task_id)
            assert row is not None
            conn.execute(
                task_plan.update()
                .where(task_plan.c.plan_id == row["plan_id"])
                .values(
                    payload={
                        **row["payload"],
                        "steering_mode": "unattended",
                        "steer_point_defaults": [
                            {"steer_point": "baseline_confirm", "action": "proceed_flag"}
                        ],
                    }
                )
            )
            # The longlist walk waits again, so a worker can take it.
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == built.walk_id)
                .values(status="queued", ended_at=None, started_at=now())
            )
        first = Worker(
            engine, WorkerConfig(cap=1, ceiling=100), execute=lambda _w, _c: None,
            heartbeat_engine=engine,
        )
        first.register()
        try:
            claim = first.claim()
            assert claim is not None and claim.capability_run_id == built.walk_id
            # Now the owner holds three waiting runs on other tasks: at their limit.
            with engine.begin() as conn:
                for _ in range(3):
                    extra = uuid.uuid4()
                    conn.execute(
                        task.insert().values(
                            task_id=extra, name="other", status="active",
                            capability="evidence_search", owner_user_id=owner,
                            created_at=now(), updated_at=now(),
                        )
                    )
                    others.append(extra)
                    seed_walk(conn, extra, capability="evidence_search", status="queued")
            walks["kill"] = True
            with fencing.holding(claim.held), pytest.raises(_Killed):
                execute_claim(first, claim, backends=None, run_resume=False)
        finally:
            first.stop(remove=False)
        runs = _runs(engine, built.task_id)
        assert [(r.status, r.start_surface) for r in runs][-1] == ("queued", "follow_on")
        follow_on = runs[-1].capability_run_id
        _second_worker_runs_what_waits(engine, built.task_id)
        assert follow_on in walks["walked"]
    finally:
        with engine.begin() as conn:
            for each in (built.task_id, built.source_task_id, *others):
                delete_task_data(conn, each)


# --- one transaction --------------------------------------------------------------


def test_a_walks_end_and_what_follows_it_commit_together_or_not_at_all(
    engine: Engine, walks: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check that waited cannot be stored: the walk's end is rolled back with it."""
    from tests.theory_of_change.test_walks import seed_toc

    def refuse(*_a: Any, **_k: Any) -> uuid.UUID:
        raise RuntimeError("the queue is out of reach")

    task_id, plan_row = seed_toc(engine)
    try:
        first = _queue_first(engine, task_id, plan_row["evidence_scope_id"], plan_row)
        with engine.begin() as conn:
            toc_start.queue_check(
                conn, task_id=task_id, walk_id=first, link_ids=["l1"], mode="new_items",
                studies=None, user_id="owner-1",
            )
        monkeypatch.setattr(toc_start, "queue_run", refuse)
        walks["status"] = "failed"
        holder = Worker(
            engine, WorkerConfig(cap=1, ceiling=100), execute=lambda _w, _c: None,
            heartbeat_engine=engine,
        )
        holder.register()
        try:
            claim = holder.claim()
            assert claim is not None
            with fencing.holding(claim.held):
                execute_claim(holder, claim, backends=None, run_resume=False)
        finally:
            holder.stop()
        runs = _runs(engine, task_id)
        assert [r.status for r in runs] == ["running"]
        with engine.connect() as conn:
            assert conn.execute(
                select(capability_run.c.queue_payload["pending_checks"]).where(
                    capability_run.c.capability_run_id == first
                )
            ).scalar_one()
            assert conn.execute(
                select(event_log.c.event_id)
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.event_type.in_(("run.finished", "run.interrupted")))
            ).first() is None
    finally:
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.task_id == task_id)
                .values(status="interrupted", ended_at=now())
            )
            delete_task_data(conn, task_id)
