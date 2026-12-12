"""Kill a worker at a step boundary and let a second worker take the run over.

``drive`` runs a task's queued runs on worker A. With ``kill_at = n``, the n-th
step boundary any walk of A reaches (the entry of the after-step boundary,
just after the step's end committed) kills A: from then on every write A's
threads try is refused, as a dead process writes nothing, and A's heartbeat
is two minutes old. Worker B then takes the run over (``RUN_RESUME`` on) and
runs it, and every run queued after it, to the end.

At the kill it captures the walk's state twice: as the runner holds it in
memory, and as ``continuation_state.build`` reads it from the database.
"""

from __future__ import annotations

import copy
import inspect
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlalchemy import event, select, text, update
from sqlalchemy.engine import Engine

from policy_atlas.api import run_io
from policy_atlas.api.run_queue import execute_claim
from policy_atlas.core.schema import capability_run, worker
from policy_atlas.runtime import fencing, option_search
from policy_atlas.runtime import runner as runner_module
from policy_atlas.runtime.continuation_state import ContinuationState, build
from policy_atlas.runtime.worker import Worker, WorkerConfig
from tests.helpers import now
from tests.runtime.step_checks import Cut


@dataclass
class Killed:
    """What the kill saw: the walk's state in memory and as built from the database."""

    live: ContinuationState
    built: ContinuationState


@dataclass
class Driven:
    """One driven task: how many boundaries its walks reached, and the kill's capture."""

    boundaries: int = 0
    killed: Killed | None = None
    errors: list[BaseException] = field(default_factory=list)


def _live_state(frame: Any) -> ContinuationState:
    """The runner's loop state at the after-step boundary, read from its frames."""
    after = frame
    while after.f_code.co_name != "after_step":
        after = after.f_back
    walk = after.f_back
    while walk.f_code.co_name != "_run_plan_impl":
        walk = walk.f_back
    local = walk.f_locals
    steering = local["steering_state"]
    joins = {
        "option_searches": local["option_searches_joined"],
        "options_assessed": local["options_assessed"],
        "toc": local["toc_joined"],
        "toc_new": local["toc_new_joined"],
        "toc_retry": local["toc_retry_joined"],
    }
    return ContinuationState(
        capability_run_id=local["capability_run_id"],
        capability=steering.capability,
        plan=copy.deepcopy(steering.plan),
        plan_id=steering.plan_id,
        plan_version=steering.plan_version,
        plan_row_id=steering.plan_row_id,
        chain=copy.deepcopy(steering.chain),
        pause_points=set(steering.pause_points),
        pending_overlays=copy.deepcopy(steering.pending_overlays),
        remaining_steps=copy.deepcopy(local["remaining_steps"]),
        step_outcomes=copy.deepcopy(local["step_outcomes"]),
        flagged_events=copy.deepcopy(local["flagged_events"]),
        successful_runs=dict(local["successful_runs"]),
        attempted_runs=dict(local["attempted_runs"]),
        blocked_discretionary=dict(local["blocked_discretionary"]),
        completed_components=set(local["completed_components"]),
        last_check_in_payload=copy.deepcopy(local["last_check_in_payload"]),
        parked_boundary=None,
        parked_component=None,
        most_recent_attempted_run_id=local["most_recent_attempted_run_id"],
        session_id=local["session_id"],
        scope_context=copy.deepcopy(local["scope_context"]),
        parent_capability_run_id=local["parent_capability_run_id"],
        option_search_children=copy.copy(local["option_search_children"]),
        toc_children=copy.copy(local["toc_children"]),
        follow_on=steering.follow_on,
        agent_on=local["agent"] is not None,
        unattended=local["unattended"],
        joins=joins,
        boundary=copy.deepcopy(after.f_locals["boundary"]),
    )


@pytest.fixture
def quiet_queue(engine: Engine) -> Iterator[None]:
    """Other tests' waiting and running runs set aside, their workers gone; claims open."""
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.status.in_(("queued", "running")))
            .values(status="interrupted", ended_at=now())
        )
        conn.execute(worker.delete())
        conn.execute(text("DELETE FROM deploy_state"))
    yield


