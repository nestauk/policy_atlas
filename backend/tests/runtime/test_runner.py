"""Runner tests for the task-017 EB capability-runner core."""

from __future__ import annotations

import threading
import uuid
from typing import Any, cast

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import Connection, Engine

import policy_atlas.runtime.runner as runner_module
from policy_atlas.api import run_end
from policy_atlas.core import events
from policy_atlas.core.fixtures import get_source
from policy_atlas.core.schema import (
    capability_run,
    chunk,
    evidence_scope,
    extraction_result,
    runs,
    source_snapshot,
    task,
)
from policy_atlas.evidence_search.assess.screen import ScreenContext, screen_sources
from policy_atlas.evidence_search.corpus.characterise import CharacteriseFailure
from policy_atlas.evidence_search.extract.extract import KNOWN_PROFILE_IDS
from policy_atlas.evidence_search.sourcing.ingest_upload import ingest_upload
from policy_atlas.runtime import fencing, harness
from policy_atlas.runtime.runner import RunnerBackends, run_plan
from policy_atlas.runtime.step_io import StepIO
from policy_atlas.runtime.task_plan import ComponentStep, TaskPlan, compose
from tests.helpers import delete_task_data, now

FULL_COMPONENTS = ["screen_full", "characterise", "select", "extract", "group"]
IOF_PROFILE_ID, ICF_PROFILE_ID = KNOWN_PROFILE_IDS


class RecordingIO:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def check_in(self, component: str, payload: dict[str, Any]) -> None:
        self.calls.append((component, payload))


def _stat() -> dict[str, Any]:
    return {
        "effect_size": None,
        "effect_size_type": None,
        "ci_lower": None,
        "ci_upper": None,
        "standard_error": None,
        "p_value": None,
        "n": None,
        "k": None,
        "i_squared": None,
        "tau2": None,
    }


def _record(
    *,
    intervention: str,
    outcome: str,
    quote: str,
    segment_id: uuid.UUID,
) -> dict[str, Any]:
    return {
        "intervention": intervention,
        "outcome": outcome,
        "unit": "low-income households",
        "comparator": None,
        "effect_direction": "increase",
        "estimate_level": "study",
        "study_design": "systematic review",
        "stratum_qualifiers": [],
        "statistics": _stat(),
        "causality_by_design": None,
        "is_primary": True,
        "is_prevalence_only": False,
        "anchors": [{"segment_id": str(segment_id), "quote": quote}],
    }


def _base_plan(**overrides: Any) -> TaskPlan:
    payload: dict[str, Any] = {
        "title": "Housing affordability evidence",
        "question": "What policies address housing affordability?",
        "scoping_notes": ["Focus on policy-relevant evidence"],
        "screening_criteria": ["Include empirical or policy-analysis sources"],
        "backend_scope": "both",
        "scope_constraints": {},
        "search_effort": "rapid",
        # 018 regrade: select/extract/group are deep-only now, and this
        # default component set (FULL_COMPONENTS) exercises all of them, so
        # the default depth must be "deep", not "standard".
        "analysis_depth": "deep",
        "components": list(FULL_COMPONENTS),
        "component_rationale": {
            "screen_full": "Full-text confirmation is useful for this run",
            "characterise": "Maps themes and coverage before deeper work",
            "select": "Narrows the relevant corpus for extraction",
            "extract": "Captures intervention-outcome findings",
            "group": "Organises extracted findings by an approved facet",
        },
        "grouping_facets": ["outcome"],
        "steering_mode": "moderate",
        "steer_point_defaults": [
            {"steer_point": "deepening_selection", "action": "proceed_flag"}
        ],
        "assumptions": ["Publisher geography is publication geography"],
    }
    payload.update(overrides)
    return TaskPlan.model_validate(payload)


def _seed_source_with_finding(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    source_locator: str,
    title: str,
    chunks: list[str],
    abstract: str,
    theme: str,
    intervention: str,
    outcome: str,
    quote: str,
) -> None:
    snapshot_id = ingest_upload(
        conn,
        task_id=task_id,
        chunks=chunks,
        source_locator=source_locator,
        metadata={
            "synthetic": True,
            "title": title,
            "abstract": f"{abstract} [stub-theme: {theme}]",
            "_stub_systematic_review": True,
            "_stub_tags": [theme],
        },
        text_basis="full_text",
    )
    segment_id = conn.execute(
        select(chunk.c.chunk_id)
        .where(chunk.c.source_snapshot_id == snapshot_id)
        .where(chunk.c.content.contains(quote))
        .order_by(chunk.c.sequence)
        .limit(1)
    ).scalar_one()
    metadata = dict(
        conn.execute(
            select(source_snapshot.c.metadata).where(
                source_snapshot.c.source_snapshot_id == snapshot_id
            )
        ).scalar_one()
    )
    metadata["_stub_iof"] = [
        _record(
            intervention=intervention,
            outcome=outcome,
            quote=quote,
            segment_id=segment_id,
        )
    ]
    conn.execute(
        update(source_snapshot)
        .where(source_snapshot.c.source_snapshot_id == snapshot_id)
        .values(metadata=metadata)
    )


