"""A run whose worker dies at any step boundary ends as a run that was never stopped.

For each capability's stub chain, at every step boundary (every walk's, child
walks included): worker A is killed just after the step's end committed,
worker B takes the run over and runs it to its end. Two comparisons:

- At the kill, the walk's state as ``continuation_state.build`` reads it from
  the database equals the state the runner held in memory.
- At the end, the task's rows (``task_rows``) and the status of every walk
  equal those of a run that was never stopped.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.engine import Engine

from policy_atlas.api.assessment_start import open_assessment_walk
from policy_atlas.api.run_queue import queue_run
from policy_atlas.api.toc_start import start_scope
from policy_atlas.core.schema import option
from policy_atlas.runtime.continuation_state import ContinuationState
from policy_atlas.runtime.runner import RunnerBackends
from policy_atlas.runtime.scoping_plan import BASELINE_CONFIRM
from policy_atlas.theory_of_change.backend import StubTocBackend
from tests.helpers import delete_task_data
from tests.runtime.resume_harness import drive, quiet_queue, walk_statuses
from tests.runtime.step_checks import task_rows
from tests.runtime.test_baseline_gate import (
    insert_scoping_plan_row,
    scoping_plan,
    seed_scoping_task,
)
from tests.runtime.test_continuation_parity import (
    _normalise_value,
    _register_walk_uuids,
    _WalkCanonicalizer,
)
from tests.runtime.test_option_search import _longlist_plan, _seed_longlist
from tests.runtime.test_runner import _base_plan, _runner_backends, _seed_task
from tests.runtime.test_steering import _insert_plan_row
from tests.theory_of_change.test_walks import Records, seed_toc

__all__ = ["quiet_queue"]

#: Events only a run taken over writes: the take-over's own record (stream
#: frame ``run.resumed``) and a child walk opened again under its own id.
#: Each says what happened to the run, not what the run found.
_TAKE_OVER_EVENTS = ("event:run.resumed", "event:run.opened")


def _queue(
    engine: Engine,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    plan_id: uuid.UUID,
    *,
    unattended: bool = False,
) -> None:
    with engine.begin() as conn:
        queue_run(
            conn,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan_row={"plan_id": plan_id, "version": 1},
            started_by="user-1",
            start_surface="start",
            unattended=unattended,
        )


def _evidence_search(engine: Engine) -> uuid.UUID:
    task_id, scope_id = _seed_task(engine)
    plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=_base_plan())
    _queue(engine, task_id, scope_id, plan_id)
    return task_id


def _baseline(engine: Engine) -> uuid.UUID:
    task_id, scope_id = seed_scoping_task(engine)
    plan = scoping_plan(
        steering_mode="unattended",
        steer_point_defaults=[{"steer_point": BASELINE_CONFIRM, "action": "proceed_flag"}],
    )
    plan_id = insert_scoping_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
    _queue(engine, task_id, scope_id, plan_id)
    return task_id


def _longlist(engine: Engine) -> uuid.UUID:
    task_id, scope_id, plan_id = _seed_longlist(
        engine, _longlist_plan("Youth guarantee", "Wage subsidy")
    )
    _queue(engine, task_id, scope_id, plan_id, unattended=True)
    return task_id


def _assessment(engine: Engine) -> uuid.UUID:
    from tests.api.test_longlist_routes import _build

    built = _build(engine, owner=f"owner-{uuid.uuid4()}", linked=False)
    with engine.begin() as conn:
        conn.execute(
            update(option).where(option.c.task_id == built.task_id).values(shortlist_state=None)
        )
        for name in ("Youth guarantee", "Mentoring"):
            conn.execute(
                update(option)
                .where(option.c.option_id == built.options[name])
                .values(shortlist_state="added_by_you")
            )
    open_assessment_walk(engine, task_id=built.task_id, user_id="user-1", user_cap=None)
    return built.task_id


def _theory_of_change(engine: Engine) -> uuid.UUID:
    task_id, plan_row = seed_toc(engine)
    with engine.begin() as conn:
        scope_id = start_scope(conn, task_id=task_id, plan_row=plan_row)
    _queue(engine, task_id, scope_id, plan_row["plan_id"])
    return task_id


def _toc_backends() -> RunnerBackends:
    return RunnerBackends(search_backends=[Records()], toc=StubTocBackend())


#: name → (seed, backends). The Theory of change chain is the draft and the
#: check that follows it, with the check's item searches.
_CHAINS: dict[str, tuple[Callable[[Engine], uuid.UUID], Callable[[], RunnerBackends]]] = {
    "evidence_search": (_evidence_search, _runner_backends),
    "baseline": (_baseline, _runner_backends),
    "longlist": (_longlist, _runner_backends),
    "assessment": (_assessment, _runner_backends),
    "theory_of_change": (_theory_of_change, _toc_backends),
}


def _canonical(state: ContinuationState) -> dict[str, Any]:
    """Every field of a walk's state, its generated ids and wall clocks made comparable."""
    names = _WalkCanonicalizer(values={})
    _register_walk_uuids(state, names)
    for child in [*(state.option_search_children or []), *(state.toc_children or [])]:
        names.uuid(child)
    fields = {
        name: getattr(state, name)
        for name in ContinuationState.__dataclass_fields__
        if name not in ("parked_boundary", "parked_component", "session_id")
    }
    fields["plan"] = state.plan.model_dump(mode="json")
    fields["chain"] = state.chain.model_dump(mode="json")
    fields["remaining_steps"] = [step.model_dump(mode="json") for step in state.remaining_steps]
    fields["step_outcomes"] = [vars(outcome) for outcome in state.step_outcomes]
    fields["pause_points"] = sorted(
        (point.boundary, point.component) for point in state.pause_points
    )
    fields["completed_components"] = sorted(state.completed_components)
    return {name: _normalise_value(value, names) for name, value in fields.items()}


