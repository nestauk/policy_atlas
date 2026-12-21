"""Trigger-floor reader tests (task 024, contract decision 8).

Every reader is a pure SELECT over persisted state: seeded rows only, no
runner walk. Each class gets a fired case and a not-fired case seeded exactly
at/over and under its threshold. The last tests walk an Options scoping baseline,
where a fired trigger is flagged and does not pause the walk.
"""

from __future__ import annotations

import inspect
import uuid
from collections.abc import Sequence
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core import events
from policy_atlas.core.schema import (
    event_log,
    extraction_result,
    grouping_result,
    search_coverage_record,
    selection_result,
    source_appraisal_result,
    source_classification_result,
)
from policy_atlas.runtime import runner as runner_module
from policy_atlas.runtime import steering_events
from policy_atlas.runtime import steering_triggers as st
from policy_atlas.runtime.agent_backend import StubAgentBackend
from policy_atlas.runtime.runner import RunPlanOutcome, run_plan
from policy_atlas.runtime.scoping_plan import BASELINE_CONFIRM
from tests.helpers import (
    now,
    seed_run,
    seed_scope,
    seed_screening_result,
    seed_source,
    seed_task_and_run,
)
from tests.runtime.test_baseline_gate import (
    insert_scoping_plan_row,
    scoping_plan,
    seed_scoping_task,
)
from tests.runtime.test_runner import _cleanup, _runner_backends
from tests.runtime.test_steering import ScriptedIO

_seed_task_run = seed_task_and_run

# --- Local seed helpers (no existing tests/helpers seeder for these tables) --


def _seed_coverage_record(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    run_id: uuid.UUID,
    adequacy_verdict: str = "adequate",
    stop_condition: str = "completed",
) -> None:
    conn.execute(
        search_coverage_record.insert().values(
            search_coverage_record_id=uuid.uuid4(),
            evidence_scope_id=scope_id,
            task_id=task_id,
            acquired_by_run_id=run_id,
            backends=[{"backend": "openalex", "trust_class": "curated", "mode": "fixture"}],
            scope_filters={},
            stop_condition=stop_condition,
            adequacy_verdict=adequacy_verdict,
            verdict_origin="model",
            created_at=now(),
        )
    )


def _seed_classification_rows(
    conn: Connection, *, task_id: uuid.UUID, scope_id: uuid.UUID, types: list[str]
) -> uuid.UUID:
    run_id = seed_run(conn, task_id)
    for evidence_type in types:
        _, tss_id = seed_source(conn, task_id)
        conn.execute(
            source_classification_result.insert().values(
                source_classification_result_id=uuid.uuid4(),
                evidence_scope_id=scope_id,
                task_source_snapshot_id=tss_id,
                task_id=task_id,
                classified_by_run_id=run_id,
                primary_evidence_type=evidence_type,
                classified_at=now(),
            )
        )
    return run_id


def _seed_appraisal_rows(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    scores: Sequence[int | None],
) -> uuid.UUID:
    """Seed one appraisal row per score; ``None`` seeds an Unrated row (task 056)."""
    run_id = seed_run(conn, task_id)
    for score in scores:
        _, tss_id = seed_source(conn, task_id)
        conn.execute(
            source_appraisal_result.insert().values(
                source_appraisal_result_id=uuid.uuid4(),
                evidence_scope_id=scope_id,
                task_source_snapshot_id=tss_id,
                task_id=task_id,
                appraised_by_run_id=run_id,
                quality_score=score,
                unrated=score is None,
                rubric_version="v1",
                appraised_at=now(),
            )
        )
    return run_id


def _seed_selection_result(
    conn: Connection, *, task_id: uuid.UUID, scope_id: uuid.UUID
) -> uuid.UUID:
    run_id = seed_run(conn, task_id)
    conn.execute(
        selection_result.insert().values(
            selection_result_id=uuid.uuid4(),
            task_id=task_id,
            evidence_scope_id=scope_id,
            run_id=run_id,
            strategy="coverage_stratified_v1",
            budget=1,
            selection_provenance={},
            selected=[],
            excluded={},
            flags={},
            created_at=now(),
        )
    )
    return run_id


