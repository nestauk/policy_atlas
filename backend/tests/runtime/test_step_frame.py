"""The step frame: short reads, slow work holding nothing, one end write; slots and cut attempts."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core import events
from policy_atlas.core.schema import capability_run, event_log, runs
from policy_atlas.evidence_search.assess.appraise import appraise_sources
from policy_atlas.runtime import fencing, harness, step_io
from policy_atlas.runtime import runner as runner_module
from policy_atlas.runtime.capability_registry import compose_plan
from policy_atlas.runtime.step_io import StepIO, short_transactions
from tests.runtime.step_checks import (
    Cut,
    HeldConnections,
    cut_at,
    held_connections,
    open_walk,
    run_slot,
)
from tests.runtime.test_runner import _base_plan, _cleanup, _runner_backends, _seed_task

__all__ = ["held_connections"]


def _event_types(engine: Engine, task_id: uuid.UUID) -> list[str]:
    with engine.connect() as conn:
        return [entry["event_type"] for entry in events.read(conn, task_id)]


def _attempts(engine: Engine, walk_id: uuid.UUID) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(runs.c.run_id, runs.c.status, runs.c.component, runs.c.slot)
                .where(runs.c.capability_run_id == walk_id)
                .order_by(runs.c.started_at)
            )
        )


def _item(conn: Connection, task_id: uuid.UUID, run_id: uuid.UUID, name: str) -> None:
    events.append(conn, task_id=task_id, run_id=run_id, event_type=name, payload={})


def _appraise(
    engine: Engine, task_id: uuid.UUID, scope_id: uuid.UUID, walk_id: uuid.UUID, **kwargs: Any
) -> Any:
    return run_slot(
        engine,
        task_id=task_id,
        scope_id=scope_id,
        walk_id=walk_id,
        component="appraise",
        plan=_base_plan(),
        backends=_runner_backends(),
        **kwargs,
    )


def test_a_converted_step_holds_no_connection_during_its_slow_call(
    engine: Engine, held_connections: HeldConnections, monkeypatch: pytest.MonkeyPatch
) -> None:
    @short_transactions
    def step(
        io: StepIO, *, task_id: uuid.UUID, run_id: uuid.UUID, context: Any
    ) -> dict[str, Any]:
        with io.read() as conn:
            conn.execute(select(1))
        held_connections.sample()  # the slow call
        with io.write() as conn:
            _item(conn, task_id, run_id, "test.item")
        io.at_end(lambda conn: _item(conn, task_id, run_id, "test.end"))
        return {"items": 1}

    monkeypatch.setattr(harness, "appraise_sources", step)
    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        walk_id = open_walk(held_connections.engine, task_id=task_id, scope_id=scope_id)
        outcome = _appraise(held_connections.engine, task_id, scope_id, walk_id)
        assert outcome.status == "succeeded"
        written = _event_types(engine, task_id)
        # The item, then one end: the handed-over write, the status, the completion.
        assert written.index("test.item") < written.index("test.end")
        assert written[written.index("test.end") :][:3] == [
            "test.end",
            "run.completed",
            "component.completed",
        ]
    finally:
        _cleanup(engine, task_id)


def test_a_step_not_yet_converted_runs_in_one_transaction_held_to_its_end(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []

    def step(
        conn: Connection, *, task_id: uuid.UUID, run_id: uuid.UUID, context: Any
    ) -> dict[str, Any]:
        seen.append(conn.get_transaction())
        _item(conn, task_id, run_id, "test.item")
        return {"items": 1}

    written: list[tuple[str, Any]] = []
    append = events.append

    def recording(conn: Any, **kwargs: Any) -> uuid.UUID:
        written.append((kwargs["event_type"], conn.get_transaction()))
        return append(conn, **kwargs)

    monkeypatch.setattr(harness, "appraise_sources", step)
    monkeypatch.setattr(events, "append", recording)
    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        walk_id = open_walk(engine, task_id=task_id, scope_id=scope_id)
        assert _appraise(engine, task_id, scope_id, walk_id).status == "succeeded"
        by_type = {kind: transaction for kind, transaction in written}
        # The step's own write, its end and its completion: one transaction.
        assert by_type["test.item"] is by_type["run.completed"] is by_type["component.completed"]
        assert seen == [by_type["test.item"]]
    finally:
        _cleanup(engine, task_id)


@pytest.mark.parametrize("converted", [True, False])
def test_a_failed_step_leaves_whole_items_and_no_end_block(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, converted: bool
) -> None:
    step: Any
    if converted:

        @short_transactions
        def step(
            io: StepIO, *, task_id: uuid.UUID, run_id: uuid.UUID, context: Any
        ) -> dict[str, Any]:
            with io.write() as conn:
                _item(conn, task_id, run_id, "test.item")
            io.at_end(lambda conn: _item(conn, task_id, run_id, "test.end"))
            raise ValueError("the model call failed")

    else:

        def step(
            conn: Connection, *, task_id: uuid.UUID, run_id: uuid.UUID, context: Any
        ) -> dict[str, Any]:
            _item(conn, task_id, run_id, "test.end")  # half of a final block
            raise ValueError("the model call failed")

    monkeypatch.setattr(harness, "appraise_sources", step)
    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        walk_id = open_walk(engine, task_id=task_id, scope_id=scope_id)
        assert _appraise(engine, task_id, scope_id, walk_id).status == "failed"
        written = _event_types(engine, task_id)
        assert ("test.item" in written) is converted
        assert "test.end" not in written
        assert "component.failed" in written and "component.completed" not in written
    finally:
        _cleanup(engine, task_id)


def test_a_cut_step_leaves_whole_items_and_nothing_that_reads_as_finished(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    @short_transactions
    def step(
        io: StepIO, *, task_id: uuid.UUID, run_id: uuid.UUID, context: Any
    ) -> dict[str, Any]:
        with io.write() as conn:
            _item(conn, task_id, run_id, "test.item")
        io.at_end(lambda conn: _item(conn, task_id, run_id, "test.end"))
        raise Cut("the worker died")

    monkeypatch.setattr(harness, "appraise_sources", step)
    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        walk_id = open_walk(engine, task_id=task_id, scope_id=scope_id)
        with pytest.raises(Cut):
            _appraise(engine, task_id, scope_id, walk_id)
        written = _event_types(engine, task_id)
        assert "test.item" in written
        assert not {"test.end", "component.completed", "run.completed"} & set(written)
        assert [attempt.status for attempt in _attempts(engine, walk_id)] == ["running"]
    finally:
        _cleanup(engine, task_id)


def test_a_death_before_the_attempt_row_and_after_the_step_end_give_the_right_slot(
    engine: Engine,
) -> None:
    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        walk_id = open_walk(engine, task_id=task_id, scope_id=scope_id)
        assert _appraise(engine, task_id, scope_id, walk_id).status == "succeeded"
        # Dies before its attempt row is written: the next run takes slot 2.
        with cut_at(runner_module, "_stamped_stage"), pytest.raises(Cut):
            _appraise(engine, task_id, scope_id, walk_id)
        # Dies after its end committed: that slot is finished, the next is 3.
        with cut_at(runner_module, "_record_component_timing"), pytest.raises(Cut):
            _appraise(engine, task_id, scope_id, walk_id)
        assert _appraise(engine, task_id, scope_id, walk_id).status == "succeeded"
        assert [(a.component, a.slot, a.status) for a in _attempts(engine, walk_id)] == [
            ("appraise", 1, "succeeded"),
            ("appraise", 2, "succeeded"),
            ("appraise", 3, "succeeded"),
        ]
    finally:
        _cleanup(engine, task_id)


def test_a_second_try_keeps_the_slot_and_its_count_is_stored(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    tries: list[int] = []
    original = appraise_sources

    def flaky(conn: Connection, **kwargs: Any) -> dict[str, Any]:
        tries.append(1)
        if len(tries) == 1:
            raise ValueError("first try fails")
        return original(conn, **kwargs)

    monkeypatch.setattr(harness, "appraise_sources", flaky)
    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        walk_id = open_walk(engine, task_id=task_id, scope_id=scope_id)
        assert _appraise(engine, task_id, scope_id, walk_id, retry_cap=1).status == "succeeded"
        assert [(a.slot, a.status) for a in _attempts(engine, walk_id)] == [
            (1, "failed"),
            (1, "succeeded"),
        ]
        with engine.connect() as conn:
            state = conn.execute(
                select(capability_run.c.run_state).where(
                    capability_run.c.capability_run_id == walk_id
                )
            ).scalar_one()
        assert state == {"v": 1, "slots": {"appraise": 1}, "retries": {}}
    finally:
        _cleanup(engine, task_id)


def test_a_failed_try_is_counted_so_a_resumed_walk_does_not_try_again_past_the_cap(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    def failing(conn: Connection, **kwargs: Any) -> dict[str, Any]:
        calls.append(1)
        raise ValueError("fails")

    monkeypatch.setattr(harness, "appraise_sources", failing)
    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        walk_id = open_walk(engine, task_id=task_id, scope_id=scope_id)
        # The first try fails; the worker dies before the second.
        with cut_at(runner_module, "_record_component_timing"), pytest.raises(Cut):
            _appraise(engine, task_id, scope_id, walk_id, retry_cap=1)
        # The resumed walk makes only the one try that is left, in the same slot.
        assert _appraise(engine, task_id, scope_id, walk_id, retry_cap=1).status == "failed"
        assert len(calls) == 2
        assert [(a.slot, a.status) for a in _attempts(engine, walk_id)] == [
            (1, "failed"),
            (1, "failed"),
        ]
    finally:
        _cleanup(engine, task_id)


def test_a_rerun_asked_for_at_a_check_in_gets_a_new_slot(engine: Engine) -> None:
    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        walk_id = open_walk(engine, task_id=task_id, scope_id=scope_id)
        plan = _base_plan()
        assert _appraise(engine, task_id, scope_id, walk_id).status == "succeeded"
        state = runner_module._SteeringState(
            plan=plan,
            capability="evidence_search",
            plan_id=uuid.uuid4(),
            plan_version=1,
            plan_row_id=None,
            chain=compose_plan("evidence_search", plan),
            pause_points=set(),
        )
        runner_module._run_component_rerun(
            engine,
            runner_module.NullIO(),
            task_id=task_id,
            evidence_scope_id=scope_id,
            state=state,
            component="characterise",
            directive_delta={},
            backends=_runner_backends(),
            session_id=None,
            successful_runs={},
            blocked_discretionary={},
            step_outcomes=[],
            flagged_events=[],
            capability_run_id=walk_id,
        )
        runner_module._run_component_rerun(
            engine,
            runner_module.NullIO(),
            task_id=task_id,
            evidence_scope_id=scope_id,
            state=state,
            component="characterise",
            directive_delta={},
            backends=_runner_backends(),
            session_id=None,
            successful_runs={},
            blocked_discretionary={},
            step_outcomes=[],
            flagged_events=[],
            capability_run_id=walk_id,
        )
        slots = [(a.component, a.slot) for a in _attempts(engine, walk_id)]
        assert slots == [("appraise", 1), ("characterise", 1), ("characterise", 2)]
    finally:
        _cleanup(engine, task_id)


def test_a_row_written_before_slots_never_matches_a_skip(engine: Engine) -> None:
    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        walk_id = open_walk(engine, task_id=task_id, scope_id=scope_id)
        assert _appraise(engine, task_id, scope_id, walk_id).status == "succeeded"
        with engine.begin() as conn:
            conn.execute(
                update(runs).where(runs.c.capability_run_id == walk_id).values(slot=None)
            )
        with engine.connect() as conn:
            for slot in (None, 1):
                assert not step_io.saved_in_slot(
                    conn,
                    event_log.c.run_id,
                    capability_run_id=walk_id,
                    component="appraise",
                    slot=slot,
                )
        with engine.begin() as conn:
            conn.execute(update(runs).where(runs.c.capability_run_id == walk_id).values(slot=1))
        with engine.connect() as conn:
            assert step_io.saved_in_slot(
                conn, event_log.c.run_id, capability_run_id=walk_id, component="appraise", slot=1
            )
    finally:
        _cleanup(engine, task_id)


def test_a_cut_attempt_is_closed_with_its_event_and_counts_toward_no_retry(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    original = appraise_sources

    def counted(conn: Connection, **kwargs: Any) -> dict[str, Any]:
        calls.append(1)
        if len(calls) == 1:
            raise Cut("the worker died")
        return original(conn, **kwargs)

    monkeypatch.setattr(harness, "appraise_sources", counted)
    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        walk_id = open_walk(engine, task_id=task_id, scope_id=scope_id)
        with pytest.raises(Cut):
            _appraise(engine, task_id, scope_id, walk_id)
        (dead,) = _attempts(engine, walk_id)
        with engine.begin() as conn:
            assert step_io.cut_open_attempts(conn, capability_run_id=walk_id) == [dead.run_id]
            slot, failed = step_io.step_slot(conn, capability_run_id=walk_id, component="appraise")
        assert (slot, failed) == (1, 0)
        with engine.connect() as conn:
            cut_events = [
                (entry["run_id"], entry["payload"])
                for entry in events.read(conn, task_id)
                if entry["event_type"] == "component.cut"
            ]
        assert cut_events == [
            (dead.run_id, {"capability_run_id": str(walk_id), "stage": "appraise"})
        ]
        # With no retry allowed, the rerun still runs: the cut was no try.
        assert _appraise(engine, task_id, scope_id, walk_id).status == "succeeded"
        assert [(a.slot, a.status) for a in _attempts(engine, walk_id)] == [
            (1, "cut"),
            (1, "succeeded"),
        ]
    finally:
        _cleanup(engine, task_id)


def test_an_item_save_by_a_worker_whose_lease_was_taken_is_refused(engine: Engine) -> None:
    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        walk_id = open_walk(engine, task_id=task_id, scope_id=scope_id)
        worker = uuid.uuid4()
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == walk_id)
                .values(claimed_by=worker, fence=7)
            )
        io = StepIO(engine=engine, task_id=task_id, run_id=uuid.uuid4())
        held = fencing.Fence(root_id=walk_id, worker_id=worker, number=7)
        with fencing.holding(held):
            with io.write() as conn:
                _item(conn, task_id, None, "test.before")  # type: ignore[arg-type]
            # Another worker takes the run.
            with engine.begin() as conn:
                conn.execute(
                    update(capability_run)
                    .where(capability_run.c.capability_run_id == walk_id)
                    .values(claimed_by=uuid.uuid4(), fence=8)
                )
            with pytest.raises(fencing.FenceLost), io.write() as conn:
                _item(conn, task_id, None, "test.after")  # type: ignore[arg-type]
        written = _event_types(engine, task_id)
        assert "test.before" in written and "test.after" not in written
    finally:
        _cleanup(engine, task_id)
