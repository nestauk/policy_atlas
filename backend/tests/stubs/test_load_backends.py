"""A stub run with the load-test bundle: real-sized token counts, and only test documents stored."""

from __future__ import annotations

import contextlib
import hashlib
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from policy_atlas.core.schema import event_log, source_snapshot, task_source_snapshot
from policy_atlas.runtime.runner import NullIO, run_plan
from policy_atlas.stubs import corpus
from policy_atlas.stubs.load import load_test_backends
from tests.runtime.test_runner import _base_plan, _cleanup, _seed_task

pytestmark = pytest.mark.slow

_REPO = Path(__file__).resolve().parents[3]
_PROFILE = _REPO / "scripts" / "load" / "stub_profile.json"
_REAL_DOCUMENTS = Path(__file__).resolve().parents[1] / "data" / "fulltext"


def test_a_stub_run_stores_only_test_documents_and_records_profile_tokens(
    engine: Engine,
) -> None:
    waits: list[float] = []
    backends = load_test_backends(
        # A small corpus keeps the run short; the documents keep their real size.
        {"STUB_PROFILE": str(_PROFILE), "STUB_SEED": "7", "STUB_DOCUMENT_COUNT": "6"},
        sleep=waits.append,
    )
    assert backends is not None
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(
            search_effort="rapid",
            analysis_depth="standard",
            components=["screen_full"],
            component_rationale={"screen_full": "Full-text confirmation"},
            grouping_facets=None,
            steering_mode="unattended",
            steer_point_defaults=[],
        )
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=backends,
            io=NullIO(),
            session_id=task_id,
        )

        with engine.connect() as conn:
            stored = conn.execute(
                select(source_snapshot.c.body_hash, source_snapshot.c.source_locator)
                .join(
                    task_source_snapshot,
                    task_source_snapshot.c.full_text_snapshot_id
                    == source_snapshot.c.source_snapshot_id,
                )
                .where(task_source_snapshot.c.task_id == task_id)
            ).all()
            usage = [
                payload["usage_totals"]
                for payload in conn.execute(
                    select(event_log.c.payload)
                    .where(event_log.c.task_id == task_id)
                    .where(event_log.c.event_type == "component.timing")
                ).scalars()
            ]
    finally:
        # The stored documents are shared (keyed by their bytes): one that another
        # task's report still cites stays, with this task's own rows.
        with contextlib.suppress(IntegrityError):
            _cleanup(engine, task_id)

    real = {hashlib.sha256(path.read_bytes()).hexdigest() for path in _REAL_DOCUMENTS.iterdir()}
    assert outcome.status == "succeeded"
    assert stored, "the run stored no full text"
    assert all(row.body_hash and row.body_hash not in real for row in stored)
    assert all(corpus.DocumentSource().name_of(row.source_locator) for row in stored)
    assert any(totals and totals["prompt"] > 0 for totals in usage)
    assert waits and all(wait >= 0 for wait in waits)
