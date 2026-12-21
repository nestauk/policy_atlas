"""The Evidence search report's skeleton and the directive's per-section turn cap.

DB-backed (``conn``, rolled back per test) with stub backends, as
``test_synthesise.py`` does.
"""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import Connection

from policy_atlas.core.embeddings import StubEmbeddingBackend
from policy_atlas.core.schema import source_snapshot, synthesis_result, task_source_snapshot
from policy_atlas.evidence_search.synthesis.grounding_judge import StubGroundingJudgeBackend
from policy_atlas.evidence_search.synthesis.synthesis_backend import StubSynthesisBackend
from policy_atlas.evidence_search.synthesis.synthesis_tools import SECTION_TURN_CAP
from policy_atlas.evidence_search.synthesis.synthesise import (
    CONCLUSIONS_TITLE,
    SynthesiseContext,
    synthesise_scope,
)
from policy_atlas.runtime.progress import ProgressEmitter
from policy_atlas.runtime.step_io import StepIO
from tests.helpers import seed_ingested_full_text, seed_scope, seed_task_and_run
from tests.helpers import seed_select_doc as _seed_select_doc


class _RecordingEmitter(ProgressEmitter):
    """A progress emitter that records events instead of writing them."""

    def __init__(self) -> None:
        super().__init__(cast("Any", None), task_id=uuid.uuid4(), run_id=uuid.uuid4())
        self.events: list[tuple[str, dict[str, Any]]] = []

    def _append(self, event_type: str, payload: dict[str, Any]) -> None:
        self.events.append((event_type, payload))


def _seed_corpus(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    scope_id: uuid.UUID,
    backends: tuple[str, ...] = ("overton", "overton", "openalex"),
) -> list[uuid.UUID]:
    """Seed screened-in, classified, appraised, ingested documents."""
    tss_ids: list[uuid.UUID] = []
    for index, backend in enumerate(backends):
        tss_id = _seed_select_doc(
            conn,
            task_id,
            run_id,
            scope_id,
            title=f"Status quo source {index}",
        )
        conn.execute(
            update(source_snapshot)
            .where(
                source_snapshot.c.source_snapshot_id
                == select(task_source_snapshot.c.source_snapshot_id)
                .where(task_source_snapshot.c.task_source_snapshot_id == tss_id)
                .scalar_subquery()
            )
            .values(
                metadata={
                    "title": f"Status quo source {index}",
                    "abstract": "Abstract.",
                    "year": 2025,
                    "backend": backend,
                }
            )
        )
        seed_ingested_full_text(conn, tss_id=tss_id, chunks=[f"Status quo chunk {index}."])
        tss_ids.append(tss_id)
    return tss_ids


def _run(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    scope_id: uuid.UUID,
    context: dict[str, Any],
    progress_emitter: ProgressEmitter | None = None,
) -> dict[str, Any]:
    return synthesise_scope(
        StepIO.over_connection(conn, task_id=task_id, run_id=run_id),
        task_id=task_id,
        run_id=run_id,
        context=SynthesiseContext(
            scope_id=scope_id,
            intent="What works for the target group?",
            context=context,
        ),
        synthesis_backend=StubSynthesisBackend(),
        grounding_judge_backend=StubGroundingJudgeBackend(),
        embedding_backend=StubEmbeddingBackend(),
        progress_emitter=progress_emitter,
    )


def test_evidence_search_skeleton_still_leads_with_key_findings(conn: Connection) -> None:
    """Conclusions is injected, the key-findings pass runs and the skeleton leads with it."""
    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    _seed_corpus(conn, task_id=task_id, run_id=run_id, scope_id=scope_id)
    emitter = _RecordingEmitter()

    _run(
        conn,
        task_id=task_id,
        run_id=run_id,
        scope_id=scope_id,
        context={},
        progress_emitter=emitter,
    )

    skeleton = next(
        payload for event_type, payload in emitter.events if event_type == "artefact.skeleton"
    )
    titles = [entry["title"] for entry in skeleton["sections"]]
    assert titles[0] == "Key findings"
    # Conclusions ends the body; the case-studies slot follows and the
    # introduction's slot comes last.
    assert titles[-3:] == [CONCLUSIONS_TITLE, "Case studies", "Full report"]
    assert "Sources" not in titles
    row = conn.execute(
        select(synthesis_result).where(synthesis_result.c.task_id == task_id)
    ).one()
    assert row.synthesis_provenance["directive"]["template"] is None
    assert "depth_label" not in row.counts


def test_directive_rejects_an_out_of_range_section_turn_cap(conn: Connection) -> None:
    from policy_atlas.evidence_search.synthesis.synthesise import SynthesiseFailure

    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    _seed_corpus(conn, task_id=task_id, run_id=run_id, scope_id=scope_id)
    sections = [{"title": "Cost", "focus": "What it costs.", "turn_cap": SECTION_TURN_CAP + 1}]

    with pytest.raises(SynthesiseFailure, match="turn_cap"):
        _run(
            conn,
            task_id=task_id,
            run_id=run_id,
            scope_id=scope_id,
            context={"synthesis": {"sections": sections}},
        )