def drive(
    engine: Engine,
    task_id: uuid.UUID,
    backends: runner_module.RunnerBackends,
    monkeypatch: pytest.MonkeyPatch,
    *,
    kill_at: int | None = None,
    kill_in: tuple[Any, str, Callable[..., bool]] | None = None,
    timeout: float = 300.0,
) -> Driven:
    """Run the task's queued runs to the end, killing worker A at boundary ``kill_at``.

    Args:
        engine: The database engine.
        task_id: The task, with a run stored ``queued``.
        backends: The runner backends both workers run with.
        monkeypatch: The test's monkeypatch (the hooks are undone with it).
        kill_at: The boundary (counted from 1, across every walk of A) at which
            A dies; ``None`` runs to the end on A.
        kill_in: ``(owner, name, when)``: A dies inside a step instead, at the
            first call of ``owner.name`` on A for which ``when(*args, **kwargs)``
            holds (the step's attempt is then left open).
        timeout: Seconds the whole drive may take.

    Returns:
        The boundaries A's walks reached and, with a kill, its capture.
    """
    driven = Driven()
    lock = threading.Lock()
    dead: set[uuid.UUID] = set()
    killed = threading.Event()
    in_flight: dict[uuid.UUID, int] = {}
    config = WorkerConfig(cap=2, ceiling=100, streak_s=0.0)

    def run(taker: Worker, claim: Any) -> None:
        execute_claim(taker, claim, backends=backends, run_resume=True)

    first = Worker(engine, config, execute=run, heartbeat_engine=engine)

    original_check = fencing.check

    def check(conn: Any, fence: fencing.Fence | None = None) -> None:
        held = fence if fence is not None else fencing.current()
        if held is not None and held.worker_id in dead:
            raise Cut("the worker is dead")
        original_check(conn, fence)

    original_boundary = runner_module._handle_after_component_boundary

    def boundary(*args: Any, **kwargs: Any) -> Any:
        held = fencing.current()
        if held is not None and held.worker_id == first.worker_id and not killed.is_set():
            with lock:
                driven.boundaries += 1
                reached = driven.boundaries
            if reached == kill_at:
                frame = inspect.currentframe()
                assert frame is not None
                live = _live_state(frame)
                built = build(
                    engine, task_id=kwargs["task_id"], capability_run_id=live.capability_run_id
                )
                driven.killed = Killed(live=live, built=built)
                dead.add(first.worker_id)
                killed.set()
                raise Cut("killed at a step boundary")
        return original_boundary(*args, **kwargs)

    original_child = option_search._run_child

    def child(*args: Any, **kwargs: Any) -> None:
        held = fencing.current()
        key = held.worker_id if held is not None else uuid.UUID(int=0)
        with lock:
            in_flight[key] = in_flight.get(key, 0) + 1
        try:
            original_child(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001 - a killed thread ends here
            if not isinstance(exc, (Cut, fencing.FenceLost)):
                driven.errors.append(exc)
        finally:
            with lock:
                in_flight[key] -= 1

    if kill_in is not None:
        owner, name, when = kill_in
        original_inside = getattr(owner, name)

        def inside(*args: Any, **kwargs: Any) -> Any:
            held = fencing.current()
            if (
                held is not None
                and held.worker_id == first.worker_id
                and not killed.is_set()
                and when(*args, **kwargs)
            ):
                dead.add(first.worker_id)
                killed.set()
                raise Cut("killed inside a step")
            return original_inside(*args, **kwargs)

        monkeypatch.setattr(owner, name, inside)
    def refuse_dead(*_args: Any, **_kwargs: Any) -> None:
        # A dead process sends no statement at all: its threads stop at the next one.
        held = fencing.current()
        if held is not None and held.worker_id in dead:
            raise Cut("the worker is dead")

    event.listen(engine, "before_cursor_execute", refuse_dead)
    monkeypatch.setattr(fencing, "check", check)
    monkeypatch.setattr(runner_module, "_handle_after_component_boundary", boundary)
    monkeypatch.setattr(option_search, "_run_child", child)
    # Walk past every check-in, so each run reaches its end.
    monkeypatch.setattr(run_io, "ParkIO", runner_module.NullIO)

    deadline = time.monotonic() + timeout
    first.register()
    second: Worker | None = None
    try:
        taker = first
        while True:
            claimed = taker.scan()
            while taker.held and not (taker is first and killed.is_set()):
                assert time.monotonic() < deadline, "the drive did not end"
                time.sleep(0.02)
            if taker is first and killed.is_set():
                with engine.begin() as conn:
                    conn.execute(
                        update(worker)
                        .where(worker.c.worker_id == first.worker_id)
                        .values(heartbeat_at=text("now() - interval '120 seconds'"))
                    )
                second = Worker(engine, config, execute=run, heartbeat_engine=engine)
                second.register()
                taker = second
                continue
            if not claimed:
                break
        # A's threads end at their next write; wait for them before anyone
        # touches the task's rows.
        first.wait_idle(timeout=max(1.0, deadline - time.monotonic()))
        while in_flight.get(first.worker_id, 0) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not in_flight.get(first.worker_id, 0), "a child of the dead worker still runs"
        while second is not None and second.held:
            assert time.monotonic() < deadline, "the take-over did not end"
            time.sleep(0.02)
    finally:
        event.remove(engine, "before_cursor_execute", refuse_dead)
        first.stop(remove=False, wait_for_runs=False)
        if second is not None:
            second.stop()
    return driven


def walk_statuses(engine: Engine, task_id: uuid.UUID) -> list[tuple[str, str]]:
    """Every walk of the task: ``run`` or ``child``, and its status, sorted."""
    with engine.connect() as conn:
        rows = conn.execute(
            select(capability_run.c.parent_capability_run_id, capability_run.c.status).where(
                capability_run.c.task_id == task_id
            )
        ).all()
    return sorted(
        ("child" if row.parent_capability_run_id else "run", str(row.status)) for row in rows
    )


#: Seeds a task with one run stored ``queued``; returns the task's id.
Seed = Callable[[Engine], uuid.UUID]
