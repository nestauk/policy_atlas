"""A run whose worker dies inside a step goes on, on another worker, from that step.

The step's open attempt is closed as ``cut`` and the stream says what happened
(``stage.restarted``, ``run.resumed``); a fan-out's children are taken as they
are found, under their own ids.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine

from policy_atlas.api.routers import sse
from policy_atlas.core import events
from policy_atlas.core.schema import capability_run, runs
from policy_atlas.runtime import runner as runner_module
from tests.helpers import delete_task_data
from tests.runtime.resume_harness import drive, quiet_queue, walk_statuses
from tests.runtime.step_checks import task_rows
from tests.runtime.test_resume_parity import _evidence_search, _longlist
from tests.runtime.test_runner import _runner_backends

pytestmark = pytest.mark.slow

__all__ = ["quiet_queue"]


@pytest.fixture
def cleanup(engine: Engine) -> Iterator[list[uuid.UUID]]:
    tasks: list[uuid.UUID] = []
    yield tasks
    with engine.begin() as conn:
        for task_id in tasks:
            delete_task_data(conn, task_id)


def _in_step(component: str) -> Any:
    """``when`` for ``drive(kill_in=...)``: the harness runs ``component`` (registry name)."""

    def when(*_args: Any, **kwargs: Any) -> bool:
        return bool(kwargs["config"].component == component)

    return when


def _frames(engine: Engine, task_id: uuid.UUID) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = events.read(conn, task_id)
        return sse._map_rows(conn, task_id=task_id, rows=rows, through=None)


@pytest.mark.usefixtures("quiet_queue")
@pytest.mark.parametrize("component", ["acquire", "screen"])
def test_a_run_killed_inside_a_step_goes_on_from_that_step_and_says_so(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, cleanup: list[uuid.UUID], component: str
) -> None:
    """``acquire`` is the first step (no state stored yet); ``screen`` comes later."""
    clean_task = _evidence_search(engine)
    cleanup.append(clean_task)
    with monkeypatch.context() as patched:
        drive(engine, clean_task, _runner_backends(), patched)

    task_id = _evidence_search(engine)
    cleanup.append(task_id)
    with monkeypatch.context() as patched:
        driven = drive(
            engine,
            task_id,
            _runner_backends(),
            patched,
            kill_in=(runner_module, "run_harness", _in_step(component)),
        )
    assert not driven.errors
    with engine.connect() as conn:
        statuses = conn.execute(
            select(runs.c.status).where(runs.c.task_id == task_id)
        ).scalars().all()
    assert statuses.count("cut") == 1
    frames = _frames(engine, task_id)
    restarted = [frame for frame in frames if frame["type"] == "stage.restarted"]
    resumed = [frame for frame in frames if frame["type"] == "run.resumed"]
    assert len(restarted) == 1 and len(resumed) == 1
    assert resumed[0]["stage"] == restarted[0]["stage"] is not None
    assert resumed[0]["label"]
    with engine.connect() as conn:
        walk_id = conn.execute(
            select(capability_run.c.capability_run_id).where(capability_run.c.task_id == task_id)
        ).scalar_one()
        attempts = conn.execute(select(runs.c.status).where(runs.c.task_id == task_id)).all()
        stages = sse.walk_stages(conn, task_id=task_id, walk_ids=[walk_id])[walk_id]
    # No attempt is left open, and the stage list the browser reads has none started for ever.
    assert "running" not in {status for (status,) in attempts}
    assert [stage.stage for stage in stages if stage.status == "started"] == []
    assert walk_statuses(engine, task_id) == walk_statuses(engine, clean_task)
    assert task_rows(engine, task_id) == {
        **task_rows(engine, clean_task),
        "event:run.resumed": 1,
        "event:run.opened": 1 + (component == "acquire"),
    }


@pytest.mark.usefixtures("quiet_queue")
def test_a_resumed_parent_takes_its_children_again_under_their_own_ids(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, cleanup: list[uuid.UUID]
) -> None:
    """The worker dies inside an option search; every search ends, none is added."""
    task_id = _longlist(engine)
    cleanup.append(task_id)

    def in_a_child_search(*_args: Any, **kwargs: Any) -> bool:
        io = _args[0]
        if kwargs["config"].component != "acquire":
            return False
        with engine.connect() as conn:
            parent = conn.execute(
                select(capability_run.c.parent_capability_run_id).where(
                    capability_run.c.capability_run_id == io.capability_run_id
                )
            ).scalar_one()
        return parent is not None

    with monkeypatch.context() as patched:
        driven = drive(
            engine,
            task_id,
            _runner_backends(),
            patched,
            kill_in=(runner_module, "run_harness", in_a_child_search),
        )
    assert not driven.errors
    with engine.connect() as conn:
        children = conn.execute(
            select(capability_run.c.capability_run_id, capability_run.c.status).where(
                capability_run.c.task_id == task_id,
                capability_run.c.parent_capability_run_id.is_not(None),
            )
        ).all()
        cut = conn.execute(
            select(runs.c.capability_run_id).where(
                runs.c.task_id == task_id, runs.c.status == "cut"
            )
        ).scalars().all()
        recorded = sse_children(conn, task_id)
    assert sorted(child.capability_run_id for child in children) == sorted(recorded)
    assert {child.status for child in children} == {"succeeded"}
    # The search the worker died in was cut, with any other walk it left half
    # done (the parent's own step may have been running too).
    assert set(cut) & set(recorded)


def sse_children(conn: Any, task_id: uuid.UUID) -> list[uuid.UUID]:
    """The children the longlist's fan-out recorded."""
    from policy_atlas.runtime.option_search import dispatched_children

    parent = conn.execute(
        select(capability_run.c.capability_run_id).where(
            capability_run.c.task_id == task_id,
            capability_run.c.parent_capability_run_id.is_(None),
        )
    ).scalar_one()
    return dispatched_children(conn, task_id=task_id, parent_id=parent) or []


@pytest.mark.usefixtures("quiet_queue")
def test_a_resumed_run_is_counted_once_in_runs_resumed(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    cleanup: list[uuid.UUID],
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("METRICS_NAMESPACE", "PolicyAtlas")
    task_id = _evidence_search(engine)
    cleanup.append(task_id)
    with monkeypatch.context() as patched:
        driven = drive(
            engine,
            task_id,
            _runner_backends(),
            patched,
            kill_in=(runner_module, "run_harness", _in_step("screen")),
        )
    assert not driven.errors
    resumed = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if line.startswith('{"_aws"') and '"RunsResumed"' in line
    ]
    assert [(line["RunsResumed"], line["Capability"]) for line in resumed] == [
        (1.0, "evidence_search")
    ]