def _seed_task(
    engine: Engine,
    *,
    context: dict[str, Any] | None = None,
) -> tuple[uuid.UUID, uuid.UUID]:
    task_id = uuid.uuid4()
    scope_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            task.insert().values(
                task_id=task_id,
                created_at=now(),
                name="Test task",
                status="active",
                updated_at=now(),
            )
        )
        _seed_source_with_finding(
            conn,
            task_id=task_id,
            source_locator="syn-001",
            title="Synthetic audit-trail review",
            chunks=list(get_source("syn-001").chunks),
            abstract="A synthetic systematic review of provenance systems.",
            theme="audit trails",
            intervention="structured provenance tracking",
            outcome="audit trail quality",
            quote="structured provenance tracking improves audit trail quality",
        )
        _seed_source_with_finding(
            conn,
            task_id=task_id,
            source_locator="syn-002",
            title="Synthetic review of housing affordability policies",
            chunks=list(get_source("syn-002").chunks),
            abstract="A synthetic systematic review of housing affordability policies.",
            theme="housing affordability",
            intervention="inclusionary zoning",
            outcome="affordable housing supply",
            quote="inclusionary zoning requirements were associated with modest increases",
        )
        conn.execute(
            evidence_scope.insert().values(
                evidence_scope_id=scope_id,
                task_id=task_id,
                intent="What policies address housing affordability?",
                context=context or {"theme": "housing"},
                created_at=now(),
            )
        )
    return task_id, scope_id


def _cleanup(engine: Engine, task_id: uuid.UUID | None) -> None:
    if task_id is None:
        return
    with engine.begin() as conn:
        delete_task_data(conn, task_id)


def _runner_backends() -> RunnerBackends:
    return RunnerBackends(search_backends=[])


def _single_component_attempt(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    component: str,
) -> Any:
    # runs.capability_run_id carries a composite FK — the walk row must exist.
    plan_id = uuid.uuid4()
    capability_run_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            capability_run.insert().values(
                capability_run_id=capability_run_id,
                task_id=task_id,
                evidence_scope_id=scope_id,
                capability="evidence_search",
                plan_id=plan_id,
                plan_version=1,
                status="running",
                started_at=now(),
            )
        )
    return runner_module._run_step_attempt(
        engine,
        task_id=task_id,
        evidence_scope_id=scope_id,
        plan=_base_plan(),
        plan_id=plan_id,
        plan_version=1,
        step=ComponentStep(component=component),
        directive_delta={},
        reference_kwargs={},
        backends=_runner_backends(),
        session_id=None,
        capability_run_id=capability_run_id,
    )


def _plan_compiled_events(engine: Engine, task_id: uuid.UUID) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return [
            entry
            for entry in events.read(conn, task_id)
            if entry["event_type"] == "plan.compiled"
        ]


def _payloads_by_component(
    engine: Engine,
    task_id: uuid.UUID,
) -> dict[str, list[dict[str, Any]]]:
    payloads: dict[str, list[dict[str, Any]]] = {}
    for entry in _plan_compiled_events(engine, task_id):
        payload = entry["payload"]
        payloads.setdefault(payload["component"], []).append(payload)
    return payloads


