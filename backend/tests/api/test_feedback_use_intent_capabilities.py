"""In-app feedback routes: ``use_intent`` on a theory of change and an options report.

The Evidence search cases are in ``test_feedback_use_intent.py`` and are not
repeated here. These tests cover what depends on the capability of the task:
the target, the walk and the trace, the permitted change reasons, and the
feature flag.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Engine

from policy_atlas.core import events
from policy_atlas.core.schema import artefact, scoping_report
from tests.api.resource_support import create_scoping_task, create_task
from tests.api.test_feedback import URL, _row, _seed_report, feedback_client
from tests.feedback_support import (
    remove_tasks_and_feedback,  # noqa: F401 — autouse
    seed_component_run,
)
from tests.helpers import now, seed_walk

SHOWN_AT = "2026-11-18T09:00:00+00:00"
FLAGS = ("use_intent", "use_intent_toc", "use_intent_scoping")


def _toc_answer(task_id: str, use_intent: str, **overrides: Any) -> dict[str, Any]:
    """Build a use-intent body for a theory of change (it has no report id)."""
    return {
        "kind": "use_intent",
        "surface": "toc_result",
        "task_id": task_id,
        "use_intent": use_intent,
        "shown_at": SHOWN_AT,
        **overrides,
    }


def _report_answer(
    task_id: str, artefact_id: str, surface: str, use_intent: str = "no", **overrides: Any
) -> dict[str, Any]:
    """Build a use-intent body for a report."""
    return {
        "kind": "use_intent",
        "surface": surface,
        "task_id": task_id,
        "artefact_id": artefact_id,
        "use_intent": use_intent,
        "shown_at": SHOWN_AT,
        **overrides,
    }


def _seed_check(
    engine: Engine, task_id: str, *, age_minutes: int, report_trace: str | None
) -> str:
    """Give a theory one successful check walk and return its id.

    Args:
        engine: The test engine.
        task_id: The theory-of-change task.
        age_minutes: How long ago the walk started.
        report_trace: The trace of the walk's ``toc_report`` step. ``None``
            for a check of named links, which does not rewrite the report.
    """
    task_uuid = uuid.UUID(task_id)
    with engine.begin() as conn:
        walk = seed_walk(
            conn,
            task_uuid,
            capability="theory_of_change",
            purpose="toc",
            context={"toc_walk": "check"},
            started_at=now() - timedelta(minutes=age_minutes),
        )
        seed_component_run(
            conn,
            task_uuid,
            walk.walk_id,
            "toc_judge",
            trace_id="trace-judge",
            age_minutes=age_minutes,
        )
        if report_trace is not None:
            run_id = seed_component_run(
                conn,
                task_uuid,
                walk.walk_id,
                "toc_report",
                trace_id=report_trace,
                age_minutes=age_minutes,
            )
            events.append(
                conn,
                task_id=task_uuid,
                run_id=run_id,
                event_type="component.completed",
                payload={"component": "toc_report"},
            )
    return str(walk.walk_id)


def _seed_scoping(engine: Engine, task_id: str, *, age_days: int = 0) -> dict[str, str]:
    """Give an options task a baseline and a comparison report, each with its walk.

    ``age_days`` is how long ago the comparison report was written.
    """
    task_uuid = uuid.UUID(task_id)
    ids = {"baseline": uuid.uuid4(), "report": uuid.uuid4()}
    with engine.begin() as conn:
        for name, component in (("baseline", "baseline_write"), ("report", "scoping_report")):
            walk = seed_walk(conn, task_uuid)
            seed_component_run(
                conn, task_uuid, walk.walk_id, component, trace_id=f"trace-{component}"
            )
            conn.execute(
                artefact.insert().values(
                    artefact_id=ids[name],
                    task_id=task_uuid,
                    capability_run_id=walk.walk_id,
                    title=name,
                    created_at=now(),
                )
            )
        conn.execute(
            scoping_report.insert().values(
                scoping_report_id=uuid.uuid4(),
                task_id=task_uuid,
                generation=1,
                covers=[],
                artefact_id=ids["report"],
                capability_run_id=walk.walk_id,
                created_at=now() - timedelta(days=age_days),
            )
        )
    return {
        "baseline": str(ids["baseline"]),
        "report": str(ids["report"]),
        "run_id": str(walk.walk_id),
    }


def test_a_theory_has_one_answer_per_task_across_two_checks(
    tmp_path: Path, engine: Engine
) -> None:
    """The target is the task; a changed answer pins to the walk that wrote the report then."""
    with feedback_client(tmp_path, "use_intent_toc") as (client, owner, _other, langfuse):
        task_id = create_task(client, owner, capability="theory_of_change")
        # No check has written a report: there is nothing to ask about.
        assert client.post(URL, headers=owner, json=_toc_answer(task_id, "no")).status_code == 404

        first_walk = _seed_check(engine, task_id, age_minutes=30, report_trace="trace-report-1")
        body = _toc_answer(task_id, "with_edits", change_reasons=["missing_steps"])
        first = client.post(URL, headers=owner, json=body)

        assert first.status_code == 201, first.text
        row = _row(engine, first.json()["feedback_event_id"])
        assert (row["surface"], row["kind"]) == ("toc_result", "use_intent")
        assert (row["target_type"], row["target_id"]) == ("task", task_id)
        assert (str(row["capability_run_id"]), row["trace_id"]) == (first_walk, "trace-report-1")
        assert row["payload"]["change_reasons"] == ["missing_steps"]
        score = langfuse.scores[0]
        assert (score["name"], score["value"], score["trace_id"]) == (
            "use_intent",
            1.0,
            "trace-report-1",
        )

        # A second full check, then a check of named links that writes no report.
        second_walk = _seed_check(engine, task_id, age_minutes=10, report_trace="trace-report-2")
        _seed_check(engine, task_id, age_minutes=1, report_trace=None)
        second = client.post(URL, headers=owner, json=_toc_answer(task_id, "as_is"))

        assert second.status_code == 201, second.text
        row = _row(engine, second.json()["feedback_event_id"])
        assert (str(row["capability_run_id"]), row["trace_id"]) == (second_walk, "trace-report-2")
        assert _row(engine, first.json()["feedback_event_id"])["retracted_at"] is not None
        listing = client.get(URL, headers=owner, params={"task_id": task_id, "kind": "use_intent"})
        assert [
            (record["feedback_event_id"], record["target_id"]) for record in listing.json()["data"]
        ] == [(second.json()["feedback_event_id"], task_id)]


def test_an_options_answer_is_about_the_comparison_report_only(
    tmp_path: Path, engine: Engine
) -> None:
    """The report is the target and the trace is its writing step's; a baseline is a 404."""
    with feedback_client(tmp_path, "use_intent_scoping") as (client, owner, _other, langfuse):
        task_id = create_scoping_task(client, owner)
        seeded = _seed_scoping(engine, task_id)
        body = _report_answer(
            task_id, seeded["report"], "scoping_report", change_reasons=["missing_options"]
        )

        response = client.post(URL, headers=owner, json=body)

        assert response.status_code == 201, response.text
        row = _row(engine, response.json()["feedback_event_id"])
        assert (row["surface"], row["target_type"]) == ("scoping_report", "report")
        assert row["target_id"] == seeded["report"]
        assert (str(row["capability_run_id"]), row["trace_id"]) == (
            seeded["run_id"],
            "trace-scoping_report",
        )
        assert langfuse.scores[0]["trace_id"] == "trace-scoping_report"

        baseline = _report_answer(task_id, seeded["baseline"], "scoping_report")
        assert client.post(URL, headers=owner, json=baseline).status_code == 404
        assert len(langfuse.scores) == 1


