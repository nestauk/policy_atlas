"""The baseline's measures: read, and corrected by the user while the check-in is open."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from policy_atlas.api.continuation import answer_check_in
from policy_atlas.core.schema import (
    baseline_measure,
    capability_run,
    document_read,
    evidence_scope,
    option,
)
from policy_atlas.evidence_search.sourcing.search_loop import SEARCH_PLAN_KEY
from policy_atlas.options_scoping.baseline.text import baseline_short_form
from policy_atlas.options_scoping.reads.reads_backend import StubReadsBackend
from policy_atlas.options_scoping.status.status import mark_status
from policy_atlas.runtime.step_io import StepIO
from tests.api.resource_support import api_client
from tests.api.test_baseline_gate_checkin import _own, _park_at_gate
from tests.runtime.test_baseline_gate import scoping_plan
from tests.runtime.test_runner import _cleanup


def _measure(engine: Engine, task_id: uuid.UUID, walk_id: uuid.UUID, name: str) -> uuid.UUID:
    measure_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            baseline_measure.insert().values(
                baseline_measure_id=measure_id,
                task_id=task_id,
                capability_run_id=walk_id,
                name=name,
                what_it_does="Offers a job or training.",
                applies_in="England",
                state="in_force",
                events=[{"date": "2024-04", "marks": "started", "confirmed": True}],
                sources=[],
                origin="model",
                removed=False,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
    return measure_id


def _url(task_id: uuid.UUID, measure_id: uuid.UUID | None = None) -> str:
    base = f"/api/v1/tasks/{task_id}/baseline/measures"
    return base if measure_id is None else f"{base}/{measure_id}"


def _row(engine: Engine, measure_id: uuid.UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(baseline_measure).where(baseline_measure.c.baseline_measure_id == measure_id)
        ).one()


def test_a_correction_is_stored_as_the_users_with_its_old_value_and_reaches_the_status_call(
    engine: Engine, tmp_path: Path
) -> None:
    task_id: uuid.UUID | None = None
    try:
        with api_client(tmp_path) as (client, owner, _other):
            task_id, walk_id, _check_in, _plan = _park_at_gate(engine)
            _own(engine, task_id, owner)
            measure_id = _measure(engine, task_id, walk_id, "Youth guarantee")

            changed = client.patch(
                _url(task_id, measure_id),
                headers=owner,
                json={
                    "state": "ended",
                    "applies_in": "England and Wales",
                    "events": [{"date": "2025-03", "marks": "ended"}],
                },
            )
            assert changed.status_code == 200, changed.text
            body = changed.json()
            assert (body["state"], body["applies_in"], body["origin"]) == (
                "ended",
                "England and Wales",
                "model",
            )
            assert body["changed_from"]["state"] == "in_force"
            assert body["changed_from"]["applies_in"] == "England"
            # A second change keeps the original value.
            again = client.patch(
                _url(task_id, measure_id), headers=owner, json={"name": "The Youth Guarantee"}
            )
            assert again.status_code == 200, again.text
            assert again.json()["changed_from"]["name"] == "Youth guarantee"
            for refused in (
                {"events": [{"date": "2025-13", "marks": "ended"}]},
                {"events": [{"date": "2025", "marks": "happened"}]},
                {"state": "rumoured"},
            ):
                bad = client.patch(_url(task_id, measure_id), headers=owner, json=refused)
                assert bad.status_code == 422, (refused, bad.text)

            read = client.get(f"/api/v1/tasks/{task_id}/baseline", headers=owner)
            assert read.status_code == 200, read.text
            assert read.json()["correctable"] is True
            assert read.json()["basis"] == {"documents_read": 2, "in_full": 2, "abstract_only": 0}
            [measure] = read.json()["measures"]
            assert measure["name"] == "The Youth Guarantee"

        backend = StubReadsBackend()
        with engine.begin() as conn:
            conn.execute(
                option.insert().values(
                    option_id=uuid.uuid4(),
                    task_id=task_id,
                    name="A youth guarantee",
                    description="A job or training for every young person.",
                    design={},
                    outcomes=[],
                    origin="suggested",
                    state="included",
                    secondary_lever_types=[],
                    created_at=datetime.now(UTC),
                    updated_at=datetime.now(UTC),
                )
            )
            one = StepIO.over_connection(conn, task_id=task_id, run_id=uuid.uuid4())
            mark_status(
                one.read,
                one.write_item,
                task_id=task_id,
                plan=scoping_plan(),
                backend=backend,
            )
        [(_step, messages)] = backend.structured_calls
        sent = str(messages[-1]["content"])
        assert '"applies_in": "England and Wales"' in sent
        assert '"changed_by_user": true' in sent
    finally:
        _cleanup(engine, task_id)


def test_add_and_remove_work_and_a_removed_measure_leaves_the_short_form(
    engine: Engine, tmp_path: Path
) -> None:
    task_id: uuid.UUID | None = None
    try:
        with api_client(tmp_path) as (client, owner, _other):
            task_id, walk_id, _check_in, _plan = _park_at_gate(engine)
            _own(engine, task_id, owner)
            kickstart = _measure(engine, task_id, walk_id, "Kickstart")

            added = client.post(
                _url(task_id),
                headers=owner,
                json={"name": "Youth hubs", "state": "in_force", "applies_in": "Wales"},
            )
            assert added.status_code == 201, added.text
            assert added.json()["origin"] == "user"
            assert added.json()["changed_from"] is None
            # The screen always sends events; empty or not, they are stored as sent.
            for name, events in (
                ("Youth jobs fund", []),
                ("Skills bootcamps", [{"date": "2024-04", "marks": "started"}]),
            ):
                with_events = client.post(
                    _url(task_id),
                    headers=owner,
                    json={"name": name, "state": "in_force", "events": events},
                )
                assert with_events.status_code == 201, with_events.text
                assert _row(engine, uuid.UUID(with_events.json()["measure_id"])).events == events

            removed = client.delete(_url(task_id, kickstart), headers=owner)
            assert removed.status_code == 204, removed.text
            row = _row(engine, kickstart)
            assert row.removed is True
            assert row.changed_from["removed"] is False

            measures = client.get(f"/api/v1/tasks/{task_id}/baseline", headers=owner).json()[
                "measures"
            ]
            assert [(m["name"], m["removed"]) for m in measures] == [
                ("Kickstart", True),
                ("Youth hubs", False),
                ("Youth jobs fund", False),
                ("Skills bootcamps", False),
            ]
        with engine.connect() as conn:
            short = baseline_short_form(conn, task_id)
        assert "Youth hubs" in short
        assert "Kickstart" not in short
    finally:
        _cleanup(engine, task_id)


def test_a_measure_with_a_control_character_is_refused(engine: Engine, tmp_path: Path) -> None:
    task_id: uuid.UUID | None = None
    try:
        with api_client(tmp_path) as (client, owner, _other):
            task_id, walk_id, _check_in, _plan = _park_at_gate(engine)
            _own(engine, task_id, owner)
            measure_id = _measure(engine, task_id, walk_id, "Youth guarantee")

            added = client.post(_url(task_id), headers=owner, json={"name": "Youth\x00hubs"})
            changed = client.patch(
                _url(task_id, measure_id), headers=owner, json={"applies_in": "Wales\x00"}
            )

            assert (added.status_code, changed.status_code) == (422, 422)
            assert _row(engine, measure_id).applies_in == "England"
    finally:
        _cleanup(engine, task_id)


def test_a_correction_is_refused_after_the_check_in_is_answered(
    engine: Engine, tmp_path: Path
) -> None:
    task_id: uuid.UUID | None = None
    try:
        with api_client(tmp_path) as (client, owner, other):
            task_id, walk_id, check_in_id, _plan = _park_at_gate(engine)
            _own(engine, task_id, owner)
            measure_id = _measure(engine, task_id, walk_id, "Youth guarantee")
            not_owner = client.patch(
                _url(task_id, measure_id), headers=other, json={"state": "ended"}
            )
            assert not_owner.status_code == 404, not_owner.text

            answer_check_in(
                engine,
                task_id=task_id,
                check_in_id=check_in_id,
                response={"kind": "option", "option_id": "change_plan"},
                actor="user-1",
            )
            for response in (
                client.patch(_url(task_id, measure_id), headers=owner, json={"state": "ended"}),
                client.post(_url(task_id), headers=owner, json={"name": "Youth hubs"}),
                client.delete(_url(task_id, measure_id), headers=owner),
            ):
                assert response.status_code == 409, response.text
                assert response.json()["error"]["code"] == "check_in_not_open"
            assert _row(engine, measure_id).state == "in_force"
            read = client.get(f"/api/v1/tasks/{task_id}/baseline", headers=owner)
            assert read.json()["correctable"] is False
    finally:
        _cleanup(engine, task_id)


def test_the_basis_counts_first_reads_stored_under_an_earlier_walk(
    engine: Engine, tmp_path: Path
) -> None:
    task_id: uuid.UUID | None = None
    try:
        with api_client(tmp_path) as (client, owner, _other):
            task_id, walk_id, _check_in, _plan = _park_at_gate(engine)
            _own(engine, task_id, owner)
            # A retry walk skips documents already read, so their reads keep the
            # earlier walk's id.
            earlier = uuid.uuid4()
            with engine.begin() as conn:
                walk = conn.execute(
                    select(capability_run).where(capability_run.c.capability_run_id == walk_id)
                ).one()
                conn.execute(
                    capability_run.insert().values(
                        {**walk._asdict(), "capability_run_id": earlier, "status": "failed"}
                    )
                )
                conn.execute(
                    update(document_read)
                    .where(document_read.c.capability_run_id == walk_id)
                    .values(capability_run_id=earlier)
                )
            read = client.get(f"/api/v1/tasks/{task_id}/baseline", headers=owner)
            assert read.status_code == 200, read.text
            assert read.json()["basis"] == {"documents_read": 2, "in_full": 2, "abstract_only": 0}
    finally:
        _cleanup(engine, task_id)


@pytest.mark.slow
def test_the_read_returns_the_stored_search_plan_and_null_without_one(
    engine: Engine, tmp_path: Path
) -> None:
    task_id: uuid.UUID | None = None
    try:
        with api_client(tmp_path) as (client, owner, _other):
            task_id, walk_id, _check_in, _plan = _park_at_gate(engine)
            _own(engine, task_id, owner)
            with engine.connect() as conn:
                scope_id, context = conn.execute(
                    select(evidence_scope.c.evidence_scope_id, evidence_scope.c.context)
                    .join(
                        capability_run,
                        capability_run.c.evidence_scope_id == evidence_scope.c.evidence_scope_id,
                    )
                    .where(capability_run.c.capability_run_id == walk_id)
                ).one()
            stored = context[SEARCH_PLAN_KEY]["groups"]

            read = client.get(f"/api/v1/tasks/{task_id}/baseline", headers=owner)
            assert read.status_code == 200, read.text
            assert read.json()["search_plan"] == [
                {
                    "covers": group["covers"],
                    "need": group["need"],
                    "searches": [
                        {"source": q["source"], "query": q["query"], "why": None}
                        for q in group["queries"]
                    ],
                }
                for group in stored
            ]
            assert stored and stored[0]["queries"]

            with engine.begin() as conn:
                conn.execute(
                    update(evidence_scope)
                    .where(evidence_scope.c.evidence_scope_id == scope_id)
                    .values(context={k: v for k, v in context.items() if k != SEARCH_PLAN_KEY})
                )
            again = client.get(f"/api/v1/tasks/{task_id}/baseline", headers=owner)
            assert again.json()["search_plan"] is None
    finally:
        _cleanup(engine, task_id)