def _component_failed_payloads(
    engine: Engine,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return [
            entry["payload"]
            for entry in events.read(conn, task_id)
            if entry["run_id"] == run_id and entry["event_type"] == "component.failed"
        ]


def _component_timing_payloads(
    engine: Engine,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return [
            entry["payload"]
            for entry in events.read(conn, task_id)
            if entry["run_id"] == run_id and entry["event_type"] == "component.timing"
        ]


def _abort_current_transaction(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
) -> None:
    violated = False
    try:
        conn.execute(
            runs.insert().values(
                run_id=run_id,
                task_id=task_id,
                status="running",
                started_at=now(),
            )
        )
    except Exception as exc:
        violated = True
        assert exc is not None
    assert violated


def _end_as_succeeded(
    io: Any, *, run_id: uuid.UUID, step_end: Any, summary: dict[str, Any]
) -> dict[str, Any]:
    """What the harness does at a step's end, for a stand-in harness: one end transaction."""
    result = {"summary": summary, "error": None, "failure": None}

    def write(conn: Connection) -> None:
        conn.execute(
            runs.update().where(runs.c.run_id == run_id).values(status="succeeded", ended_at=now())
        )
        step_end(conn, result)

    io.end(write, succeeded=True)
    return result


@pytest.mark.slow
def test_full_stub_chain_commits_each_step_and_checks_in(engine: Engine) -> None:
    """Full step-by-step chain commits one run and check-in per step."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        # deep depth: the assertions below exercise select/extract/group,
        # which are deep-only after the 018 regrade.
        plan = _base_plan(search_effort="standard", analysis_depth="deep")
        plan_id = uuid.uuid4()
        session_id = uuid.uuid4()
        io = RecordingIO()

        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=3,
            backends=_runner_backends(),
            io=io,
            session_id=session_id,
        )

        expected_steps = compose(plan).components  # one search pass (task 051)
        assert outcome.status == "succeeded"
        assert [step.component for step in outcome.steps] == expected_steps
        assert all(step.status == "succeeded" for step in outcome.steps)
        assert all(step.wall_clock_s is not None for step in outcome.steps)
        assert [component for component, _ in io.calls] == expected_steps

        with engine.connect() as conn:
            run_rows = conn.execute(
                select(runs.c.run_id, runs.c.status).where(runs.c.task_id == task_id)
            ).fetchall()
            log_entries = events.read(conn, task_id)
            extraction_rollup = conn.execute(
                select(extraction_result.c.counts, extraction_result.c.extraction_provenance)
                .where(extraction_result.c.task_id == task_id)
                .where(
                    extraction_result.c.run_id
                    == next(step.run_id for step in outcome.steps if step.component == "extract")
                )
            ).one()
        assert len(run_rows) == len(expected_steps)
        assert {row.status for row in run_rows} == {"succeeded"}
        assert set(extraction_rollup.counts["profiles"]) == {
            IOF_PROFILE_ID,
            ICF_PROFILE_ID,
        }
        assert set(extraction_rollup.extraction_provenance["profiles"]) == {
            IOF_PROFILE_ID,
            ICF_PROFILE_ID,
        }

        event_types_by_run: dict[uuid.UUID, list[str]] = {}
        for entry in log_entries:
            event_types_by_run.setdefault(entry["run_id"], []).append(entry["event_type"])
        for step in outcome.steps:
            assert step.run_id is not None
            assert "run.started" in event_types_by_run[step.run_id]
            assert "plan.compiled" in event_types_by_run[step.run_id]
            timing_payloads = _component_timing_payloads(engine, task_id, step.run_id)
            assert len(timing_payloads) == 1
            timing_payload = timing_payloads[0]
            assert timing_payload["component"] == step.component
            assert timing_payload["status"] == "succeeded"
            assert timing_payload["wall_clock_s"] >= 0
            # LLM-backed components report the stub accumulator's zero dict;
            # components whose completed payload carries no usage report None
            # (absent, not zero) — both are honest here.
            assert timing_payload["usage_totals"] in (
                None,
                {
                    "prompt": 0,
                    "completion": 0,
                    "total": 0,
                    "cached": 0,
                    "cache_write": 0,
                    "reasoning": 0,
                },
            )
            assert isinstance(timing_payload["headline_counts"], dict)

        started_payloads = [
            entry["payload"] for entry in log_entries if entry["event_type"] == "run.started"
        ]
        assert {payload["session_id"] for payload in started_payloads} == {str(session_id)}

        payloads = _payloads_by_component(engine, task_id)
        assert payloads["acquire"][0]["plan_id"] == str(plan_id)
        assert payloads["acquire"][0]["plan_version"] == 3
        assert payloads["screen_full"][0]["registry_component"] == "screen"
        assert payloads["select"][0]["characterisation_run_id"] == str(
            next(step.run_id for step in outcome.steps if step.component == "characterise")
        )
        assert payloads["extract"][0]["selection_run_id"] == str(
            next(step.run_id for step in outcome.steps if step.component == "select")
        )
        assert payloads["group"][0]["extraction_run_id"] == str(
            next(step.run_id for step in outcome.steps if step.component == "extract")
        )
    finally:
        _cleanup(engine, task_id)


def test_landscape_chain_omits_deep_components_and_synthesises_from_characterisation(
    engine: Engine,
) -> None:
    """Landscape plan omits select/extract/group and synthesises from characterise."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(
            analysis_depth="landscape",
            components=["characterise"],
            grouping_facets=None,
        )

        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )

        components = [step.component for step in outcome.steps]
        assert outcome.status == "succeeded"
        assert "characterise" in components
        assert "select" not in components
        assert "extract" not in components
        assert "group" not in components
        synth_payload = _payloads_by_component(engine, task_id)["synthesise"][0]
        char_run_id = next(
            step.run_id for step in outcome.steps if step.component == "characterise"
        )
        assert synth_payload["characterisation_run_id"] == str(char_run_id)
    finally:
        _cleanup(engine, task_id)


def test_standard_depth_composes_select_and_synthesises_referencing_it(
    engine: Engine,
) -> None:
    """019 select-at-standard regrade: standard composes select (never extract/
    group) and synthesise's deepest-successful-reference resolution (runner.py
    ``_reference_kwargs``) threads the standard-depth selection run through by
    construction — the same reference-walk code path deep already exercises,
    just with extract/group absent from ``successful_runs``.
    """
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(
            search_effort="standard",
            analysis_depth="standard",
            components=["screen_full", "characterise", "select"],
            grouping_facets=None,
        )

        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )

        components = [step.component for step in outcome.steps]
        assert outcome.status == "succeeded"
        assert components == [
            "acquire",
            "screen_abstract",
            "classify",
            "appraise",
            "ingest_full_text",
            "screen_full",
            "characterise",
            "select",
            "synthesise",
        ]
        assert "extract" not in components
        assert "group" not in components

        select_payload = _payloads_by_component(engine, task_id)["select"][0]
        assert select_payload["characterisation_run_id"] == str(
            next(step.run_id for step in outcome.steps if step.component == "characterise")
        )

        synth_payload = _payloads_by_component(engine, task_id)["synthesise"][0]
        select_run_id = next(step.run_id for step in outcome.steps if step.component == "select")
        assert synth_payload["selection_run_id"] == str(select_run_id)
        assert "extraction_run_id" not in synth_payload
        assert "grouping_run_id" not in synth_payload
    finally:
        _cleanup(engine, task_id)