def test_a_field_of_another_capability_is_refused(tmp_path: Path, engine: Engine) -> None:
    """A reason, a surface or a report id that belongs to another capability is a 422."""
    with feedback_client(tmp_path, *FLAGS) as (client, owner, _other, langfuse):
        search = _seed_report(engine, create_task(client, owner))
        search_ids = (search["task_id"], search["artefact_id"])
        theory = create_task(client, owner, capability="theory_of_change")
        _seed_check(engine, theory, age_minutes=5, report_trace="trace-report")
        options = create_scoping_task(client, owner)

        options_ids = (options, _seed_scoping(engine, options)["report"])
        no_report_id = _report_answer(*search_ids, "report_key_findings")
        del no_report_id["artefact_id"]
        theory_reason, options_reason = ["missing_steps"], ["implausible_links"]
        refused = [
            # A reason of another capability.
            _toc_answer(theory, "no", change_reasons=["length"]),
            _report_answer(*search_ids, "report_key_findings", change_reasons=theory_reason),
            _report_answer(*options_ids, "scoping_report", change_reasons=options_reason),
            # A surface of another capability.
            _toc_answer(theory, "no", surface="report_key_findings"),
            _report_answer(*search_ids, "toc_result"),
            _report_answer(*options_ids, "report_key_findings"),
            # A theory has no report id; a report answer needs one.
            _toc_answer(theory, "no", artefact_id=search["artefact_id"]),
            no_report_id,
        ]

        for body in refused:
            response = client.post(URL, headers=owner, json=body)
            assert response.status_code == 422, (body, response.text)
        assert langfuse.scores == []


def test_each_capability_has_its_own_flag(tmp_path: Path, engine: Engine) -> None:
    """The flag of one capability does not turn the question on for another."""

    def seed(client: Any, owner: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any], str]:
        search = _seed_report(engine, create_task(client, owner))
        theory = create_task(client, owner, capability="theory_of_change")
        _seed_check(engine, theory, age_minutes=5, report_trace="trace-report")
        search_body = _report_answer(
            search["task_id"], search["artefact_id"], "report_key_findings"
        )
        return search_body, _toc_answer(theory, "no"), theory

    with feedback_client(tmp_path, "use_intent") as (client, owner, _other, _langfuse):
        search_body, theory_body, theory = seed(client, owner)

        assert client.post(URL, headers=owner, json=search_body).status_code == 201
        assert client.post(URL, headers=owner, json=theory_body).status_code == 404
        listing = client.get(URL, headers=owner, params={"task_id": theory, "kind": "use_intent"})
        assert listing.status_code == 404

    with feedback_client(tmp_path, "use_intent_toc") as (client, owner, _other, _langfuse):
        search_body, theory_body, theory = seed(client, owner)

        assert client.post(URL, headers=owner, json=theory_body).status_code == 201
        assert client.post(URL, headers=owner, json=search_body).status_code == 404
        listing = client.get(
            URL, headers=owner, params={"task_id": search_body["task_id"], "kind": "use_intent"}
        )
        assert listing.status_code == 404