def _clean_rows(engine: Engine, task_id: uuid.UUID) -> dict[str, int]:
    return {
        name: count for name, count in task_rows(engine, task_id).items()
        if name not in _TAKE_OVER_EVENTS
    }


@pytest.fixture
def cleanup(engine: Engine) -> Iterator[list[uuid.UUID]]:
    tasks: list[uuid.UUID] = []
    yield tasks
    with engine.begin() as conn:
        for task_id in tasks:
            delete_task_data(conn, task_id)


@pytest.mark.usefixtures("quiet_queue")
@pytest.mark.parametrize("chain", list(_CHAINS))
def test_a_run_taken_over_at_any_step_boundary_ends_as_one_never_stopped(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, cleanup: list[uuid.UUID], chain: str
) -> None:
    seed, backends = _CHAINS[chain]
    clean_task = seed(engine)
    cleanup.append(clean_task)
    with monkeypatch.context() as patched:
        clean = drive(engine, clean_task, backends(), patched)
    assert clean.boundaries > 0 and not clean.errors
    expected_rows = _clean_rows(engine, clean_task)
    expected_walks = walk_statuses(engine, clean_task)

    for kill_at in range(1, clean.boundaries + 1):
        task_id = seed(engine)
        cleanup.append(task_id)
        with monkeypatch.context() as patched:
            driven = drive(engine, task_id, backends(), patched, kill_at=kill_at)
        assert driven.killed is not None, f"{chain}: no boundary {kill_at}"
        assert not driven.errors, f"{chain} at boundary {kill_at}: {driven.errors}"
        built, live = _canonical(driven.killed.built), _canonical(driven.killed.live)
        # The intent record's context gains each step's directive as the walk
        # runs; the walk reads only the keys it had when it opened, and those
        # must be unchanged.
        built_context, live_context = built.pop("scope_context"), live.pop("scope_context")
        assert live_context.items() <= built_context.items(), (
            f"{chain}: the walk's context changed by boundary {kill_at}"
        )
        assert built == live, (
            f"{chain}: the built state differs from the live one at boundary {kill_at}"
        )
        assert walk_statuses(engine, task_id) == expected_walks, (
            f"{chain}: walks differ after a take-over at boundary {kill_at}"
        )
        assert _clean_rows(engine, task_id) == expected_rows, (
            f"{chain}: rows differ after a take-over at boundary {kill_at}"
        )