@pytest.mark.slow
def test_reference_threading_uses_group_then_deepest_available_reference(
    engine: Engine,
) -> None:
    """Synthesise references group when present, else the deepest successful run."""
    full_task: uuid.UUID | None = None
    drop_task: uuid.UUID | None = None
    try:
        full_task, full_scope = _seed_task(engine)
        full_plan = _base_plan()
        full_outcome = run_plan(
            engine,
            task_id=full_task,
            evidence_scope_id=full_scope,
            plan=full_plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )

        full_synth = _payloads_by_component(engine, full_task)["synthesise"][0]
        group_run_id = next(step.run_id for step in full_outcome.steps if step.component == "group")
        assert full_synth["grouping_run_id"] == str(group_run_id)
        assert "extraction_run_id" not in full_synth

        drop_task, drop_scope = _seed_task(engine)
        drop_plan = _base_plan(
            components=["characterise", "select", "extract"],
            grouping_facets=None,
        )
        drop_outcome = run_plan(
            engine,
            task_id=drop_task,
            evidence_scope_id=drop_scope,
            plan=drop_plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )

        drop_synth = _payloads_by_component(engine, drop_task)["synthesise"][0]
        extract_run_id = next(
            step.run_id for step in drop_outcome.steps if step.component == "extract"
        )
        assert drop_synth["extraction_run_id"] == str(extract_run_id)
        assert "selection_run_id" not in drop_synth
    finally:
        _cleanup(engine, full_task)
        _cleanup(engine, drop_task)


def test_spine_component_retries_once_then_continues(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A transient screen component failure creates a fresh retry run and succeeds."""
    task_id: uuid.UUID | None = None
    calls = 0

    def scripted_screen_sources(
        io: StepIO,
        *,
        task_id: uuid.UUID,
        run_id: uuid.UUID,
        context: ScreenContext,
        screening_backend: Any = None,
    ) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("forced transient screen failure")
        return screen_sources(
            io,
            task_id=task_id,
            run_id=run_id,
            context=context,
            screening_backend=screening_backend,
        )

    monkeypatch.setattr(harness, "screen_sources", scripted_screen_sources)
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(
            analysis_depth="landscape",
            components=["characterise"],
            grouping_facets=None,
        )

        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )

        screen_outcome = next(
            step for step in outcome.steps if step.component == "screen_abstract"
        )
        assert outcome.status == "succeeded"
        assert screen_outcome.status == "succeeded"
        assert screen_outcome.retried is True
        assert len(screen_outcome.attempt_run_ids) == 2

        with engine.connect() as conn:
            statuses = conn.execute(
                select(runs.c.status)
                .where(runs.c.run_id.in_(screen_outcome.attempt_run_ids))
                .order_by(runs.c.started_at)
            ).scalars().all()
        assert statuses == ["failed", "succeeded"]
    finally:
        _cleanup(engine, task_id)


def test_spine_failure_after_retry_stops_without_downstream_runs(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A persistent spine failure fails honestly and creates no downstream runs."""
    task_id: uuid.UUID | None = None

    def failing_screen_sources(
        conn: Connection,
        *,
        task_id: uuid.UUID,
        run_id: uuid.UUID,
        context: ScreenContext,
        screening_backend: Any = None,
    ) -> dict[str, Any]:
        del conn, task_id, run_id, context, screening_backend
        raise RuntimeError("forced persistent screen failure")

    monkeypatch.setattr(harness, "screen_sources", failing_screen_sources)
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(
            analysis_depth="landscape",
            components=["characterise"],
            grouping_facets=None,
        )

        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )

        assert outcome.status == "failed"
        assert [step.component for step in outcome.steps] == ["acquire", "screen_abstract"]
        screen_outcome = outcome.steps[-1]
        assert screen_outcome.status == "failed"
        assert screen_outcome.retried is True
        assert len(screen_outcome.attempt_run_ids) == 2
        for attempt_run_id in screen_outcome.attempt_run_ids:
            timing_payloads = _component_timing_payloads(engine, task_id, attempt_run_id)
            assert len(timing_payloads) == 1
            assert timing_payloads[0]["component"] == "screen_abstract"
            assert timing_payloads[0]["registry_component"] == "screen"
            assert timing_payloads[0]["status"] == "failed"
            assert timing_payloads[0]["wall_clock_s"] >= 0
            # A failed attempt has no component.completed payload: its spend is
            # unknown, and unknown is None, never a zero that reads as "free".
            assert timing_payloads[0]["usage_totals"] is None
        compiled_components = [
            event["payload"]["component"] for event in _plan_compiled_events(engine, task_id)
        ]
        assert compiled_components == [
            "acquire",
            "screen_abstract",
            "screen_abstract",
        ]
    finally:
        _cleanup(engine, task_id)


