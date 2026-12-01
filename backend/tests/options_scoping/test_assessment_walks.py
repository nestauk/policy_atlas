"""Assessing the shortlisted options: the start route, the walks, the states and the rerun.

"Assess these N" (``POST /assessments``) opens one parent walk that runs one
child walk for each shortlisted option not yet assessed at its current design
version, then the report step. The option steps are stubs here; the walks,
the stored states and the refusals are real.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from policy_atlas.api import assessment_start
from policy_atlas.api.assessment_start import follow_on_assessment
from policy_atlas.api.deps import get_executor, get_runner_backends
from policy_atlas.core import events
from policy_atlas.core.schema import (
    capability_run,
    chunk,
    chunk_embedding,
    event_log,
    evidence_scope,
    option,
    option_assessment,
    runs,
    task_plan,
    task_source_snapshot,
)
from policy_atlas.options_scoping.assess.store import OPTION_ASSESSMENT_KEY
from policy_atlas.runtime import harness
from policy_atlas.runtime.capability_registry import latest_approved_plan_row
from policy_atlas.runtime.runner import RunPlanOutcome
from tests.api.org_support import Principal, tenancy_client
from tests.api.resource_support import (  # noqa: F401 — autouse teardown
    end_walks,
    remove_committed_tasks_after_walks,
)
from tests.api.test_longlist_routes import _Built, _org_build
from tests.api.test_longlist_start import RecordingExecutor
from tests.helpers import now, seed_scope
from tests.runtime.test_runner import _runner_backends

_ACTIVE = ("running", "paused")


@pytest.fixture
def walk_executor() -> Iterator[ThreadPoolExecutor]:
    """A real walk executor: the parent walk runs on it, as in the product."""
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="test-walks")
    yield executor
    executor.shutdown(wait=True)


def _client(
    tmp_path: Path, executor: Any
) -> Any:
    overrides: dict[Callable[..., object], Callable[..., object]] = {
        get_executor: lambda: executor,
        get_runner_backends: _runner_backends,
    }
    return tenancy_client(tmp_path, overrides=overrides)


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


def _assess(client: TestClient, engine: Engine, built: _Built, owner: Principal) -> dict[str, Any]:
    started = _start(client, built, owner)
    assert started.status_code == 202, started.text
    body: dict[str, Any] = started.json()
    body["status"] = _wait_for_walk(engine, uuid.UUID(body["capability_run_id"]))
    return body


def _failing_for(engine: Engine, failing: uuid.UUID) -> Callable[..., dict[str, Any]]:
    """An ``option_map`` that fails for one option and runs as built for the rest."""
    original, _ = harness._SCOPING_STEPS["option_map"]

    def step(conn: Any, **kwargs: Any) -> dict[str, Any]:
        row = conn.execute(
            select(option_assessment.c.option_id).where(
                option_assessment.c.option_assessment_id
                == uuid.UUID(kwargs["context"].context[OPTION_ASSESSMENT_KEY])
            )
        ).scalar_one()
        if row == failing:
            raise RuntimeError("the map could not be drawn")
        return original(conn, **kwargs)

    return step


# --- the start ---------------------------------------------------------------------


def test_a_start_assesses_the_shortlisted_options_with_no_finished_assessment(
    engine: Engine, tmp_path: Path
) -> None:
    executor = RecordingExecutor()
    with _client(tmp_path, executor) as (client, (owner, colleague, _)):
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
        card = client.get(f"/api/v1/tasks/{built.task_id}/options/{package}", headers=owner.headers)
        assert card.json()["assessment"]["capability_run_id"] == started.json()["capability_run_id"]
        end_walks(engine, built.task_id)


def test_a_second_start_with_nothing_new_is_refused(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    with _client(tmp_path, walk_executor) as (client, (owner, colleague, _)):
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
    executor = RecordingExecutor()
    with _client(tmp_path, executor) as (client, (owner, colleague, _)):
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
    executor = RecordingExecutor()  # opens each walk's row and leaves it running
    with _client(tmp_path, executor) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee")
        assert _start(client, built, owner).status_code == 202
        _shortlist(engine, built, "Mentoring")

        again = _start(client, built, owner)

        assert again.status_code == 409, again.text
        assert again.json()["error"]["code"] == "run_active"
        assert len(executor.submitted) == 1
        end_walks(engine, built.task_id)


def test_a_run_minted_but_never_opened_holds_the_task_for_a_minute_only(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assessment_start, "_PROCESS_STARTED", now() - timedelta(hours=1))
    executor = RecordingExecutor()
    with _client(tmp_path, executor) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee")
        with engine.begin() as conn:
            # A dispatch that failed before writing its walk row.
            stuck = seed_scope(
                conn, built.task_id, {}, intent="assessment", purpose="assessment"
            )

        fenced = _start(client, built, owner)
        with engine.begin() as conn:
            conn.execute(
                evidence_scope.update()
                .where(evidence_scope.c.evidence_scope_id == stuck)
                .values(created_at=now() - timedelta(minutes=2))
            )
        started = _start(client, built, owner)

        assert fenced.status_code == 409, fenced.text
        assert fenced.json()["error"]["code"] == "run_active"
        assert started.status_code == 202, started.text
        end_walks(engine, built.task_id)


def test_a_shortlist_of_eleven_is_refused_and_one_of_ten_is_accepted(
    engine: Engine, tmp_path: Path
) -> None:
    executor = RecordingExecutor()
    with _client(tmp_path, executor) as (client, (owner, colleague, _)):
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
    with _client(tmp_path, RecordingExecutor()) as (client, (owner, colleague, _)):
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


def test_one_option_failing_leaves_the_others_assessed_and_the_run_degraded(
    engine: Engine,
    tmp_path: Path,
    walk_executor: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _client(tmp_path, walk_executor) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        guarantee, mentoring, package = _shortlist(
            engine, built, "Youth guarantee", "Mentoring", "Guarantee package"
        )
        monkeypatch.setitem(
            harness._SCOPING_STEPS, "option_map", (_failing_for(engine, mentoring), "reads_backend")
        )

        run = _assess(client, engine, built, owner)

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
    walk_executor: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []
    with _client(tmp_path, walk_executor) as (client, (owner, colleague, _)):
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
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    with _client(tmp_path, walk_executor) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee", "Mentoring", "Guarantee package")
        run = _assess(client, engine, built, owner)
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
    walk_executor: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _client(tmp_path, walk_executor) as (client, (owner, colleague, _)):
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


def test_an_assessment_writes_no_embedding(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    def embeddings(task_id: uuid.UUID) -> int:
        with engine.connect() as conn:
            return int(
                conn.execute(
                    select(func.count())
                    .select_from(
                        chunk_embedding.join(chunk, chunk.c.chunk_id == chunk_embedding.c.chunk_id)
                    )
                    .where(
                        chunk.c.source_snapshot_id.in_(
                            select(task_source_snapshot.c.source_snapshot_id).where(
                                task_source_snapshot.c.task_id == task_id
                            )
                        )
                    )
                ).scalar_one()
            )

    with _client(tmp_path, walk_executor) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Youth guarantee", "Mentoring")
        before = embeddings(built.task_id)
        _assess(client, engine, built, owner)
        assert embeddings(built.task_id) == before


# --- unattended --------------------------------------------------------------------


def test_an_unattended_longlist_end_opens_the_assessment_of_at_most_ten_options(
    engine: Engine, tmp_path: Path
) -> None:
    executor = RecordingExecutor()
    with _client(tmp_path, executor) as (_client_, (owner, colleague, _)):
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
            backends=_runner_backends(),
            executor=executor,  # type: ignore[arg-type]
            user_id=owner.user_id,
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
