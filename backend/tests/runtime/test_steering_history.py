"""Steering-history read-model tests (task 024, task 3).

Drives two real ``run_plan`` walks in one task — a moderate-mode walk with
a steer-point Adjust then a Continue, and a minimal-mode walk with a single
Continue — then rebuilds the task's steering history from a fresh
connection and checks the per-walk projection: story identity, event
sequencing, payload-key partitioning and vocabulary filtering.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy.engine import Engine

from policy_atlas.runtime import steering_events
from policy_atlas.runtime.runner import run_plan
from policy_atlas.runtime.steering import Adjust
from policy_atlas.runtime.steering_history import steering_history
from tests.runtime.test_runner import _base_plan, _runner_backends, _seed_task
from tests.runtime.test_steering import ScriptedIO, _cleanup_task, _insert_plan_row

NON_STEERING_EVENT_TYPES = {"run.started", "plan.compiled", "component.timing"}


def _drive_walk_a(engine: Engine, *, task_id: uuid.UUID, scope_id: uuid.UUID) -> uuid.UUID:
    """Moderate-mode walk: steer-point pause -> Adjust, then a pause -> Continue."""
    plan = _base_plan()  # moderate steering mode, deep chain (default)
    plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
    io = ScriptedIO(
        [Adjust(directive_deltas={"group": {"grouping": {"facets": ["unit"]}}})]
    )

    outcome = run_plan(
        engine,
        task_id=task_id,
        evidence_scope_id=scope_id,
        plan=plan,
        plan_id=plan_id,
        plan_version=1,
        plan_row_id=plan_id,
        backends=_runner_backends(),
        io=io,
    )
    assert outcome.status == "succeeded"
    assert outcome.capability_run_id is not None
    return outcome.capability_run_id


def _drive_walk_b(engine: Engine, *, task_id: uuid.UUID, scope_id: uuid.UUID) -> uuid.UUID:
    """Minimal-mode walk: a single steer-point pause resolved with Continue."""
    plan = _base_plan(steering_mode="minimal")

    outcome = run_plan(
        engine,
        task_id=task_id,
        evidence_scope_id=scope_id,
        plan=plan,
        plan_id=uuid.uuid4(),
        plan_version=1,
        backends=_runner_backends(),
        io=ScriptedIO(),
    )
    assert outcome.status == "succeeded"
    assert outcome.capability_run_id is not None
    return outcome.capability_run_id


@pytest.fixture(scope="module")
def two_walks(engine: Engine) -> Iterator[tuple[uuid.UUID, uuid.UUID, uuid.UUID]]:
    """Walk A then walk B in one task, shared by the tests that only read them.

    Yields ``(task_id, walk_a_id, walk_b_id)``.
    """
    task_id, scope_id = _seed_task(engine)
    try:
        walk_a_id = _drive_walk_a(engine, task_id=task_id, scope_id=scope_id)
        walk_b_id = _drive_walk_b(engine, task_id=task_id, scope_id=scope_id)
        yield task_id, walk_a_id, walk_b_id
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_two_walk_rebuild_from_fresh_connection(
    engine: Engine, two_walks: tuple[uuid.UUID, uuid.UUID, uuid.UUID]
) -> None:
    """steering_history rebuilds both walks' stories, in order, from scratch."""
    task_id, walk_a_id, walk_b_id = two_walks
    with engine.connect() as fresh_conn:
        stories = steering_history(fresh_conn, task_id)

    assert len(stories) == 2
    story_a, story_b = stories
    assert story_a["capability_run_id"] == walk_a_id
    assert story_b["capability_run_id"] == walk_b_id
    assert story_a["status"] == "succeeded"
    assert story_b["status"] == "succeeded"

    # Walk A: the lattice pauses at every fired/always point; each pause is
    # answered by exactly one decision, so the story strictly alternates
    # pause -> decision. The Adjust lands at the first pause; the rest Continue.
    a_types = [event["event_type"] for event in story_a["events"]]
    assert a_types  # at least one pause/decision pair
    assert len(a_types) % 2 == 0
    assert a_types[0::2] == [steering_events.STEERING_PAUSE] * (len(a_types) // 2)
    assert a_types[1::2] == [steering_events.STEERING_DECISION] * (len(a_types) // 2)
    a_responses = [
        event["payload"]["response"]
        for event in story_a["events"]
        if event["event_type"] == steering_events.STEERING_DECISION
    ]
    assert "adjust" in a_responses
    assert set(a_responses) <= {"adjust", "continue"}

    # Walk B: minimal fired-only pauses, all resolved with Continue.
    b_types = [event["event_type"] for event in story_b["events"]]
    assert b_types
    assert len(b_types) % 2 == 0
    assert b_types[0::2] == [steering_events.STEERING_PAUSE] * (len(b_types) // 2)
    assert b_types[1::2] == [steering_events.STEERING_DECISION] * (len(b_types) // 2)
    b_responses = [
        event["payload"]["response"]
        for event in story_b["events"]
        if event["event_type"] == steering_events.STEERING_DECISION
    ]
    assert set(b_responses) == {"continue"}

    # No event appears in both stories — payload-key partitioning holds.
    a_ids = {event["payload"]["capability_run_id"] for event in story_a["events"]}
    b_ids = {event["payload"]["capability_run_id"] for event in story_b["events"]}
    assert a_ids == {str(walk_a_id)}
    assert b_ids == {str(walk_b_id)}
    assert a_ids.isdisjoint(b_ids)


def test_single_walk_filter_returns_only_that_walk(
    engine: Engine, two_walks: tuple[uuid.UUID, uuid.UUID, uuid.UUID]
) -> None:
    """A specific capability_run_id returns only that walk's story."""
    task_id, _walk_a_id, walk_b_id = two_walks
    with engine.connect() as conn:
        only_b = steering_history(conn, task_id, capability_run_id=walk_b_id)
        missing = steering_history(conn, task_id, capability_run_id=uuid.uuid4())

    assert len(only_b) == 1
    assert only_b[0]["capability_run_id"] == walk_b_id
    assert {event["payload"]["capability_run_id"] for event in only_b[0]["events"]} == {
        str(walk_b_id)
    }
    assert missing == []


def test_non_steering_events_excluded(
    engine: Engine, two_walks: tuple[uuid.UUID, uuid.UUID, uuid.UUID]
) -> None:
    """Walk stories never surface run.started/plan.compiled/component.timing."""
    task_id, _walk_a_id, _walk_b_id = two_walks
    with engine.connect() as conn:
        stories = steering_history(conn, task_id)

    assert stories
    for story in stories:
        event_types = {event["event_type"] for event in story["events"]}
        assert event_types.isdisjoint(NON_STEERING_EVENT_TYPES)