def test_db_abort_backstop_records_failure_event_and_fails_spine_plan(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An escaped DB-abort screen failure is repaired in a fresh transaction."""
    task_id: uuid.UUID | None = None
    original_run_harness = harness.run_harness
    escaped_message = f"forced db abort {'x' * 250} tail-marker"

    def aborting_screen_harness(
        conn: Connection,
        *,
        config: Any,
        task_id: uuid.UUID,
        run_id: uuid.UUID,
        **kwargs: Any,
    ) -> Any:
        if config.component == "screen":
            # A transaction of the step's own, aborted by the database, then the raise.
            with cast(Any, conn).read() as aborted:
                _abort_current_transaction(aborted, task_id=task_id, run_id=run_id)
                raise RuntimeError(escaped_message)
        return original_run_harness(
            conn,
            config=config,
            task_id=task_id,
            run_id=run_id,
            **kwargs,
        )

    monkeypatch.setattr(runner_module, "run_harness", aborting_screen_harness)
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(
            analysis_depth="landscape",
            components=["characterise"],
            grouping_facets=None,
        )

        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )

        assert outcome.status == "failed"
        assert [step.component for step in outcome.steps] == ["acquire", "screen_abstract"]
        screen_outcome = outcome.steps[-1]
        assert screen_outcome.status == "failed"
        assert screen_outcome.retried is True
        # Task 064a Q3: a library exception persists only its class name now,
        # so the message (and its tail) never reaches the reason or the payload.
        assert screen_outcome.reason == "RuntimeError"

        assert screen_outcome.run_id is not None
        with engine.connect() as conn:
            run_row = conn.execute(
                select(runs.c.status, runs.c.ended_at).where(
                    runs.c.run_id == screen_outcome.run_id
                )
            ).one()
        assert run_row.status == "failed"
        assert run_row.ended_at is not None

        failed_payloads = _component_failed_payloads(
            engine, task_id, screen_outcome.run_id
        )
        assert len(failed_payloads) == 1
        assert failed_payloads[0]["component"] == "screen"
        assert failed_payloads[0]["error"] == "RuntimeError"
    finally:
        _cleanup(engine, task_id)


def test_backstop_idempotent_after_harness_component_failed_then_crash(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A later crash does not duplicate an already-present component.failed event."""
    task_id: uuid.UUID | None = None
    original_run_harness = harness.run_harness
    committed_failures = 0

    def failing_characterise_scope(*args: Any, **kwargs: Any) -> dict[str, Any]:
        del args, kwargs
        raise CharacteriseFailure(coverage={"base_counts": {}}, error="forced characterise failure")

    def crash_after_failed_harness(
        conn: Connection,
        *,
        config: Any,
        task_id: uuid.UUID,
        run_id: uuid.UUID,
        **kwargs: Any,
    ) -> Any:
        nonlocal committed_failures
        result = original_run_harness(
            conn,
            config=config,
            task_id=task_id,
            run_id=run_id,
            **kwargs,
        )
        if config.component == "characterise":
            # The harness has committed the step's end, its component.failed
            # included; the crash comes after it.
            committed_failures += 1
            raise RuntimeError("post-harness crash after component.failed")
        return result

    monkeypatch.setattr(harness, "characterise_scope", failing_characterise_scope)
    monkeypatch.setattr(runner_module, "run_harness", crash_after_failed_harness)
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(components=["characterise", "select", "extract", "group"])

        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )

        characterise_outcome = next(
            step for step in outcome.steps if step.component == "characterise"
        )
        assert outcome.status == "degraded"
        assert characterise_outcome.status == "failed"
        assert characterise_outcome.run_id is not None
        failed_payloads = _component_failed_payloads(
            engine, task_id, characterise_outcome.run_id
        )
        assert len(failed_payloads) == 1
        assert failed_payloads[0]["component"] == "characterise"

        with engine.connect() as conn:
            run_row = conn.execute(
                select(runs.c.status).where(runs.c.run_id == characterise_outcome.run_id)
            ).one()
        assert run_row.status == "failed"
    finally:
        _cleanup(engine, task_id)


