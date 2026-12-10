"""How a walk's step ends: the order of its writes and how a failed write ends it."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from sqlalchemy import event, select
from sqlalchemy.engine import Engine

from policy_atlas.api.routers import sse
from policy_atlas.core import events
from policy_atlas.core.schema import runs
from policy_atlas.runtime.runner import run_plan
from tests.runtime.test_runner import (
    RecordingIO,
    _base_plan,
    _cleanup,
    _runner_backends,
    _seed_task,
)

_COMPONENTS = ["screen_full", "characterise", "select"]


def _plan() -> Any:
    return _base_plan(
        search_effort="standard",
        analysis_depth="standard",
        components=list(_COMPONENTS),
        grouping_facets=None,
    )


def _run(engine: Engine, task_id: uuid.UUID, scope_id: uuid.UUID) -> Any:
    return run_plan(
        engine,
        task_id=task_id,
        evidence_scope_id=scope_id,
        plan=_plan(),
        plan_id=uuid.uuid4(),
        plan_version=1,
        backends=_runner_backends(),
        io=RecordingIO(),
    )


def test_a_normal_run_streams_its_stages_with_each_completion_in_the_step_commit(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Records which transaction wrote each event; the objects are kept so no
    # two transactions can share an id.
    written: list[tuple[str, uuid.UUID | None, Any]] = []
    append = events.append

    def recording(conn: Any, **kwargs: Any) -> uuid.UUID:
        written.append((kwargs["event_type"], kwargs["run_id"], conn.get_transaction()))
        return append(conn, **kwargs)

    monkeypatch.setattr(events, "append", recording)
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        outcome = _run(engine, task_id, scope_id)
        assert outcome.status == "succeeded"

        with engine.connect() as conn:
            rows = sse._event_rows(conn, task_id=task_id, after=0, through=None)
            frames = sse._map_rows(conn, task_id=task_id, rows=rows, through=None)
            attempt_ids = [
                row.run_id
                for row in conn.execute(
                    select(runs.c.run_id).where(runs.c.task_id == task_id)
                )
            ]
            attempts = {
                run_id: [e["event_type"] for e in events.read_for_run(conn, task_id, run_id)]
                for run_id in attempt_ids
            }

        stage_frames = [
            (frame["type"], frame["stage"])
            for frame in frames
            if frame["type"].startswith("stage.")
        ]
        # The stages the stream showed before the completion moved into the
        # step's commit. The full-text screen reports under the screen stage,
        # which started with the abstract screen, so it sends a completion only.
        assert stage_frames == [
            ("stage.started", "acquire"),
            ("stage.completed", "acquire"),
            ("stage.started", "screen"),
            ("stage.completed", "screen"),
            ("stage.started", "classify"),
            ("stage.completed", "classify"),
            ("stage.started", "appraise"),
            ("stage.completed", "appraise"),
            ("stage.started", "ingest"),
            ("stage.completed", "ingest"),
            ("stage.completed", "screen"),
            ("stage.started", "characterise"),
            ("stage.completed", "characterise"),
            ("stage.started", "select"),
            ("stage.completed", "select"),
            ("stage.started", "synthesise"),
            ("stage.completed", "synthesise"),
        ]
        # Each step's attempt: its opening writes, then the work's end and the
        # completion together (one commit), then the timing line.
        for event_types in attempts.values():
            assert event_types[:3] == ["run.started", "plan.compiled", "component.started"]
            timing = event_types.index("component.timing")
            assert event_types[timing - 2 : timing + 1] == [
                "run.completed",
                "component.completed",
                "component.timing",
            ]

        # Each attempt's end and its completion were written in one transaction.
        for run_id in attempts:
            ends = {
                id(transaction)
                for kind, written_for, transaction in written
                if written_for == run_id and kind in ("run.completed", "component.completed")
            }
            assert len(ends) == 1

        synthesise = next(
            row["payload"]
            for row in rows
            if row["event_type"] == "component.completed"
            and row["payload"]["component"] == "synthesise"
        )
        # The summary pass's usage is part of the completion it now shares a commit with.
        assert "summary_usage_totals" in synthesise
        assert "usage_totals" in synthesise
    finally:
        _cleanup(engine, task_id)


@pytest.fixture
def first_step_start_always_collides(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """The database refuses every ``component.started`` insert as a duplicate number."""
    monkeypatch.setattr(events, "_sleep", lambda _seconds: None)

    def refuse(cursor: Any, statement: str, parameters: Any, context: Any) -> None:
        if (
            statement.lstrip().upper().startswith("INSERT INTO EVENT_LOG")
            and isinstance(parameters, dict)
            and parameters.get("event_type") == "component.started"
        ):
            raise psycopg.errors.UniqueViolation("duplicate key value (task_id, sequence)")

    event.listen(engine, "do_execute", refuse)
    try:
        yield
    finally:
        event.remove(engine, "do_execute", refuse)


def test_an_append_that_uses_up_its_retries_fails_the_step_in_the_normal_way(
    engine: Engine, first_step_start_always_collides: None
) -> None:
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        outcome = _run(engine, task_id, scope_id)

        assert outcome.status == "failed"
        first = outcome.steps[0]
        assert first.status == "failed"
        with engine.connect() as conn:
            attempt_status = conn.execute(
                select(runs.c.status).where(runs.c.run_id == first.run_id)
            ).scalar_one()
            first_events = [
                e["event_type"] for e in events.read_for_run(conn, task_id, first.run_id)
            ]
            sequences = [e["sequence"] for e in events.read(conn, task_id)]
        assert attempt_status == "failed"
        assert "component.failed" in first_events
        assert "run.failed" in first_events
        assert "component.started" not in first_events
        # Every event that was written took the next number: max + 1, no gaps.
        assert sequences == list(range(1, len(sequences) + 1))
    finally:
        _cleanup(engine, task_id)
