"""Assessing the shortlisted options: the start route, the walks, the states and the rerun.

"Assess these N" (``POST /assessments``) stores one ``queued`` parent walk that runs one
child walk for each shortlisted option not yet assessed at its current design
version, then the report step. The option steps are stubs here; the walks,
the stored states and the refusals are real.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.engine import Engine

from policy_atlas.api import assessment_start
from policy_atlas.api.assessment_start import follow_on_assessment
from policy_atlas.api.continuation import end_walk_tree
from policy_atlas.api.deps import get_runner_backends
from policy_atlas.api.locks import task_lock
from policy_atlas.core import events, limits
from policy_atlas.core.schema import (
    artefact,
    capability_run,
    event_log,
    option,
    option_assessment,
    runs,
    task,
    task_plan,
)
from policy_atlas.options_scoping.assess.store import OPTION_ASSESSMENT_KEY, STOPPED_RUN_REASON
from policy_atlas.runtime import assessment, harness, option_search
from policy_atlas.runtime.capability_registry import latest_approved_plan_row
from policy_atlas.runtime.runner import RunPlanOutcome
from tests.api.org_support import Principal, tenancy_client
from tests.api.resource_support import (  # noqa: F401 — autouse teardown
    await_walks_ended,
    delete_committed_tasks,
    end_walks,
    remove_committed_tasks_after_walks,
)
from tests.api.test_longlist_routes import _Built, _org_build
from tests.api.test_longlist_start import queued_runs
from tests.helpers import now, run_queued, seed_scope, seed_task_and_run, seed_walk
from tests.runtime.test_runner import _runner_backends

_ACTIVE = ("running", "paused")


def _client(tmp_path: Path) -> Any:
    overrides: dict[Callable[..., object], Callable[..., object]] = {
        get_runner_backends: _runner_backends,
    }
    return tenancy_client(tmp_path, overrides=overrides)


def _set_limits(monkeypatch: pytest.MonkeyPatch, **changes: Any) -> None:
    """Put changed limits in force, kept when the test app starts and installs its own."""
    monkeypatch.setattr(limits, "_current", replace(limits.current(), **changes))
    monkeypatch.setattr(limits, "install", lambda _limits: None)


def _shortlist(engine: Engine, built: _Built, *names: str) -> list[uuid.UUID]:
    """Give the named options a place (in that order) and take every other off."""
    with engine.begin() as conn:
        conn.execute(
            option.update().where(option.c.task_id == built.task_id).values(shortlist_state=None)
        )
        for name in names:
            conn.execute(
                option.update()
                .where(option.c.option_id == built.options[name])
                .values(shortlist_state="added_by_you")
            )
    return [built.options[name] for name in names]


def _extra_options(engine: Engine, built: _Built, count: int) -> list[uuid.UUID]:
    """Add ``count`` shortlisted options to the built longlist."""
    ids = []
    with engine.begin() as conn:
        for index in range(count):
            option_id = uuid.uuid4()
            ids.append(option_id)
            conn.execute(
                option.insert().values(
                    option_id=option_id,
                    task_id=built.task_id,
                    name=f"Extra option {index:02d}",
                    description="An option.",
                    design={"name": "x", "description": "x", "design_features": []},
                    outcomes=[],
                    origin="suggested",
                    state="included",
                    secondary_lever_types=[],
                    shortlist_state="proposed",
                    created_at=now(),
                    updated_at=now(),
                )
            )
    return ids


def _seed_assessment(
    engine: Engine,
    built: _Built,
    option_id: uuid.UUID,
    *,
    state: str,
    design_version: int = 1,
    generation: int = 1,
) -> uuid.UUID:
    assessment_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            option_assessment.insert().values(
                option_assessment_id=assessment_id,
                task_id=built.task_id,
                option_id=option_id,
                design_version=design_version,
                generation=generation,
                state=state,
                failure_reason="It broke." if state == "failed" else None,
                plan_version=1,
                created_at=now(),
                updated_at=now(),
            )
        )
    return assessment_id


def _rows(engine: Engine, task_id: uuid.UUID) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(option_assessment)
                .where(option_assessment.c.task_id == task_id)
                .order_by(option_assessment.c.created_at, option_assessment.c.generation)
            )
        )


def _wait_for_walk(engine: Engine, walk_id: uuid.UUID, timeout: float = 60.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            status = conn.execute(
                select(capability_run.c.status).where(
                    capability_run.c.capability_run_id == walk_id
                )
            ).scalar_one_or_none()
        if status is not None and status not in _ACTIVE:
            return str(status)
        time.sleep(0.1)
    raise AssertionError(f"walk {walk_id} did not end")


def _start(client: TestClient, built: _Built, owner: Principal) -> Any:
    return client.post(f"/api/v1/tasks/{built.task_id}/assessments", headers=owner.headers)


def _run_on_worker(client: TestClient, task_id: uuid.UUID) -> None:
    """Run the task's queued runs on a worker, to their end.

    The worker runs with the runner backends the client's app is given (a
    dependency override reaches only the routes, not the worker).
    """
    app: Any = client.app
    backends = app.dependency_overrides.get(get_runner_backends, _runner_backends)()
    run_queued(app, task_id, backends=backends)


def _assess(client: TestClient, engine: Engine, built: _Built, owner: Principal) -> dict[str, Any]:
    """Start an assessment and run it on a worker to its end."""
    started = _start(client, built, owner)
    assert started.status_code == 202, started.text
    body: dict[str, Any] = started.json()
    _run_on_worker(client, built.task_id)
    body["status"] = _wait_for_walk(engine, uuid.UUID(body["capability_run_id"]))
    return body


def _failing_for(engine: Engine, failing: uuid.UUID) -> Callable[..., dict[str, Any]]:
    """An ``option_map`` that fails for one option and runs as built for the rest."""
    original, _ = harness._SCOPING_STEPS["option_map"]

    def step(io: Any, **kwargs: Any) -> dict[str, Any]:
        with io.read() as conn:
            row = conn.execute(
                select(option_assessment.c.option_id).where(
                    option_assessment.c.option_assessment_id
                    == uuid.UUID(kwargs["context"].context[OPTION_ASSESSMENT_KEY])
                )
            ).scalar_one()
        if row == failing:
            raise RuntimeError("the map could not be drawn")
        return original(io, **kwargs)

    return step


# --- the start ---------------------------------------------------------------------


def test_a_start_assesses_the_shortlisted_options_with_no_finished_assessment(
    engine: Engine, tmp_path: Path
) -> None:
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        guarantee, mentoring, package = _shortlist(
            engine, built, "Youth guarantee", "Mentoring", "Guarantee package"
        )
        _seed_assessment(engine, built, guarantee, state="assessed")
        # Assessed, but at a design the option has since left.
        _seed_assessment(engine, built, mentoring, state="assessed")
        with engine.begin() as conn:
            conn.execute(
                option.update().where(option.c.option_id == mentoring).values(design_version=2)
            )

        started = _start(client, built, owner)

        assert started.status_code == 202, started.text
        opened = {
            (row.option_id, row.design_version, row.generation, row.state)
            for row in _rows(engine, built.task_id)
            if str(row.option_assessment_id) in started.json()["option_assessment_ids"]
        }
        assert opened == {(mentoring, 2, 1, "queued"), (package, 1, 1, "queued")}
        with engine.connect() as conn:
            stored = conn.execute(
                select(capability_run.c.status, capability_run.c.start_surface).where(
                    capability_run.c.capability_run_id
                    == uuid.UUID(started.json()["capability_run_id"])
                )
            ).one()
        assert tuple(stored) == ("queued", "assess")
        card = client.get(f"/api/v1/tasks/{built.task_id}/options/{package}", headers=owner.headers)
        assert card.json()["assessment"]["capability_run_id"] == started.json()["capability_run_id"]
        end_walks(engine, built.task_id)


def test_a_second_start_with_nothing_new_is_refused(
    engine: Engine, tmp_path: Path
) -> None:
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee", "Mentoring")
        first = _assess(client, engine, built, owner)
        assert first["status"] == "succeeded"

        again = _start(client, built, owner)

        assert again.status_code == 409, again.text
        assert again.json()["error"]["code"] == "nothing_to_assess"


def test_a_failed_option_is_picked_up_as_a_new_generation_and_the_others_are_not(
    engine: Engine, tmp_path: Path
) -> None:
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        guarantee, mentoring = _shortlist(engine, built, "Youth guarantee", "Mentoring")
        _seed_assessment(engine, built, guarantee, state="assessed")
        _seed_assessment(engine, built, mentoring, state="failed")

        started = _start(client, built, owner)

        assert started.status_code == 202, started.text
        new = [
            (row.option_id, row.generation)
            for row in _rows(engine, built.task_id)
            if str(row.option_assessment_id) in started.json()["option_assessment_ids"]
        ]
        assert new == [(mentoring, 2)]
        end_walks(engine, built.task_id)


def test_a_start_while_another_walk_runs_is_refused(engine: Engine, tmp_path: Path) -> None:
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee")
        assert _start(client, built, owner).status_code == 202
        _shortlist(engine, built, "Mentoring")

        again = _start(client, built, owner)

        assert again.status_code == 409, again.text
        assert again.json()["error"]["code"] == "run_active"
        assert len(queued_runs(engine, built.task_id)) == 1
        end_walks(engine, built.task_id)


def test_an_assessment_record_with_no_run_row_does_not_hold_the_task(
    engine: Engine, tmp_path: Path
) -> None:
    """The stored run is the fence: nothing is held in memory, so an intent
    record whose run row never came does not refuse the next start."""
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee")
        with engine.begin() as conn:
            seed_scope(conn, built.task_id, {}, intent="assessment", purpose="assessment")

        started = _start(client, built, owner)

        assert started.status_code == 202, started.text
        assert [str(row.capability_run_id) for row in queued_runs(engine, built.task_id)] == [
            started.json()["capability_run_id"]
        ]


def test_a_shortlist_of_eleven_is_refused_and_one_of_ten_is_accepted(
    engine: Engine, tmp_path: Path
) -> None:
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee")
        extra = _extra_options(engine, built, 10)

        refused = _start(client, built, owner)
        assert refused.status_code == 409, refused.text
        assert refused.json()["error"]["code"] == "too_many_options"
        assert _rows(engine, built.task_id) == []

        with engine.begin() as conn:
            conn.execute(
                option.update().where(option.c.option_id == extra[0]).values(shortlist_state=None)
            )
        accepted = _start(client, built, owner)
        assert accepted.status_code == 202, accepted.text
        assert len(accepted.json()["option_assessment_ids"]) == 10
        end_walks(engine, built.task_id)


def test_an_option_off_the_shortlist_keeps_its_assessment_and_its_read(
    engine: Engine, tmp_path: Path
) -> None:
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        (guarantee,) = _shortlist(engine, built, "Youth guarantee")
        assessment_id = _seed_assessment(engine, built, guarantee, state="assessed")
        _shortlist(engine, built)

        read = client.get(
            f"/api/v1/tasks/{built.task_id}/options/{guarantee}/assessment",
            headers=owner.headers,
        )

        assert read.status_code == 200, read.text
        body = read.json()
        assert (body["option_assessment_id"], body["state"], body["current"]) == (
            str(assessment_id),
            "assessed",
            True,
        )
        card = client.get(
            f"/api/v1/tasks/{built.task_id}/options/{guarantee}", headers=owner.headers
        )
        assert card.json()["assessment"] == {
            "state": "assessed",
            "failure_reason": None,
            "current": True,
            "capability_run_id": None,
        }


# --- the walks ---------------------------------------------------------------------


_Failed = tuple[_Built, list[uuid.UUID], dict[str, Any]]


@pytest.fixture(scope="module")
def one_of_three_failed(
    engine: Engine, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[_Failed]:
    """Three options assessed, the map failing for "Mentoring"; for tests that only read it."""
    with (
        _client(tmp_path_factory.mktemp("failed")) as (client, (owner, colleague, _)),
        pytest.MonkeyPatch.context() as patch,
    ):
        built = _org_build(engine, owner, colleague, linked=False)
        options = _shortlist(engine, built, "Youth guarantee", "Mentoring", "Guarantee package")
        failing = _failing_for(engine, options[1])
        patch.setitem(harness._SCOPING_STEPS, "option_map", (failing, "reads_backend"))
        run = _assess(client, engine, built, owner)
    yield built, options, run
    await_walks_ended(engine, [built.task_id])
    delete_committed_tasks(engine, [built.task_id])


def test_one_option_failing_leaves_the_others_assessed_and_the_run_degraded(
    engine: Engine, one_of_three_failed: _Failed
) -> None:
    built, (guarantee, mentoring, package), run = one_of_three_failed

    assert run["status"] == "degraded"
    states = {
        row.option_id: (row.state, row.failure_reason) for row in _rows(engine, built.task_id)
    }
    assert states[guarantee] == ("assessed", None)
    assert states[package] == ("assessed", None)
    assert states[mentoring][0] == "failed"
    assert "option map step failed" in states[mentoring][1]


def test_an_option_moves_through_every_state_and_each_is_readable_while_it_runs(
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        (guarantee,) = _shortlist(engine, built, "Youth guarantee")
        url = f"/api/v1/tasks/{built.task_id}/options/{guarantee}/assessment"

        for name in ("option_search_plan", "option_screen", "scheme_ledger", "option_map",
                     "page_write", "option_preferences"):
            original, key = harness._SCOPING_STEPS[name]

            def reading(conn: Any, _original: Any = original, **kwargs: Any) -> dict[str, Any]:
                seen.append(client.get(url, headers=owner.headers).json()["state"])
                return dict(_original(conn, **kwargs))

            monkeypatch.setitem(harness._SCOPING_STEPS, name, (reading, key))

        _assess(client, engine, built, owner)
        seen.append(client.get(url, headers=owner.headers).json()["state"])

    states = [state for index, state in enumerate(seen) if index == 0 or seen[index - 1] != state]
    assert states == ["queued", "searching", "reading", "analysing", "writing", "assessed"]


def test_the_report_step_runs_after_every_option_walk_has_ended(
    engine: Engine, one_of_three_failed: _Failed
) -> None:
    # One of the three walks fails; the report waits for it as for the others.
    _built, _options, run = one_of_three_failed
    parent = uuid.UUID(run["capability_run_id"])
    with engine.connect() as conn:
        children_ended = conn.execute(
            select(func.max(capability_run.c.ended_at)).where(
                capability_run.c.parent_capability_run_id == parent
            )
        ).scalar_one()
        report_started = conn.execute(
            select(runs.c.started_at)
            .where(runs.c.capability_run_id == parent)
            .where(
                runs.c.run_id.in_(
                    select(event_log.c.run_id)
                    .where(event_log.c.event_type == "run.started")
                    .where(event_log.c.payload["component"].astext == "scoping_report")
                )
            )
        ).scalar_one()
        children = conn.execute(
            select(func.count()).where(capability_run.c.parent_capability_run_id == parent)
        ).scalar_one()
    assert children == 3
    assert report_started >= children_ended


def test_the_rerun_finds_the_stored_search_plan_and_makes_none(
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        guarantee, mentoring = _shortlist(engine, built, "Youth guarantee", "Mentoring")
        original = harness._SCOPING_STEPS["option_map"]
        monkeypatch.setitem(
            harness._SCOPING_STEPS, "option_map", (_failing_for(engine, mentoring), "reads_backend")
        )
        _assess(client, engine, built, owner)
        monkeypatch.setitem(harness._SCOPING_STEPS, "option_map", original)

        second = _assess(client, engine, built, owner)

        rows = _rows(engine, built.task_id)
        assert [(row.option_id, row.generation, row.state) for row in rows][-1] == (
            mentoring,
            2,
            "assessed",
        )
        assert sum(1 for row in rows if row.option_id == guarantee) == 1
        assert rows[-1].search_plan == next(
            row.search_plan for row in rows if row.option_id == mentoring and row.generation == 1
        )
        with engine.connect() as conn:
            made = [
                entry["payload"]["made"]
                for entry in events.read(conn, built.task_id)
                if entry["event_type"] == "component.completed"
                and entry["payload"].get("component") == "option_search_plan"
            ]
            second_children = conn.execute(
                select(func.count()).where(
                    capability_run.c.parent_capability_run_id
                    == uuid.UUID(second["capability_run_id"])
                )
            ).scalar_one()
        assert made == [1, 1, 0]
        assert second_children == 1


# --- unattended --------------------------------------------------------------------


def test_an_unattended_longlist_end_opens_the_assessment_of_at_most_ten_options(
    engine: Engine, tmp_path: Path
) -> None:
    with _client(tmp_path) as (_client_, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee")
        extra = _extra_options(engine, built, 11)
        with engine.begin() as conn:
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

        opened = follow_on_assessment(
            engine,
            task_id=built.task_id,
            ended=RunPlanOutcome(
                status="succeeded", steps=[], flagged_events=[], capability_run_id=built.walk_id
            ),
        )

        assert opened is not None
        rows = _rows(engine, built.task_id)
        option_of = {row.option_assessment_id: row.option_id for row in rows}
        # The shortlist's order: the reader's own place, then the picks by name. The rows
        # share one creation time, so the order is read from the run's own list.
        assert len(option_of) == 10
        assert [option_of[i] for i in opened.option_assessment_ids] == [
            built.options["Youth guarantee"],
            *extra[:9],
        ]
        with engine.connect() as conn:
            decisions = [
                entry["payload"]
                for entry in events.read(conn, built.task_id)
                if entry["event_type"] == "steering.decision"
            ]
        assert len(decisions) == 1
        assert decisions[0]["decided_by"] == "standing_default"
        assert decisions[0]["capability_run_id"] == str(built.walk_id)
        assert decisions[0]["interpreted_action"]["capability_run_id"] == str(
            opened.capability_run_id
        )
        end_walks(engine, built.task_id)


# --- the walks' lifecycle ----------------------------------------------------------


def _own_walk(engine: Engine, kwargs: dict[str, Any]) -> uuid.UUID:
    """The option walk a stubbed step runs in, read from its assessment row."""
    with engine.connect() as conn:
        walk: uuid.UUID = conn.execute(
            select(option_assessment.c.capability_run_id).where(
                option_assessment.c.option_assessment_id
                == uuid.UUID(kwargs["context"].context[OPTION_ASSESSMENT_KEY])
            )
        ).scalar_one()
    return walk


def _until_cut_off(engine: Engine, name: str) -> Callable[..., dict[str, Any]]:
    """A step that waits until its own walk is marked ``interrupted``, then runs as built."""
    original, _ = harness._SCOPING_STEPS[name]

    def step(conn: Any, **kwargs: Any) -> dict[str, Any]:
        walk = _own_walk(engine, kwargs)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            with engine.connect() as other:
                status = other.execute(
                    select(capability_run.c.status).where(
                        capability_run.c.capability_run_id == walk
                    )
                ).scalar_one()
            if status == "interrupted":
                break
            time.sleep(0.1)
        return dict(original(conn, **kwargs))

    return step


def test_an_option_walk_past_its_time_limit_stops_before_its_next_step(
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_limits(monkeypatch, assess_walk_limit_s=1.0)
    mapped: list[uuid.UUID] = []
    original_map, map_key = harness._SCOPING_STEPS["option_map"]

    def option_map(conn: Any, **kwargs: Any) -> dict[str, Any]:
        mapped.append(_own_walk(engine, kwargs))
        return dict(original_map(conn, **kwargs))

    monkeypatch.setitem(
        harness._SCOPING_STEPS,
        "scheme_ledger",
        (_until_cut_off(engine, "scheme_ledger"), harness._SCOPING_STEPS["scheme_ledger"][1]),
    )
    monkeypatch.setitem(harness._SCOPING_STEPS, "option_map", (option_map, map_key))
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee")

        _assess(client, engine, built, owner)
        (row,) = _rows(engine, built.task_id)
        _wait_for_walk(engine, row.capability_run_id)

    assert mapped == []
    assert row.state == "failed"
    assert "after it started, the most one option may take" in row.failure_reason


def test_an_option_walk_cut_off_during_a_step_stores_none_of_that_steps_writes(
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = harness._SCOPING_STEPS["page_write"][1]
    write_when_cut_off = _until_cut_off(engine, "page_write")
    written: list[uuid.UUID] = []
    cut_step: list[uuid.UUID] = []

    def page_write(conn: Any, **kwargs: Any) -> dict[str, Any]:
        # The walk passes its time limit while its page is being written.
        walk = _own_walk(engine, kwargs)
        with engine.begin() as other:
            other.execute(
                capability_run.update()
                .where(capability_run.c.capability_run_id == walk)
                .values(
                    started_at=now()
                    - timedelta(seconds=limits.current().assess_walk_limit_s + 60)
                )
            )
        cut_step.append(kwargs["run_id"])
        result = dict(write_when_cut_off(conn, **kwargs))
        written.append(uuid.UUID(result["artefact_id"]))
        return result

    monkeypatch.setitem(harness._SCOPING_STEPS, "page_write", (page_write, key))
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee")

        _assess(client, engine, built, owner)
        (walk,) = [row.capability_run_id for row in _rows(engine, built.task_id)]
        # The cut-off walk's thread runs on: wait until its step has ended.
        deadline = time.monotonic() + 30
        running = 1
        while (not written or running) and time.monotonic() < deadline:
            time.sleep(0.1)
            with engine.connect() as conn:
                running = conn.execute(
                    select(func.count())
                    .select_from(runs)
                    .where(runs.c.capability_run_id == walk)
                    .where(runs.c.status == "running")
                ).scalar_one()
        (row,) = _rows(engine, built.task_id)
        with engine.connect() as conn:
            stored = conn.execute(
                select(func.count())
                .select_from(artefact)
                .where(artefact.c.artefact_id.in_(written))
            ).scalar_one()
            cut_status = conn.execute(
                select(runs.c.status).where(runs.c.run_id.in_(cut_step))
            ).scalars().all()
        # What a reader sees: the option's card, as the browser asks for it.
        card = client.get(
            f"/api/v1/tasks/{built.task_id}/options/{row.option_id}", headers=owner.headers
        ).json()["assessment"]

    assert len(written) == 1
    assert running == 0
    assert stored == 0
    assert "succeeded" not in cut_status
    assert card["state"] == "failed"
    assert [card.get(name) for name in ("headline", "artefact_id", "page", "sections")] == [
        None
    ] * 4
    assert "after it started, the most one option may take" in card["failure_reason"]
    assert (row.headline, row.ratings, row.artefact_id, row.sections) == (None, None, None, None)
    assert row.state == "failed"
    assert "after it started, the most one option may take" in row.failure_reason


class _JoinLooks:
    """Counts the join's reads of its running children, so a step can wait for a whole look."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._reads = 0
        self._changed = threading.Condition()
        read = option_search._running_since_before

        def counted(*args: Any, **kwargs: Any) -> dict[uuid.UUID, Any]:
            try:
                return read(*args, **kwargs)
            finally:
                with self._changed:
                    self._reads += 1
                    self._changed.notify_all()

        monkeypatch.setattr(option_search, "_running_since_before", counted)

    def wait_for_a_whole_look(self) -> bool:
        """Wait until the join has looked at the children once, from now, cuts written.

        Each look reads once: three reads from now take in the look under way,
        one whole look begun after now and the read of the next, which comes
        after that look's cuts. The time-out only fails the test.
        """
        with self._changed:
            target = self._reads + 3
            return self._changed.wait_for(lambda: self._reads >= target, timeout=30)