def test_backstop_failure_attempt_retries_and_succeeds(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A transient DB-abort failure consumes one retry, then the next screen run succeeds."""
    task_id: uuid.UUID | None = None
    original_run_harness = harness.run_harness
    screen_calls = 0

    def abort_first_screen_harness(
        conn: Connection,
        *,
        config: Any,
        task_id: uuid.UUID,
        run_id: uuid.UUID,
        **kwargs: Any,
    ) -> Any:
        nonlocal screen_calls
        if config.component == "screen":
            screen_calls += 1
            if screen_calls == 1:
                _abort_current_transaction(
                    cast(Any, conn).connection, task_id=task_id, run_id=run_id
                )
                raise RuntimeError("transient db abort on screen")
        return original_run_harness(
            conn,
            config=config,
            task_id=task_id,
            run_id=run_id,
            **kwargs,
        )

    monkeypatch.setattr(runner_module, "run_harness", abort_first_screen_harness)
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(
            analysis_depth="landscape",
            components=["characterise"],
            grouping_facets=None,
        )

        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )

        screen_outcome = next(
            step for step in outcome.steps if step.component == "screen_abstract"
        )
        assert outcome.status == "succeeded"
        assert screen_outcome.status == "succeeded"
        assert screen_outcome.retried is True
        assert len(screen_outcome.attempt_run_ids) == 2
        assert screen_calls == 2

        with engine.connect() as conn:
            statuses = conn.execute(
                select(runs.c.status)
                .where(runs.c.run_id.in_(screen_outcome.attempt_run_ids))
                .order_by(runs.c.started_at)
            ).scalars().all()
        assert statuses == ["failed", "succeeded"]
    finally:
        _cleanup(engine, task_id)


def test_component_started_commits_before_the_component_transaction(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id: uuid.UUID | None = None
    entered = threading.Event()
    release = threading.Event()
    outcomes: list[Any] = []
    failures: list[BaseException] = []
    worker: threading.Thread | None = None

    def blocking_harness(
        conn: Connection,
        *,
        run_id: uuid.UUID,
        **kwargs: Any,
    ) -> dict[str, Any]:
        entered.set()
        assert release.wait(timeout=2)
        return _end_as_succeeded(
            conn, run_id=run_id, step_end=kwargs["step_end"], summary={"sources_added": 1}
        )

    monkeypatch.setattr(runner_module, "run_harness", blocking_harness)
    try:
        task_id, scope_id = _seed_task(engine)

        def run_attempt() -> None:
            try:
                outcomes.append(
                    _single_component_attempt(
                        engine,
                        task_id=task_id,
                        scope_id=scope_id,
                        component="acquire",
                    )
                )
            except BaseException as exc:  # pragma: no cover - asserted below
                failures.append(exc)

        worker = threading.Thread(target=run_attempt)
        worker.start()
        assert entered.wait(timeout=2)
        with engine.connect() as conn:
            in_flight = events.read(conn, task_id)
        assert [entry["event_type"] for entry in in_flight] == [
            "run.started",
            "plan.compiled",
            "component.started",
        ]
        release.set()
        worker.join(timeout=2)
        alive = worker.is_alive()
        # Never clean up under a live walk: wait for it to end first.
        worker.join()
        assert not alive
        assert failures == []
        assert outcomes[0].status == "succeeded"
        with engine.connect() as conn:
            terminal = events.read(conn, task_id)
        completed = next(
            entry for entry in terminal if entry["event_type"] == "component.completed"
        )
        payload = dict(completed["payload"])
        # The runner's own wall time rides the terminal event (task 058, N5).
        wall_clock_s = payload.pop("wall_clock_s")
        assert isinstance(wall_clock_s, float) and wall_clock_s >= 0.0
        assert payload == {"component": "acquire", "sources_added": 1}
    finally:
        release.set()
        if worker is not None:
            worker.join()  # never clean up under a live walk
        _cleanup(engine, task_id)


def test_a_component_reported_wall_clock_keeps_its_value_on_the_completed_event(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id: uuid.UUID | None = None

    def reporting_harness(
        conn: Connection,
        *,
        run_id: uuid.UUID,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return _end_as_succeeded(
            conn,
            run_id=run_id,
            step_end=kwargs["step_end"],
            summary={"sources_added": 1, "wall_clock_s": 99.5},
        )

    monkeypatch.setattr(runner_module, "run_harness", reporting_harness)
    try:
        task_id, scope_id = _seed_task(engine)
        outcome = _single_component_attempt(
            engine, task_id=task_id, scope_id=scope_id, component="acquire"
        )
        assert outcome.status == "succeeded"
        with engine.connect() as conn:
            completed = next(
                entry
                for entry in events.read(conn, task_id)
                if entry["event_type"] == "component.completed"
            )
        assert completed["payload"]["wall_clock_s"] == 99.5
    finally:
        _cleanup(engine, task_id)


def test_a_step_opening_that_loses_a_deadlock_is_tried_again_and_the_walk_succeeds(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each of a step's two opening transactions loses one deadlock; the step still runs once."""
    task_id: uuid.UUID | None = None
    real_append = events.append
    lost: list[str] = []

    def append_losing_a_deadlock_once(conn: Connection, **kwargs: Any) -> uuid.UUID:
        event_type = kwargs["event_type"]
        if event_type in ("run.started", "component.started") and event_type not in lost:
            lost.append(event_type)
            # The database ends the transaction as it ends a deadlock's victim.
            conn.exec_driver_sql(
                "DO $$ BEGIN RAISE EXCEPTION 'deadlock detected' USING ERRCODE = '40P01'; END $$"
            )
        return real_append(conn, **kwargs)

    monkeypatch.setattr(events, "append", append_losing_a_deadlock_once)
    monkeypatch.setattr(fencing, "_sleep", lambda _seconds: None)
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(
            analysis_depth="landscape", components=["characterise"], grouping_facets=None
        )
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )
        assert lost == ["run.started", "component.started"]
        assert outcome.status == "succeeded"
        assert all(step.status == "succeeded" and not step.retried for step in outcome.steps)
        with engine.connect() as conn:
            attempts = conn.execute(
                select(runs.c.run_id).where(runs.c.task_id == task_id)
            ).scalars().all()
            opened = [
                (row["run_id"], row["event_type"])
                for row in events.read(conn, task_id)
                if row["event_type"] in ("run.started", "component.started")
            ]
        assert sorted(attempts) == sorted(
            run_id for step in outcome.steps for run_id in step.attempt_run_ids
        )
        assert sorted(opened) == sorted(
            (run_id, event_type)
            for run_id in attempts
            for event_type in ("run.started", "component.started")
        )
    finally:
        _cleanup(engine, task_id)