def _seed_extraction_result(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    counts: dict[str, Any],
) -> uuid.UUID:
    selection_run_id = _seed_selection_result(conn, task_id=task_id, scope_id=scope_id)
    run_id = seed_run(conn, task_id)
    conn.execute(
        extraction_result.insert().values(
            extraction_result_id=uuid.uuid4(),
            task_id=task_id,
            evidence_scope_id=scope_id,
            run_id=run_id,
            selection_run_id=selection_run_id,
            extraction_provenance={},
            docs=[],
            counts=counts,
            flags=[],
            created_at=now(),
        )
    )
    return run_id


def _seed_grouping_result(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    flags: dict[str, Any],
) -> uuid.UUID:
    extraction_run_id = _seed_extraction_result(
        conn, task_id=task_id, scope_id=scope_id, counts={"selected": 0, "profiles": {}}
    )
    run_id = seed_run(conn, task_id)
    conn.execute(
        grouping_result.insert().values(
            grouping_result_id=uuid.uuid4(),
            task_id=task_id,
            evidence_scope_id=scope_id,
            run_id=run_id,
            extraction_run_id=extraction_run_id,
            grouping_provenance={},
            groups={},
            counts={},
            flags=flags,
            created_at=now(),
        )
    )
    return run_id


def _table_counts(conn: Connection, task_id: uuid.UUID) -> dict[str, int]:
    tables = [
        search_coverage_record,
        source_classification_result,
        source_appraisal_result,
        extraction_result,
        grouping_result,
        event_log,
    ]
    return {
        table.name: conn.execute(
            select(func.count()).select_from(table).where(table.c.task_id == task_id)
        ).scalar_one()
        for table in tables
    }


# --- Class 2: P1 coverage triggers -----------------------------------------


def test_p1_coverage_fires_on_inadequate_and_stop_condition(conn: Connection) -> None:
    task_id, run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    _seed_coverage_record(
        conn,
        task_id=task_id,
        scope_id=scope_id,
        run_id=run_id,
        adequacy_verdict="inadequate",
        stop_condition="error",
    )
    triggers = st.p1_coverage_triggers(conn, task_id=task_id, acquire_run_id=run_id)
    names = {t["trigger"] for t in triggers}
    assert names == {"coverage_inadequate", "coverage_stop_condition"}
    detail = next(t for t in triggers if t["trigger"] == "coverage_stop_condition")["detail"]
    assert detail == {"stop_condition": "error"}


def test_p1_coverage_not_fired_on_adequate_completed(conn: Connection) -> None:
    task_id, run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    _seed_coverage_record(
        conn,
        task_id=task_id,
        scope_id=scope_id,
        run_id=run_id,
        adequacy_verdict="adequate",
        stop_condition="completed",
    )
    assert st.p1_coverage_triggers(conn, task_id=task_id, acquire_run_id=run_id) == []