def _assess_one_queued_behind_another(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, waited_s: float
) -> None:
    """Assess two options on one worker; the second waited ``waited_s`` for it.

    No clock moves: while the first walk runs, the second walk's stored start
    (written at the fan-out, while it waits) is set ``waited_s`` back, and each
    walk holds its step until the join has looked at it. The second walk's row
    then opens with its own start, and the join looks again while it runs.
    """
    one_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="test-assess")
    monkeypatch.setattr(assessment, "assess_pool", lambda: one_worker)
    looks = _JoinLooks(monkeypatch)
    queued_behind: list[int] = []
    looked: list[bool] = []
    original, key = harness._SCOPING_STEPS["option_search_plan"]

    def step(conn: Any, **kwargs: Any) -> dict[str, Any]:
        walk = _own_walk(engine, kwargs)
        with engine.begin() as other:
            parent = other.execute(
                select(capability_run.c.parent_capability_run_id).where(
                    capability_run.c.capability_run_id == walk
                )
            ).scalar_one()
            queued_behind.append(
                other.execute(
                    capability_run.update()
                    .where(capability_run.c.parent_capability_run_id == parent)
                    .where(capability_run.c.status == "queued")
                    .values(started_at=now() - timedelta(seconds=waited_s))
                ).rowcount
            )
        looked.append(looks.wait_for_a_whole_look())
        return dict(original(conn, **kwargs))

    monkeypatch.setitem(harness._SCOPING_STEPS, "option_search_plan", (step, key))
    try:
        with _client(tmp_path) as (client, (owner, colleague, _)):
            built = _org_build(engine, owner, colleague, linked=False)
            _shortlist(engine, built, "Youth guarantee", "Mentoring")

            run = _assess(client, engine, built, owner)
    finally:
        one_worker.shutdown(wait=True)

    assert [row.state for row in _rows(engine, built.task_id)] == ["assessed", "assessed"]
    assert run["status"] == "succeeded"
    assert queued_behind == [1, 0], "the second option's walk did not wait behind the first"
    assert looked == [True, True], "the join did not look at a walk while it ran"