def test_component_rollback_retains_started_then_backstop_failed_pair(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id: uuid.UUID | None = None

    def rollback_harness(conn: Connection, **kwargs: Any) -> dict[str, Any]:
        del conn, kwargs
        raise RuntimeError("forced unhandled component rollback")

    monkeypatch.setattr(runner_module, "run_harness", rollback_harness)
    try:
        task_id, scope_id = _seed_task(engine)
        outcome = _single_component_attempt(
            engine, task_id=task_id, scope_id=scope_id, component="acquire"
        )
        assert outcome.status == "failed"
        with engine.connect() as conn:
            rows = events.read(conn, task_id)
        component_events = [
            row
            for row in rows
            if row["event_type"].startswith("component.")
            and row["event_type"] != "component.timing"
        ]
        assert [row["event_type"] for row in component_events] == [
            "component.started",
            "component.failed",
        ]
        # Task 064a Q3: a library exception persists only its class name.
        assert component_events[1]["payload"] == {
            "component": "acquire",
            "error": "RuntimeError",
        }
    finally:
        _cleanup(engine, task_id)


def test_backstop_persists_class_name_only_for_library_exceptions(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Task 064a Q3: the runner backstop never writes a library message to the log."""
    task_id: uuid.UUID | None = None

    def leaking_harness(conn: Connection, **kwargs: Any) -> dict[str, Any]:
        del conn, kwargs
        raise RuntimeError("SELECT 1 FROM x WHERE host=db.internal")

    monkeypatch.setattr(runner_module, "run_harness", leaking_harness)
    try:
        task_id, scope_id = _seed_task(engine)
        outcome = _single_component_attempt(
            engine, task_id=task_id, scope_id=scope_id, component="acquire"
        )
        assert outcome.status == "failed"
        with engine.connect() as conn:
            payloads = [
                row["payload"]
                for row in events.read(conn, task_id)
                if row["event_type"] == "component.failed"
            ]
        assert [p["error"] for p in payloads] == ["RuntimeError"]
        assert "db.internal" not in str(payloads)
    finally:
        _cleanup(engine, task_id)

    # A product-shaped message keeps its text, still capped at 200 characters.
    product_error = type("ProductError", (RuntimeError,), {"__module__": "policy_atlas.x"})
    assert runner_module._bounded_error(product_error("y" * 300)) == "y" * 200


def test_synthesis_progress_survives_rolled_back_component_before_terminal_events(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id: uuid.UUID | None = None

    def fail_after_one_streamed_section(
        conn: Connection,
        *,
        progress_emitter: Any,
        **kwargs: Any,
    ) -> dict[str, Any]:
        del conn, kwargs
        assert progress_emitter is not None
        progress_emitter.emit_skeleton([{"title": "Evidence", "focus": "What changed"}])
        progress_emitter.section_started(0)
        progress_emitter.section_completed(0, prose="Completed before failure.")
        raise RuntimeError("synthesis backend failed after one section")

    monkeypatch.setattr(runner_module, "run_harness", fail_after_one_streamed_section)
    try:
        task_id, scope_id = _seed_task(engine)
        outcome = _single_component_attempt(
            engine, task_id=task_id, scope_id=scope_id, component="synthesise"
        )
        assert outcome.status == "failed"
        with engine.connect() as conn:
            rows = events.read(conn, task_id)
        event_types = [row["event_type"] for row in rows]
        assert event_types[:7] == [
            "run.started",
            "plan.compiled",
            "component.started",
            "artefact.skeleton",
            "artefact.section_started",
            "artefact.section_completed",
            "component.failed",
        ]
        assert event_types[7] == "run.failed"
        completed = rows[5]
        assert completed["payload"] == {
            "index": 1,
            "title": "Evidence",
            "prose": "Completed before failure.",
            "citations": [],
            "claims": [],
        }
    finally:
        _cleanup(engine, task_id)


def test_discretionary_failure_degrades_and_synthesises_without_reference(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A characterise failure skips dependent discretionary steps but still synthesises."""
    task_id: uuid.UUID | None = None

    def failing_characterise_scope(*args: Any, **kwargs: Any) -> dict[str, Any]:
        del args, kwargs
        raise CharacteriseFailure(coverage={"base_counts": {}}, error="forced characterise failure")

    monkeypatch.setattr(harness, "characterise_scope", failing_characterise_scope)
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(components=["characterise", "select", "extract", "group"])

        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )

        by_component = {step.component: step for step in outcome.steps}
        assert outcome.status == "degraded"
        assert by_component["characterise"].status == "failed"
        assert by_component["characterise"].retried is True
        assert by_component["select"].skipped is True
        assert by_component["extract"].skipped is True
        assert by_component["group"].skipped is True
        assert by_component["synthesise"].status == "succeeded"
        assert any(flag["status"] == "failed" for flag in outcome.flagged_events)
        assert sum(1 for flag in outcome.flagged_events if flag["status"] == "skipped") == 3

        synth_payload = _payloads_by_component(engine, task_id)["synthesise"][0]
        for key in (
            "characterisation_run_id",
            "selection_run_id",
            "extraction_run_id",
            "grouping_run_id",
        ):
            assert key not in synth_payload
    finally:
        _cleanup(engine, task_id)


def test_failed_discretionary_run_id_never_feeds_downstream(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failed characterise attempts are not threaded into downstream reference payloads."""
    task_id: uuid.UUID | None = None

    def failing_characterise_scope(*args: Any, **kwargs: Any) -> dict[str, Any]:
        del args, kwargs
        raise CharacteriseFailure(coverage={"base_counts": {}}, error="forced characterise failure")

    monkeypatch.setattr(harness, "characterise_scope", failing_characterise_scope)
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(components=["characterise", "select", "extract", "group"])

        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )

        by_component = {step.component: step for step in outcome.steps}
        failed_run_ids = {
            str(run_id) for run_id in by_component["characterise"].attempt_run_ids
        }
        assert outcome.status == "degraded"
        assert by_component["characterise"].status == "failed"
        assert by_component["select"].skipped is True
        assert by_component["extract"].skipped is True
        assert by_component["group"].skipped is True

        synth_payload = _payloads_by_component(engine, task_id)["synthesise"][0]
        reference_keys = (
            "characterisation_run_id",
            "selection_run_id",
            "extraction_run_id",
            "grouping_run_id",
        )
        for key in reference_keys:
            assert key not in synth_payload

        with engine.connect() as conn:
            payloads = [entry["payload"] for entry in events.read(conn, task_id)]
        for payload in payloads:
            for key in reference_keys:
                assert payload.get(key) not in failed_run_ids
    finally:
        _cleanup(engine, task_id)


@pytest.mark.slow
def test_directive_application_replaces_only_top_level_delta_keys(
    engine: Engine,
) -> None:
    """Applied directives survive in scope context while unrelated keys remain."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(
            engine,
            context={
                "preexisting": {"survives": True},
                "selection": {"old": "removed by top-level replacement"},
            },
        )
        plan = _base_plan(grouping_facets=["unit"])

        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )

        assert outcome.status == "succeeded"
        with engine.connect() as conn:
            context = conn.execute(
                select(evidence_scope.c.context).where(
                    evidence_scope.c.evidence_scope_id == scope_id
                )
            ).scalar_one()

        assert context["preexisting"] == {"survives": True}
        assert context["search"] == {"depth": "rapid"}
        assert context["screening"] == {
            "stage": 2,
            "criteria": ["Include empirical or policy-analysis sources"],
        }
        assert context["selection"] == {"budget": 25}
        assert context["extraction"] == {"profiles": list(KNOWN_PROFILE_IDS)}
        assert context["grouping"] == {"facets": ["unit"]}
    finally:
        _cleanup(engine, task_id)


