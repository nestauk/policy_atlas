"""Quote-check bases are built only for the documents a claim cites.

A run over many screened-in documents, of which a few are cited, builds a basis
for the cited ones only, and writes the same report, citations and quote
outcomes as a run that builds every document's basis up front.
"""

from __future__ import annotations

import json
import random
import tracemalloc
import uuid
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core.schema import annotation, block, citation, synthesis_result
from policy_atlas.core.usage import UsageResult
from policy_atlas.evidence_search.extract.quote_verify import BasisText, build_basis
from policy_atlas.evidence_search.synthesis import synthesise
from policy_atlas.evidence_search.synthesis.section_prompt import (
    ChunkCitationWire,
    ClaimWire,
    SectionProposalWire,
    SectionWire,
)
from policy_atlas.evidence_search.synthesis.synthesis_backend import SectionTurn
from policy_atlas.evidence_search.synthesis.synthesis_tools import ToolExchange
from tests.evidence_search.synthesis.test_synthesise import _run_synthesise
from tests.helpers import (
    seed_ingested_full_text,
    seed_run,
    seed_scope,
    seed_select_doc,
    seed_task_and_run,
)
from tests.synthesis_wire import ScriptedSynthesisBackend, prose_section

_DOCS = 12


def _chunks(index: int) -> list[str]:
    return [
        f"Report {index} says the rate fell sharply after",
        f"the programme began in district {index}.",
    ]


class _TwoDocCitingBackend(ScriptedSynthesisBackend):
    """Searches chunks, then cites two documents: one quote spans a chunk boundary."""

    def section_turn(
        self,
        seed: dict[str, Any],
        transcript: list[ToolExchange],
        *,
        force_emit: bool,
        carried: Any = None,
    ) -> UsageResult[SectionTurn]:
        del force_emit, carried
        if seed.get("section_index", 0) != 0:
            return {"tool_calls": [], "claims": prose_section(claims=[])}, None
        if not transcript:
            return {
                "tool_calls": [{"tool": "search_chunks", "arguments": {"query": "rate programme"}}],
                "claims": None,
            }, None
        first_by_doc: dict[str, dict[str, Any]] = {}
        for chunk in transcript[0]["result"]["chunks"]:
            first_by_doc.setdefault(chunk["tss_id"], chunk)
        spanning, exact = list(first_by_doc.values())[:2]
        spanning_index = spanning["document_title"].removeprefix("Doc ")
        exact_index = exact["document_title"].removeprefix("Doc ")
        claims = [
            ClaimWire(
                claim_type="chunk",
                text="The rate fell after the programme began (stub).",
                citations=[
                    ChunkCitationWire(
                        chunk_record_id=spanning["chunk_record_id"],
                        quote=(
                            "RATE FELL SHARPLY AFTER THE PROGRAMME BEGAN IN DISTRICT "
                            f"{spanning_index}"
                        ),
                    )
                ],
            ),
            ClaimWire(
                claim_type="chunk",
                text="A second report says so too (stub).",
                citations=[
                    ChunkCitationWire(
                        chunk_record_id=exact["chunk_record_id"],
                        quote=f"Report {exact_index} says",
                    )
                ],
            ),
        ]
        return {"tool_calls": [], "claims": prose_section(claims=claims)}, None


def _report(conn: Connection, run_id: uuid.UUID) -> dict[str, Any]:
    row = conn.execute(select(synthesis_result).where(synthesis_result.c.run_id == run_id)).one()
    block_ids = [uuid.UUID(str(entry["block_id"])) for entry in row.blocks]
    blocks = {
        r.block_id: r.content
        for r in conn.execute(select(block).where(block.c.block_id.in_(block_ids)))
    }
    annotation_rows = conn.execute(
        select(annotation.c.annotation_id, annotation.c.payload).where(
            annotation.c.block_id.in_(block_ids)
        )
    ).all()
    citation_rows = conn.execute(
        select(citation.c.chunk_id, citation.c.quote, citation.c.verification_result)
        .where(citation.c.annotation_id.in_([r.annotation_id for r in annotation_rows]))
        .order_by(citation.c.chunk_id, citation.c.quote)
    ).all()
    return {
        "blocks": [blocks[block_id] for block_id in block_ids],
        "annotations": sorted((r.payload for r in annotation_rows), key=json.dumps),
        "citations": [tuple(r) for r in citation_rows],
        "counts": row.counts,
    }