def test_an_option_walk_queued_for_the_shared_pool_is_not_failed_for_time(
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Waited past one walk's limit, then ran inside it from its own start.
    _assess_one_queued_behind_another(
        engine, tmp_path, monkeypatch, waited_s=limits.current().assess_walk_limit_s + 60
    )


def test_an_option_walk_queued_past_the_whole_wait_then_run_inside_it_is_not_failed(
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Waited past the wait's ceiling, then ran inside it from its own start; the
    # walk limit is set above the ceiling so only the ceiling is in play.
    ceiling = limits.current().assess_wait_ceiling_s
    _set_limits(monkeypatch, assess_walk_limit_s=2 * ceiling)
    _assess_one_queued_behind_another(engine, tmp_path, monkeypatch, waited_s=ceiling + 60)


def test_the_wait_running_out_fails_the_option_still_being_assessed(
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_limits(monkeypatch, assess_wait_ceiling_s=1.0)
    monkeypatch.setitem(
        harness._SCOPING_STEPS,
        "option_search_plan",
        (
            _until_cut_off(engine, "option_search_plan"),
            harness._SCOPING_STEPS["option_search_plan"][1],
        ),
    )
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee")

        _assess(client, engine, built, owner)
        (row,) = _rows(engine, built.task_id)
        _wait_for_walk(engine, row.capability_run_id)

    assert row.state == "failed"
    assert "the most the run waits" in row.failure_reason


def _seed_option_walk(
    engine: Engine, built: _Built, assessment_id: uuid.UUID, *, parent_status: str
) -> uuid.UUID:
    """A parent assessment walk and one running option walk under it, for one row."""
    with engine.begin() as conn:
        parent = seed_walk(
            conn,
            built.task_id,
            purpose="assessment",
            status=parent_status,
            context={"option_assessment_ids": [str(assessment_id)]},
        )
        child = seed_walk(
            conn,
            built.task_id,
            purpose="assessment",
            status="running",
            parent=parent.walk_id,
            context={OPTION_ASSESSMENT_KEY: str(assessment_id)},
        )
    return child.walk_id


def test_a_start_while_an_option_walk_still_runs_is_refused(
    engine: Engine, tmp_path: Path
) -> None:
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        guarantee, _mentoring = _shortlist(engine, built, "Youth guarantee", "Mentoring")
        running = _seed_assessment(engine, built, guarantee, state="analysing")
        # The parent has ended; its option walk runs on.
        _seed_option_walk(engine, built, running, parent_status="degraded")

        refused = _start(client, built, owner)

        assert refused.status_code == 409, refused.text
        assert refused.json()["error"]["code"] == "run_active"
        assert [row.state for row in _rows(engine, built.task_id)] == ["analysing"]
        end_walks(engine, built.task_id)


def test_a_stale_row_on_its_way_is_failed_by_the_next_start(
    engine: Engine, tmp_path: Path
) -> None:
    with _client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        (guarantee,) = _shortlist(engine, built, "Youth guarantee")
        stale = _seed_assessment(engine, built, guarantee, state="analysing")

        started = _start(client, built, owner)

        assert started.status_code == 202, started.text
        states = {
            row.option_assessment_id: (row.state, row.failure_reason)
            for row in _rows(engine, built.task_id)
        }
        assert states[stale] == ("failed", STOPPED_RUN_REASON)
        end_walks(engine, built.task_id)


def test_an_interrupted_option_walk_fails_its_own_row_only(
    engine: Engine, tmp_path: Path
) -> None:
    with _client(tmp_path) as (_client_, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        guarantee, mentoring = _shortlist(engine, built, "Youth guarantee", "Mentoring")
        own = _seed_assessment(engine, built, guarantee, state="analysing")
        sibling = _seed_assessment(engine, built, mentoring, state="reading")
        walk = _seed_option_walk(engine, built, own, parent_status="running")

        with engine.begin() as conn:
            task_lock(conn, built.task_id)
            end_walk_tree(
                conn,
                task_id=built.task_id,
                root_id=walk,
                status="interrupted",
                children=False,
            )

        states = {row.option_assessment_id: row.state for row in _rows(engine, built.task_id)}
        assert states == {own: "failed", sibling: "reading"}
        end_walks(engine, built.task_id)


def test_a_start_whose_commit_fails_leaves_the_task_free_to_start(
    engine: Engine, tmp_path: Path
) -> None:
    with _client(tmp_path) as (_client_, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee")
        failed_once: list[bool] = []

        def fail_first_commit(_cursor: Any, statement: str, *_args: Any) -> None:
            # The events are written at commit: the first commit fails there.
            if not failed_once and statement.lstrip().upper().startswith("INSERT INTO EVENT_LOG"):
                failed_once.append(True)
                raise RuntimeError("the database went away")

        def open_walk() -> Any:
            return assessment_start.open_assessment_walk(
                engine,
                task_id=built.task_id,
                user_id=owner.user_id,
                user_cap=None,
            )

        event.listen(engine, "do_execute", fail_first_commit)
        try:
            with pytest.raises(RuntimeError):
                open_walk()
        finally:
            event.remove(engine, "do_execute", fail_first_commit)
        opened = open_walk()

        assert len(opened.option_assessment_ids) == 1
        end_walks(engine, built.task_id)


def test_the_unattended_follow_on_is_never_refused_by_the_owners_run_limit(
    engine: Engine, tmp_path: Path
) -> None:
    """The follow-on runs after a walk the owner already started: it is stored
    ``queued`` even when the owner's limit is full."""
    with _client(tmp_path) as (_client_, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee")
        with engine.begin() as conn:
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
            # The owner's other task holds the one run a limit of one allows.
            other, _run = seed_task_and_run(conn)
            conn.execute(
                task.update().where(task.c.task_id == other).values(owner_user_id=owner.user_id)
            )
            seed_walk(conn, other, status="running")
        with pytest.raises(assessment_start.AssessmentRefused) as refused:
            assessment_start.open_assessment_walk(
                engine, task_id=built.task_id, user_id=owner.user_id, user_cap=1
            )
        assert refused.value.reason == "user_capacity"

        opened = follow_on_assessment(
            engine,
            task_id=built.task_id,
            ended=RunPlanOutcome(
                status="succeeded", steps=[], flagged_events=[], capability_run_id=built.walk_id
            ),
        )

        assert opened is not None
        assert [
            (row.capability_run_id, row.start_surface)
            for row in queued_runs(engine, built.task_id)
        ] == [(opened.capability_run_id, "follow_on")]
        end_walks(engine, other)