def test_p1_coverage_missing_record_returns_empty(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    assert (
        st.p1_coverage_triggers(conn, task_id=task_id, acquire_run_id=uuid.uuid4()) == []
    )


# --- Class 3 (own reader): screened-relevant floor -------------------------


def test_screened_relevant_floor_fires_under_floor(conn: Connection) -> None:
    task_id, run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    for _ in range(st.P2_MIN_RELEVANT - 1):
        _, tss_id = seed_source(conn, task_id)
        seed_screening_result(conn, task_id, run_id, scope_id, tss_id, status="relevant")
    triggers = st.screened_relevant_floor_trigger(
        conn, task_id=task_id, evidence_scope_id=scope_id
    )
    assert triggers == [
        {
            "trigger": "screened_relevant_below_floor",
            "detail": {"relevant_count": st.P2_MIN_RELEVANT - 1, "floor": st.P2_MIN_RELEVANT},
        }
    ]


def test_screened_relevant_floor_not_fired_at_floor(conn: Connection) -> None:
    task_id, run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    for _ in range(st.P2_MIN_RELEVANT):
        _, tss_id = seed_source(conn, task_id)
        seed_screening_result(conn, task_id, run_id, scope_id, tss_id, status="relevant")
    assert (
        st.screened_relevant_floor_trigger(conn, task_id=task_id, evidence_scope_id=scope_id)
        == []
    )


# --- Classes 3/6: classification collapse ----------------------------------


def test_classification_collapse_fires_on_dominant_type(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    types = ["Observational Research Studies"] * 9 + ["Modelling & Simulation"] * 1
    _seed_classification_rows(conn, task_id=task_id, scope_id=scope_id, types=types)
    triggers = st.classification_collapse_trigger(
        conn, task_id=task_id, evidence_scope_id=scope_id
    )
    assert triggers == [
        {
            "trigger": "classification_type_mix_collapse",
            "detail": {
                "primary_evidence_type": "Observational Research Studies",
                "count": 9,
                "total": 10,
                "share": 0.9,
            },
        }
    ]


def test_classification_collapse_not_fired_at_dominant_boundary(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    types = ["Observational Research Studies"] * 4 + ["Modelling & Simulation"] * 1
    _seed_classification_rows(conn, task_id=task_id, scope_id=scope_id, types=types)
    assert (
        st.classification_collapse_trigger(conn, task_id=task_id, evidence_scope_id=scope_id)
        == []
    )


def test_classification_collapse_fires_on_unknown_share(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    types = (
        ["Unknown / Insufficient information"] * 4
        + ["Observational Research Studies"] * 3
        + ["Modelling & Simulation"] * 3
    )
    _seed_classification_rows(conn, task_id=task_id, scope_id=scope_id, types=types)
    triggers = st.classification_collapse_trigger(
        conn, task_id=task_id, evidence_scope_id=scope_id
    )
    assert triggers == [
        {
            "trigger": "classification_unknown_share",
            "detail": {"unknown_count": 4, "total": 10, "share": 0.4},
        }
    ]


def test_classification_collapse_not_fired_at_unknown_boundary(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    types = ["Unknown / Insufficient information"] * 3 + ["Observational Research Studies"] * 7
    _seed_classification_rows(conn, task_id=task_id, scope_id=scope_id, types=types)
    assert (
        st.classification_collapse_trigger(conn, task_id=task_id, evidence_scope_id=scope_id)
        == []
    )


def test_classification_collapse_no_rows_returns_empty(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    assert (
        st.classification_collapse_trigger(conn, task_id=task_id, evidence_scope_id=scope_id)
        == []
    )


# --- Classes 3/7: appraisal collapse ----------------------------------------


def test_appraisal_collapse_fires_over_threshold(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    scores = [1] * 8 + [5] * 2
    _seed_appraisal_rows(conn, task_id=task_id, scope_id=scope_id, scores=scores)
    triggers = st.appraisal_collapse_trigger(
        conn, task_id=task_id, evidence_scope_id=scope_id
    )
    assert triggers == [
        {
            "trigger": "appraisal_quality_collapse",
            "detail": {"weak_count": 8, "total": 10, "share": 0.8, "score_max": 2},
        }
    ]


@pytest.mark.parametrize(
    "scores",
    [[1] * 8 + [5] * 2, [1] * 7 + [5] * 3],
    ids=["fires", "boundary"],
)
def test_appraisal_collapse_unchanged_by_unrated_rows(
    conn: Connection, scores: list[int | None]
) -> None:
    """Task 056, D7: Unrated rows (no score) neither crash nor shift the trigger."""
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    _seed_appraisal_rows(conn, task_id=task_id, scope_id=scope_id, scores=scores)
    before = st.appraisal_collapse_trigger(conn, task_id=task_id, evidence_scope_id=scope_id)
    _seed_appraisal_rows(conn, task_id=task_id, scope_id=scope_id, scores=[None] * 5)
    after = st.appraisal_collapse_trigger(conn, task_id=task_id, evidence_scope_id=scope_id)
    assert after == before


def test_appraisal_collapse_not_fired_at_boundary(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    scores = [1] * 7 + [5] * 3
    _seed_appraisal_rows(conn, task_id=task_id, scope_id=scope_id, scores=scores)
    assert (
        st.appraisal_collapse_trigger(conn, task_id=task_id, evidence_scope_id=scope_id)
        == []
    )


# --- Class 4: grouping flags -------------------------------------------------


def test_grouping_flag_fires_on_flagged_facet(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    flags: dict[str, dict[str, Any]] = {
        "intervention": {
            "status": "failed",
            "failure_class": "timeout",
            "groups_rejected": False,
            "value_cap_exceeded": False,
        },
        "outcome": {
            "status": "succeeded",
            "failure_class": None,
            "groups_rejected": False,
            "value_cap_exceeded": False,
        },
    }
    group_run_id = _seed_grouping_result(
        conn, task_id=task_id, scope_id=scope_id, flags=flags
    )
    triggers = st.grouping_flag_triggers(conn, task_id=task_id, group_run_id=group_run_id)
    assert triggers == [
        {
            "trigger": "grouping_facet_flagged",
            "detail": {"facet": "intervention", **flags["intervention"]},
        }
    ]


def test_grouping_flag_not_fired_when_all_succeeded(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    flags = {
        "outcome": {
            "status": "succeeded",
            "failure_class": None,
            "groups_rejected": False,
            "value_cap_exceeded": False,
        },
    }
    group_run_id = _seed_grouping_result(
        conn, task_id=task_id, scope_id=scope_id, flags=flags
    )
    assert st.grouping_flag_triggers(conn, task_id=task_id, group_run_id=group_run_id) == []


def _stored_event(conn: Connection, **event: Any) -> None:
    """An event a step stored earlier: appended and written, as the readers find it in a walk."""
    events.append(conn, **event)
    events.flush(conn)


# --- Class 5: screen quality-collapse ---------------------------------------


def _seed_component_completed(
    conn: Connection, *, task_id: uuid.UUID, run_id: uuid.UUID, counts: dict[str, Any]
) -> None:
    _stored_event(
        conn,
        task_id=task_id,
        run_id=run_id,
        event_type="component.completed",
        payload={"component": "screen", **counts},
    )


def test_screen_quality_collapse_fires_on_stage1_quorum_failure(conn: Connection) -> None:
    task_id, run_id = _seed_task_run(conn)
    _seed_component_completed(
        conn, task_id=task_id, run_id=run_id, counts={"screened": 10, "failed": 3}
    )
    triggers = st.screen_quality_collapse_trigger(conn, task_id=task_id, run_id=run_id)
    assert triggers == [
        {
            "trigger": "screen_quorum_failure_spike",
            "detail": {"failed": 3, "screened": 10, "share": 0.3},
        }
    ]


def test_screen_quality_collapse_not_fired_at_stage1_boundary(conn: Connection) -> None:
    task_id, run_id = _seed_task_run(conn)
    _seed_component_completed(
        conn, task_id=task_id, run_id=run_id, counts={"screened": 10, "failed": 2}
    )
    assert st.screen_quality_collapse_trigger(conn, task_id=task_id, run_id=run_id) == []


def test_screen_quality_collapse_fires_on_stage2_demote_spike(conn: Connection) -> None:
    task_id, run_id = _seed_task_run(conn)
    _seed_component_completed(
        conn,
        task_id=task_id,
        run_id=run_id,
        counts={"stage2_screened": 10, "failed": 0, "demoted": 6},
    )
    triggers = st.screen_quality_collapse_trigger(conn, task_id=task_id, run_id=run_id)
    assert triggers == [
        {
            "trigger": "screen_stage2_demote_spike",
            "detail": {"demoted": 6, "stage2_screened": 10, "share": 0.6},
        }
    ]


def test_screen_quality_collapse_not_fired_at_stage2_boundary(conn: Connection) -> None:
    task_id, run_id = _seed_task_run(conn)
    _seed_component_completed(
        conn,
        task_id=task_id,
        run_id=run_id,
        counts={"stage2_screened": 10, "failed": 2, "demoted": 5},
    )
    assert st.screen_quality_collapse_trigger(conn, task_id=task_id, run_id=run_id) == []


def test_screen_quality_collapse_no_event_returns_empty(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    assert (
        st.screen_quality_collapse_trigger(conn, task_id=task_id, run_id=uuid.uuid4()) == []
    )


# --- Class 8: extraction failure / vetting_failed spikes -------------------


def test_extraction_spike_fires_on_failure_and_vetting(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    counts = {
        "selected": 10,
        "profiles": {"iof_v1": {"failed": 3, "vetting_failed": 3}},
    }
    extract_run_id = _seed_extraction_result(
        conn, task_id=task_id, scope_id=scope_id, counts=counts
    )
    triggers = st.extraction_spike_triggers(
        conn, task_id=task_id, extract_run_id=extract_run_id
    )
    names = {t["trigger"] for t in triggers}
    assert names == {"extraction_failure_spike", "extraction_vetting_failed_spike"}


def test_extraction_spike_not_fired_at_boundary(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    counts = {
        "selected": 10,
        "profiles": {"iof_v1": {"failed": 2, "vetting_failed": 2}},
    }
    extract_run_id = _seed_extraction_result(
        conn, task_id=task_id, scope_id=scope_id, counts=counts
    )
    assert (
        st.extraction_spike_triggers(conn, task_id=task_id, extract_run_id=extract_run_id)
        == []
    )


def test_extraction_spike_no_row_returns_empty(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    assert (
        st.extraction_spike_triggers(conn, task_id=task_id, extract_run_id=uuid.uuid4())
        == []
    )


# --- Class 9: downstream-capability-reduced ---------------------------------


def test_downstream_capability_reduced_fires_on_skip_and_fail(conn: Connection) -> None:
    task_id, run_a = _seed_task_run(conn)
    run_b = seed_run(conn, task_id)
    _stored_event(
        conn,
        task_id=task_id,
        run_id=run_a,
        event_type="component.skipped",
        payload={"component": "characterise", "status": "skipped", "reason": "not_enabled"},
    )
    _stored_event(
        conn,
        task_id=task_id,
        run_id=run_b,
        event_type="component.failed",
        payload={"component": "group", "error": "boom"},
    )
    triggers = st.downstream_capability_reduced_triggers(
        conn, task_id=task_id, run_ids=[run_a, run_b]
    )
    assert len(triggers) == 2
    assert {t["detail"]["component"] for t in triggers} == {"characterise", "group"}
    assert {t["detail"]["event_type"] for t in triggers} == {
        "component.skipped",
        "component.failed",
    }


def test_downstream_capability_reduced_not_fired_on_clean_completion(conn: Connection) -> None:
    task_id, run_id = _seed_task_run(conn)
    _stored_event(
        conn,
        task_id=task_id,
        run_id=run_id,
        event_type="component.completed",
        payload={"component": "screen", "screened": 5},
    )
    assert (
        st.downstream_capability_reduced_triggers(conn, task_id=task_id, run_ids=[run_id])
        == []
    )


def test_downstream_capability_reduced_empty_run_ids(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    assert (
        st.downstream_capability_reduced_triggers(conn, task_id=task_id, run_ids=[]) == []
    )


# --- The aggregator ----------------------------------------------------------


def test_floor_triggers_after_acquire_fires_class2_and_class9(conn: Connection) -> None:
    task_id, acquire_run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    _seed_coverage_record(
        conn,
        task_id=task_id,
        scope_id=scope_id,
        run_id=acquire_run_id,
        adequacy_verdict="inadequate",
        stop_condition="completed",
    )
    skip_run_id = seed_run(conn, task_id)
    _stored_event(
        conn,
        task_id=task_id,
        run_id=skip_run_id,
        event_type="component.skipped",
        payload={"component": "characterise", "status": "skipped", "reason": "not_enabled"},
    )
    triggers = st.floor_triggers(
        conn,
        task_id=task_id,
        boundary_component="after_acquire",
        evidence_scope_id=scope_id,
        run_ids={"acquire": acquire_run_id, "characterise": skip_run_id},
    )
    names = {t["trigger"] for t in triggers}
    assert names == {"coverage_inadequate", "downstream_capability_reduced"}


def test_floor_triggers_pre_select_fires_classes_3_6_7(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    screen_run_id = seed_run(conn, task_id)
    for _ in range(st.P2_MIN_RELEVANT - 1):
        _, tss_id = seed_source(conn, task_id)
        seed_screening_result(
            conn, task_id, screen_run_id, scope_id, tss_id, status="relevant"
        )
    types = ["Observational Research Studies"] * 9 + ["Modelling & Simulation"] * 1
    _seed_classification_rows(conn, task_id=task_id, scope_id=scope_id, types=types)
    scores = [1] * 8 + [5] * 2
    _seed_appraisal_rows(conn, task_id=task_id, scope_id=scope_id, scores=scores)
    _stored_event(
        conn,
        task_id=task_id,
        run_id=screen_run_id,
        event_type="component.skipped",
        payload={"component": "characterise", "status": "skipped", "reason": "not_enabled"},
    )

    triggers = st.floor_triggers(
        conn,
        task_id=task_id,
        boundary_component="pre_select",
        evidence_scope_id=scope_id,
        run_ids={"screen": screen_run_id},
    )
    names = {t["trigger"] for t in triggers}
    assert names == {
        "screened_relevant_below_floor",
        "classification_type_mix_collapse",
        "appraisal_quality_collapse",
        "downstream_capability_reduced",
    }


def test_floor_triggers_after_group_fires_class4_and_class9(conn: Connection) -> None:
    task_id, other_run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    flags = {
        "intervention": {
            "status": "failed",
            "failure_class": "timeout",
            "groups_rejected": False,
            "value_cap_exceeded": False,
        },
    }
    group_run_id = _seed_grouping_result(
        conn, task_id=task_id, scope_id=scope_id, flags=flags
    )
    _stored_event(
        conn,
        task_id=task_id,
        run_id=other_run_id,
        event_type="component.failed",
        payload={"component": "group", "error": "boom"},
    )
    triggers = st.floor_triggers(
        conn,
        task_id=task_id,
        boundary_component="after_group",
        evidence_scope_id=scope_id,
        run_ids={"group": group_run_id, "other": other_run_id},
    )
    names = {t["trigger"] for t in triggers}
    assert names == {"grouping_facet_flagged", "downstream_capability_reduced"}


@pytest.mark.parametrize(
    "boundary_component",
    ["after_screen", "after_classify", "after_appraise", "after_extract"],
)
def test_floor_triggers_every_boundary_includes_class9(
    conn: Connection, boundary_component: str
) -> None:
    task_id, tagged_run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    _stored_event(
        conn,
        task_id=task_id,
        run_id=tagged_run_id,
        event_type="component.skipped",
        payload={"component": "characterise", "status": "skipped", "reason": "not_enabled"},
    )
    run_ids = {
        "screen": tagged_run_id,
        "classify": tagged_run_id,
        "appraise": tagged_run_id,
        "extract": tagged_run_id,
    }
    triggers = st.floor_triggers(
        conn,
        task_id=task_id,
        boundary_component=boundary_component,  # type: ignore[arg-type]
        evidence_scope_id=scope_id,
        run_ids=run_ids,
    )
    assert "downstream_capability_reduced" in {t["trigger"] for t in triggers}


def test_floor_triggers_unknown_boundary_raises(conn: Connection) -> None:
    task_id, _run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    with pytest.raises(ValueError, match="unknown floor boundary_component"):
        st.floor_triggers(
            conn,
            task_id=task_id,
            boundary_component="not_a_boundary",  # type: ignore[arg-type]
            evidence_scope_id=scope_id,
            run_ids={},
        )


# --- Structural: readers never write; no component-internal access --------


def test_readers_never_write(conn: Connection) -> None:
    task_id, run_id = _seed_task_run(conn)
    scope_id = seed_scope(conn, task_id)
    _seed_coverage_record(
        conn, task_id=task_id, scope_id=scope_id, run_id=run_id,
        adequacy_verdict="inadequate", stop_condition="error",
    )
    before = _table_counts(conn, task_id)
    st.floor_triggers(
        conn,
        task_id=task_id,
        boundary_component="after_acquire",
        evidence_scope_id=scope_id,
        run_ids={"acquire": run_id},
    )
    after = _table_counts(conn, task_id)
    assert before == after


def test_module_contains_no_write_statements() -> None:
    """Structural guard: the trigger-floor module is pure SELECTs (spec's own rule)."""
    source = inspect.getsource(st)
    for forbidden in (".insert(", ".update(", ".delete("):
        assert forbidden not in source


# --- An Options scoping walk flags a fired floor trigger without pausing -----


def _after_classify(pauses: list[tuple[dict[str, Any], str]]) -> list[dict[str, Any]]:
    return [
        point
        for point, _render in pauses
        if point["boundary"] == "after_component" and point["component"] == "classify"
    ]


def _run_moderate_baseline_walk(
    engine: Engine, *, agent: StubAgentBackend | None = None
) -> tuple[uuid.UUID, RunPlanOutcome, ScriptedIO]:
    """Run a Moderate baseline walk; its two-document stub corpus fires the
    classification collapse trigger at the classify boundary."""
    task_id, scope_id = seed_scoping_task(engine)
    plan = scoping_plan(steering_mode="moderate")
    plan_id = insert_scoping_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
    io = ScriptedIO()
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
        agent=agent,
    )
    return task_id, outcome, io


def test_a_fired_floor_trigger_flags_a_scoping_walk_without_pausing(engine: Engine) -> None:
    task_id: uuid.UUID | None = None
    try:
        task_id, outcome, io = _run_moderate_baseline_walk(engine)
        assert outcome.status == "succeeded"
        assert _after_classify(io.pauses) == []
        assert any(
            step.component == "classify" and step.status == "succeeded"
            for step in outcome.steps
        )
        fired = [
            flag
            for flag in outcome.flagged_events
            if flag["status"] == "triggers_fired" and flag["component"] == "classify"
        ]
        assert [flag["triggers"][0]["trigger"] for flag in fired] == [
            "classification_type_mix_collapse"
        ]
    finally:
        _cleanup(engine, task_id)


def test_the_baseline_gate_still_pauses_a_scoping_walk_with_a_fired_trigger(
    engine: Engine,
) -> None:
    task_id: uuid.UUID | None = None
    try:
        task_id, outcome, io = _run_moderate_baseline_walk(engine)
        assert outcome.status == "succeeded"
        assert [point.get("steer_point") for point, _render in io.pauses] == [BASELINE_CONFIRM]
    finally:
        _cleanup(engine, task_id)


def test_a_watch_promotion_is_recorded_but_does_not_pause_a_scoping_walk(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The watch does not triage a scoping walk today, so the test turns its
    # observation at the fired boundary into a promotion; the real watch still
    # records its judgement.
    real_observe = runner_module._watch_observe_boundary

    def _promote_fired_boundary(*args: Any, **kwargs: Any) -> Any:
        observed = real_observe(*args, **kwargs)
        if kwargs["triggers"]:
            return runner_module._WatchObservation(
                promoted=True, promoted_reason="worth a look"
            )
        return observed

    monkeypatch.setattr(runner_module, "_watch_observe_boundary", _promote_fired_boundary)
    task_id: uuid.UUID | None = None
    try:
        task_id, outcome, io = _run_moderate_baseline_walk(engine, agent=StubAgentBackend())
        assert outcome.status == "succeeded"
        assert _after_classify(io.pauses) == []
        with engine.connect() as conn:
            judged = [
                entry["payload"]["component"]
                for entry in events.read(conn, task_id)
                if entry["event_type"] == steering_events.AGENT_JUDGEMENT_ROUTED
            ]
        assert "classify" in judged
    finally:
        _cleanup(engine, task_id)