def test_a_run_builds_bases_only_for_cited_documents_with_the_same_report(
    conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    for index in range(_DOCS):
        tss_id = seed_select_doc(conn, task_id, run_id, scope_id, title=f"Doc {index}")
        seed_ingested_full_text(conn, tss_id=tss_id, chunks=_chunks(index))

    built: list[str] = []

    def _spy(segments: Any) -> BasisText:
        basis = build_basis(segments)
        built.append(basis.raw_text)
        return basis

    monkeypatch.setattr(synthesise, "build_basis", _spy)
    proposal = SectionProposalWire(
        sections=[SectionWire(title="Rate change", focus="What changed")]
    )
    _run_synthesise(
        conn, task_id=task_id, run_id=run_id, scope_id=scope_id,
        backend=_TwoDocCitingBackend(proposal=proposal),
    )
    lazy_report = _report(conn, run_id)
    lazy_builds = list(built)

    statuses = [
        entry["match_status"]
        for payload in lazy_report["annotations"]
        if payload.get("claim_type") == "chunk"
        for entry in payload["citations"]
    ]
    assert sorted(statuses) == ["exact", "normalised"]
    assert len(lazy_report["citations"]) == 3  # the boundary quote writes one row per chunk
    assert len(lazy_builds) == 2
    assert len(set(lazy_builds)) == 2

    class _EagerBases(synthesise._LazyBases):
        """Every document's basis built up front and kept, as before."""

        def __init__(self, segments_by_snapshot: Any) -> None:
            super().__init__(segments_by_snapshot)
            self._eager = {key: _spy(value) for key, value in segments_by_snapshot.items()}

        def __getitem__(self, key: str) -> BasisText:
            return self._eager[key]

    built.clear()
    monkeypatch.setattr(synthesise, "_LazyBases", _EagerBases)
    eager_run_id = seed_run(conn, task_id)
    _run_synthesise(
        conn, task_id=task_id, run_id=eager_run_id, scope_id=scope_id,
        backend=_TwoDocCitingBackend(proposal=proposal),
    )
    assert len(set(built)) == _DOCS
    assert _report(conn, eager_run_id) == lazy_report


def _segments(count: int, length: int) -> dict[str, list[tuple[str | None, str]]]:
    rng = random.Random(count * length)
    words = ["evidence", "Policy", "rate", "**fell**", "after", "the", "programme", "<br>"]
    segments: dict[str, list[tuple[str | None, str]]] = {}
    for doc in range(count):
        text = " ".join(rng.choice(words) for _ in range(length // 6))[:length]
        cut = len(text) // 2
        segments[f"snap-{doc}"] = [(f"c{doc}a", text[:cut]), (f"c{doc}b", text[cut:])]
    return segments


def test_bases_beyond_the_cache_bound_are_rebuilt_and_still_right(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    segments = _segments(10, 500)
    monkeypatch.setattr(synthesise, "_BASIS_CACHE_CHARS", 1_500)
    builds: list[str] = []

    def _spy(parts: Any) -> BasisText:
        builds.append(parts[0][0])
        return build_basis(parts)

    monkeypatch.setattr(synthesise, "build_basis", _spy)
    bases = synthesise._LazyBases(segments)
    order = [f"snap-{doc}" for doc in range(10)] * 2 + ["snap-9", "snap-9"]
    for key in order:
        basis = bases.get(key)
        expected = build_basis(segments[key])
        assert basis is not None
        assert basis.normalised == expected.normalised
        assert basis.raw_start == expected.raw_start
        assert basis.raw_end == expected.raw_end
        assert basis.segments == expected.segments
        assert sum(len(b.raw_text) for b in bases._built.values()) <= 1_500
    # Ten documents do not fit the bound, so the second pass rebuilds them; the
    # last document, still cached, is not rebuilt.
    assert len(builds) == 20
    assert bases.get("snap-missing") is None
    assert "snap-missing" not in bases
    assert set(bases) == set(segments)


@pytest.mark.slow
def test_building_twenty_bases_lazily_stays_within_a_fixed_peak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A tenth of the real scale, so the test runs in seconds under tracemalloc:
    # twenty 100,000-character documents against a 200,000-character budget.
    monkeypatch.setattr(synthesise, "_BASIS_CACHE_CHARS", 200_000)
    segments = _segments(20, 100_000)
    bases = synthesise._LazyBases(segments)
    tracemalloc.start()
    try:
        for key in segments:
            assert bases.get(key) is not None
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    # The cache keeps about two documents of built bases at about ten bytes a
    # character, plus one build in progress: about 5 MiB. All twenty held as
    # the step did before, with the old list tables: about 150 MiB.
    assert peak < 8 * 1024 * 1024
