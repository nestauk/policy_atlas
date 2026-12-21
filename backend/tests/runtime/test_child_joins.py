"""Child walks: their rows and record commit together, time counts from each child's start,
a parent taken over takes each child as it finds it, and a lost lease writes no child."""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from policy_atlas.core import limits
from policy_atlas.core.schema import capability_run, runs
from policy_atlas.runtime import fencing, option_search
from policy_atlas.runtime import runner as runner_module
from tests.helpers import now
from tests.runtime.step_checks import Cut
from tests.runtime.test_option_search import (
    _longlist_plan,
    _open_row,
    _seed_longlist,
    _seed_option,
    _seed_walk,
    child_run_plan,
)
from tests.runtime.test_runner import _cleanup, _runner_backends

__all__ = ["child_run_plan"]


def _finish(engine: Engine, kwargs: dict[str, Any]) -> None:
    runner_module._finish_run(
        engine,
        [],
        [],
        status="succeeded",
        capability_run_id=kwargs["capability_run_id"],
        task_id=kwargs["task_id"],
    )


def _statuses(engine: Engine, task_id: uuid.UUID, parent: uuid.UUID) -> dict[uuid.UUID, str]:
    with engine.connect() as conn:
        return option_search.child_walks(conn, task_id=task_id, parent_id=parent)


def _requests(plan: Any, plan_id: uuid.UUID, count: int, pool: Any) -> list[Any]:
    return [
        option_search.ChildSearchRequest(
            intent=f"search {index}",
            context={"capability": "options_scoping", "acquire_only": True},
            plan=plan,
            plan_id=plan_id,
            pool=pool,
        )
        for index in range(count)
    ]


@pytest.fixture
def one_worker() -> Any:
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="test-children")
    yield pool
    pool.shutdown(wait=True)


def _slow_children(engine: Engine, run_s: float) -> Any:
    def child(*args: Any, **kwargs: Any) -> None:
        if not _open_row(engine, kwargs):
            return
        time.sleep(run_s)
        _finish(engine, kwargs)

    return child


def _fan_out_and_join(
    engine: Engine, one_worker: Any, *, stage: str, timeout: float | None
) -> tuple[Any, uuid.UUID, uuid.UUID]:
    plan = _longlist_plan()
    task_id, scope_id, plan_id = _seed_longlist(engine, plan)
    parent = _seed_walk(engine, task_id, scope_id, plan_id)
    plan_row = {"plan_id": plan_id, "version": 1, "payload": plan.model_dump(mode="json")}
    children = option_search._fan_out(
        engine,
        task_id=task_id,
        parent_id=parent,
        plan_row=plan_row,
        session_id=task_id,
        stage=stage,
        requests=_requests(plan, plan_id, 2, lambda: one_worker),
        backends=_runner_backends(),
        log_event="test.fan_out",
    )
    joined = option_search.join_option_searches(
        engine,
        task_id=task_id,
        parent_id=parent,
        child_ids=children,
        stage=stage,
        timeout=timeout,
    )
    return joined, task_id, parent


@pytest.mark.parametrize(
    "stage", [option_search.OPTION_SEARCHES_STAGE, option_search.TOC_ITEM_SEARCHES_STAGE]
)
@pytest.mark.slow
def test_a_child_that_waited_past_its_deadline_in_the_pool_then_ran_inside_it_is_not_failed(
    engine: Engine,
    child_run_plan: Any,
    one_worker: Any,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
) -> None:
    # Each child runs 1 s; the second waits 1 s for the one-wide pool first.
    # Timed from the join it would pass the 1.6 s deadline; timed from its own
    # start it does not.
    monkeypatch.setattr(
        limits,
        "_current",
        replace(
            limits.current(),
            option_search_join_timeout_s=1.6,
            toc_join_floor_s=1.6,
            toc_join_round_s=0.1,
        ),
    )
    child_run_plan(_slow_children(engine, 1.0))
    timeout = (
        None
        if stage == option_search.OPTION_SEARCHES_STAGE
        else option_search.toc_join_timeout(2)
    )
    task_id = None
    try:
        joined, task_id, parent = _fan_out_and_join(
            engine, one_worker, stage=stage, timeout=timeout
        )
        assert (joined.total, joined.finished, joined.failed) == (2, 2, 0)
        assert set(_statuses(engine, task_id, parent).values()) == {"succeeded"}
    finally:
        _cleanup(engine, task_id)