def test_walk_lifecycle_registers_top_level_and_child_runs_with_the_tick_hub(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id: uuid.UUID | None = None
    begun: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID | None]] = []
    ended: list[tuple[uuid.UUID, uuid.UUID]] = []

    class FakeHub:
        def begin_run(
            self,
            task_id: uuid.UUID,
            run_id: uuid.UUID,
            *,
            parent_run_id: uuid.UUID | None = None,
        ) -> None:
            begun.append((task_id, run_id, parent_run_id))

        def end_run(self, task_id: uuid.UUID, run_id: uuid.UUID) -> None:
            ended.append((task_id, run_id))

    hub = FakeHub()
    monkeypatch.setattr(runner_module, "tick_hub", hub)
    # A walk's end forgets its live progress in ``end_run``, once the end commits.
    monkeypatch.setattr(run_end, "tick_hub", hub)
    try:
        task_id, scope_id = _seed_task(engine)
        plan_id = uuid.uuid4()
        parent_id = uuid.uuid4()
        child_id = uuid.uuid4()
        runner_module._open_capability_run(
            engine,
            capability_run_id=parent_id,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan_id=plan_id,
            plan_version=1,
            session_id=None,
        )
        runner_module._open_capability_run(
            engine,
            capability_run_id=child_id,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan_id=plan_id,
            plan_version=1,
            session_id=None,
            parent_capability_run_id=parent_id,
        )
        runner_module._finish_run(
            engine,
            [],
            [],
            status="succeeded",
            capability_run_id=child_id,
            task_id=task_id,
        )
        runner_module._finish_run(
            engine,
            [],
            [],
            status="succeeded",
            capability_run_id=parent_id,
            task_id=task_id,
        )

        assert begun == [
            (task_id, parent_id, None),
            (task_id, child_id, parent_id),
        ]
        assert ended == [(task_id, child_id), (task_id, parent_id)]
    finally:
        _cleanup(engine, task_id)


def test_the_summaries_pass_runs_bound_to_the_task_and_the_walk(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The summaries pass runs inside synthesise, bound to the task, the
    synthesise stage and the walk, so its lines reach the hub."""
    from policy_atlas.core import liveness
    from policy_atlas.evidence_search.synthesis import synthesise as synthesise_module

    seen: list[tuple[Any, Any, Any]] = []
    original = synthesise_module.summarise_report

    def recording(read: Any, **kwargs: Any) -> Any:
        seen.append((liveness._task_id.get(), liveness._stage.get(), liveness._run_id.get()))
        return original(read, **kwargs)

    monkeypatch.setattr(synthesise_module, "summarise_report", recording)
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(
            search_effort="standard",
            analysis_depth="standard",
            components=["screen_full", "characterise", "select"],
            grouping_facets=None,
        )
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=_runner_backends(),
            io=RecordingIO(),
        )
        assert outcome.status == "succeeded"
        assert len(seen) == 1
        bound_task, bound_stage, bound_walk = seen[0]
        assert (bound_task, bound_stage) == (task_id, "synthesise")
        assert bound_walk is not None
    finally:
        _cleanup(engine, task_id)
