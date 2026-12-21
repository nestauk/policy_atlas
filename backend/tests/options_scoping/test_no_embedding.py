"""No scope of an options-scoping task writes a vector; Evidence search still embeds."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from policy_atlas.core.embeddings import NO_EMBEDDING_KEY
from policy_atlas.core.schema import (
    chunk,
    chunk_embedding,
    evidence_scope,
    task,
    task_plan,
    task_source_snapshot,
    tss_owns_snapshot,
)
from policy_atlas.evidence_search.sourcing.acquire import BackendCaps
from policy_atlas.runtime import runner as runner_module
from policy_atlas.runtime.agent import persist_approved_plan
from policy_atlas.runtime.capability_registry import OPTIONS_SCOPING
from policy_atlas.runtime.runner import RunnerBackends
from policy_atlas.runtime.task_plan import ComponentStep
from tests.helpers import now, oa_record, start_and_run
from tests.runtime.test_option_search import _await_children_ended, _longlist_plan
from tests.runtime.test_runner import _base_plan, _cleanup, _seed_task

#: A committed fixture document the default fetcher serves without egress.
_FIXTURE_URL = "https://doi.org/10.99999/cacf1b906a"


def _record() -> dict[str, Any]:
    record = oa_record(rid="https://openalex.org/W90001", title="A heat pump report")
    record["primary_location"]["landing_page_url"] = _FIXTURE_URL
    return record


class _SameRecords:
    """An OpenAlex-shaped backend that returns the same record for every query."""

    name = "openalex"
    trust_class = "academic_aggregator"
    mode = "scripted"
    caps = BackendCaps(has_snowball=False, has_title_lookup=False)

    def search(self, query: str, **_kwargs: Any) -> list[dict[str, Any]]:
        return [_record()]

    def search_semantic(self, text: str, **_kwargs: Any) -> list[dict[str, Any]]:
        return self.search(text)

    def fetch_citing(self, ids: list[str], **_kwargs: Any) -> list[dict[str, Any]]:
        return []

    def lookup_ids(self, ids: list[str], **_kwargs: Any) -> list[dict[str, Any]]:
        return []

    def fetch_citations(self, record_id: str, **_kwargs: Any) -> list[dict[str, Any]]:
        raise NotImplementedError

    def fetch_references(self, record_ids: list[str], **_kwargs: Any) -> list[dict[str, Any]]:
        raise NotImplementedError

    def lookup_title(self, title: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def lookup_dois(self, dois: list[str], **_kwargs: Any) -> list[dict[str, Any]]:
        raise NotImplementedError


def _scoping_task_through_its_walks(engine: Engine) -> uuid.UUID:
    """Approve an unattended scoping plan and run the baseline and the longlist it opens."""
    task_id = uuid.uuid4()
    plan = _longlist_plan("Youth guarantee").model_copy(
        update={
            "steering_mode": "unattended",
            "steer_point_defaults": [
                {"steer_point": "baseline_confirm", "action": "proceed_flag"}
            ],
        }
    )
    with engine.begin() as conn:
        conn.execute(
            task.insert().values(
                task_id=task_id,
                created_at=now(),
                name="Scoping task",
                status="active",
                updated_at=now(),
                capability=OPTIONS_SCOPING,
            )
        )
        persist_approved_plan(conn, task_id=task_id, plan=plan)
        plan_row = dict(
            conn.execute(select(task_plan).where(task_plan.c.task_id == task_id))
            .mappings()
            .one()
        )
    start_and_run(
        engine,
        task_id=task_id,
        plan_row=plan_row,
        backends=RunnerBackends(search_backends=[_SameRecords()]),
        user_id="user-1",
    )
    _await_children_ended(engine, task_id)
    return task_id


def _chunk_ids(engine: Engine, task_id: uuid.UUID) -> set[uuid.UUID]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                select(chunk.c.chunk_id)
                .join(task_source_snapshot, tss_owns_snapshot(chunk.c.source_snapshot_id))
                .where(task_source_snapshot.c.task_id == task_id)
            ).scalars()
        )


def _vectors(engine: Engine, chunk_ids: set[uuid.UUID]) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                select(func.count())
                .select_from(chunk_embedding)
                .where(chunk_embedding.c.chunk_id.in_(list(chunk_ids)))
            ).scalar_one()
        )


# Slow by nature: a whole scoping task's walks. Its everyday faults are caught fast by
# the test below (an ingest honours the scope's flag),
# test_option_assessment.py::test_an_option_assessment_writes_no_embedding (the
# assessment's scopes) and tests/api/test_longlist_start.py (the longlist scope's flag).
@pytest.mark.slow
def test_the_baseline_and_longlist_walks_write_no_vector(engine: Engine) -> None:
    task_id: uuid.UUID | None = None
    try:
        task_id = _scoping_task_through_its_walks(engine)
        with engine.connect() as conn:
            scopes = conn.execute(
                select(evidence_scope.c.purpose, evidence_scope.c.context).where(
                    evidence_scope.c.task_id == task_id
                )
            ).all()
        assert {"baseline", "longlist", "targeted"} <= {scope.purpose for scope in scopes}
        assert all(scope.context[NO_EMBEDDING_KEY] is True for scope in scopes)
        stored = _chunk_ids(engine, task_id)
        assert stored
        assert _vectors(engine, stored) == 0
    finally:
        _cleanup(engine, task_id)


def _full_text_chunk_ids(engine: Engine, task_id: uuid.UUID) -> set[uuid.UUID]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                select(chunk.c.chunk_id)
                .join(
                    task_source_snapshot,
                    task_source_snapshot.c.full_text_snapshot_id == chunk.c.source_snapshot_id,
                )
                .where(task_source_snapshot.c.task_id == task_id)
            ).scalars()
        )


def _store_full_text(
    engine: Engine, *, context: dict[str, Any] | None = None
) -> tuple[uuid.UUID, uuid.UUID]:
    """Seed a task and run its acquire, screen and full-text steps on :class:`_SameRecords`.

    Returns:
        The task and its scope.
    """
    task_id, scope_id = _seed_task(engine, context=context)
    walk_id = _es_walk(engine, task_id, scope_id)
    for component in ("acquire", "screen_abstract", "ingest_full_text"):
        outcome = runner_module._run_step_attempt(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=_base_plan(),
            plan_id=uuid.uuid4(),
            plan_version=1,
            step=ComponentStep(component=component),
            directive_delta={},
            reference_kwargs={},
            backends=RunnerBackends(search_backends=[_SameRecords()]),
            session_id=None,
            capability_run_id=walk_id,
        )
        assert outcome.status == "succeeded", component
    return task_id, scope_id


def test_an_evidence_search_embeds_a_full_text_a_scoping_task_stored_first(
    engine: Engine,
) -> None:
    """The scoping side is one scoping task's scope (every scoping scope carries the
    flag, see the test above) storing the full text through the same steps."""
    scoping_task: uuid.UUID | None = None
    search_task: uuid.UUID | None = None
    try:
        scoping_task, _ = _store_full_text(
            engine, context={"theme": "housing", NO_EMBEDDING_KEY: True}
        )
        with engine.begin() as conn:
            conn.execute(
                task.update().where(task.c.task_id == scoping_task).values(
                    capability=OPTIONS_SCOPING
                )
            )
        stored = _full_text_chunk_ids(engine, scoping_task)
        assert stored and _vectors(engine, stored) == 0

        search_task, _ = _store_full_text(engine)

        # The same stored full text, now with a vector for each of its chunks.
        assert _full_text_chunk_ids(engine, search_task) >= stored
        assert _vectors(engine, stored) == len(stored)
    finally:
        if search_task is not None:
            # The full text is the scoping task's; its teardown removes it.
            with engine.begin() as conn:
                conn.execute(
                    task_source_snapshot.update()
                    .where(task_source_snapshot.c.task_id == search_task)
                    .values(full_text_snapshot_id=None, full_text_status="not_attempted")
                )
        _cleanup(engine, search_task)
        _cleanup(engine, scoping_task)


def _es_walk(engine: Engine, task_id: uuid.UUID, scope_id: uuid.UUID) -> uuid.UUID:
    """Open the Evidence search walk row its acquire attempt belongs to."""
    from policy_atlas.core.schema import capability_run

    capability_run_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            capability_run.insert().values(
                capability_run_id=capability_run_id,
                task_id=task_id,
                evidence_scope_id=scope_id,
                capability="evidence_search",
                plan_id=uuid.uuid4(),
                plan_version=1,
                status="running",
                started_at=now(),
            )
        )
    return capability_run_id