def test_the_fan_out_record_and_the_child_rows_commit_before_any_child_starts(
    engine: Engine, child_run_plan: Any, one_worker: Any
) -> None:
    seen: list[tuple[list[uuid.UUID] | None, dict[uuid.UUID, str]]] = []
    plan = _longlist_plan()
    task_id, scope_id, plan_id = _seed_longlist(engine, plan)
    parent = _seed_walk(engine, task_id, scope_id, plan_id)

    def first_look(*args: Any, **kwargs: Any) -> None:
        with engine.connect() as conn:
            seen.append(
                (
                    option_search.dispatched_children(
                        conn, task_id=task_id, parent_id=parent
                    ),
                    option_search.child_walks(conn, task_id=task_id, parent_id=parent),
                )
            )
        _open_row(engine, kwargs)
        _finish(engine, kwargs)

    child_run_plan(first_look)
    try:
        children = option_search._fan_out(
            engine,
            task_id=task_id,
            parent_id=parent,
            plan_row={"plan_id": plan_id, "version": 1, "payload": plan.model_dump(mode="json")},
            session_id=task_id,
            stage=option_search.OPTION_SEARCHES_STAGE,
            requests=_requests(plan, plan_id, 3, lambda: one_worker),
            backends=_runner_backends(),
            log_event="test.fan_out",
        )
        option_search.join_option_searches(
            engine, task_id=task_id, parent_id=parent, child_ids=children
        )
        recorded, rows = seen[0]
        assert recorded == children
        assert rows == dict.fromkeys(children, "queued")
    finally:
        _cleanup(engine, task_id)


def test_a_parent_taken_over_keeps_finished_children_and_restarts_the_others(
    engine: Engine, child_run_plan: Any, one_worker: Any
) -> None:
    plan = _longlist_plan()
    task_id, scope_id, plan_id = _seed_longlist(engine, plan)
    parent = _seed_walk(engine, task_id, scope_id, plan_id)
    plan_row = {"plan_id": plan_id, "version": 1, "payload": plan.model_dump(mode="json")}
    order: list[uuid.UUID] = []
    settled = threading.Event()

    def first_worker(*args: Any, **kwargs: Any) -> None:
        # The first child finishes; the second dies mid-step; the third dies
        # before it opens (the dead worker's pool queue).
        order.append(kwargs["capability_run_id"])
        if len(order) == 3:
            settled.set()
        if len(order) == 1:
            _open_row(engine, kwargs)
            _finish(engine, kwargs)
            return
        if len(order) == 2:
            _open_row(engine, kwargs)
            with engine.begin() as conn:
                conn.execute(
                    runs.insert().values(
                        run_id=uuid.uuid4(),
                        task_id=kwargs["task_id"],
                        status="running",
                        started_at=now(),
                        capability_run_id=kwargs["capability_run_id"],
                        component="acquire",
                        slot=1,
                    )
                )
        raise Cut("the worker died")

    finished: list[uuid.UUID] = []

    def second_worker(*args: Any, **kwargs: Any) -> None:
        if _open_row(engine, kwargs):
            finished.append(kwargs["capability_run_id"])
            _finish(engine, kwargs)

    try:
        child_run_plan(first_worker)
        children = option_search._fan_out(
            engine,
            task_id=task_id,
            parent_id=parent,
            plan_row=plan_row,
            session_id=task_id,
            stage=option_search.OPTION_SEARCHES_STAGE,
            requests=_requests(plan, plan_id, 3, lambda: one_worker),
            backends=_runner_backends(),
            log_event="test.fan_out",
        )
        assert settled.wait(timeout=30)
        one_worker.submit(lambda: None).result(timeout=30)
        assert _statuses(engine, task_id, parent) == {
            children[0]: "succeeded",
            children[1]: "running",
            children[2]: "queued",
        }

        child_run_plan(second_worker)
        taken = option_search.take_children_as_found(
            engine,
            task_id=task_id,
            parent_id=parent,
            stage=option_search.OPTION_SEARCHES_STAGE,
            backends=_runner_backends(),
        )
        joined = option_search.join_option_searches(
            engine, task_id=task_id, parent_id=parent, child_ids=taken, timeout=30
        )
        assert taken == children
        assert (joined.total, joined.finished) == (3, 3)
        assert sorted(finished) == sorted(children[1:])
        with engine.connect() as conn:
            attempts = list(
                conn.execute(
                    select(runs.c.status).where(runs.c.capability_run_id == children[1])
                ).scalars()
            )
        assert attempts == ["cut"]
    finally:
        _cleanup(engine, task_id)


def test_a_worker_whose_lease_was_taken_writes_no_child(
    engine: Engine, child_run_plan: Any, one_worker: Any
) -> None:
    started: list[Any] = []
    child_run_plan(lambda *args, **kwargs: started.append(kwargs))
    plan = _longlist_plan("Own")
    task_id, scope_id, plan_id = _seed_longlist(engine, plan)
    parent = _seed_walk(engine, task_id, scope_id, plan_id)
    _seed_option(engine, task_id, "Own", "added_by_you")
    me = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.capability_run_id == parent)
            .values(claimed_by=uuid.uuid4(), fence=2)
        )
    try:
        with (
            fencing.holding(fencing.Fence(root_id=parent, worker_id=me, number=1)),
            pytest.raises(fencing.FenceLost),
        ):
            option_search.dispatch_option_searches(
                engine,
                task_id=task_id,
                parent_id=parent,
                plan_row={
                    "plan_id": plan_id,
                    "version": 1,
                    "payload": plan.model_dump(mode="json"),
                },
                suggest_run_id=None,
                backends=_runner_backends(),
                session_id=task_id,
            )
        assert _statuses(engine, task_id, parent) == {}
        with engine.connect() as conn:
            recorded = option_search.dispatched_children(conn, task_id=task_id, parent_id=parent)
        assert recorded is None
        assert started == []
    finally:
        _cleanup(engine, task_id)
