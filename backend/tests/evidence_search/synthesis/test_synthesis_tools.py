"""Pure tests for the task-013 synthesis tool and loop layer."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, replace
from typing import Any, Literal

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core.embeddings import (
    EMBEDDING_DIMENSIONS,
    EMBEDDING_PROFILE,
    UNIT_CHAR_BUDGET,
    UNIT_POLICY,
)
from policy_atlas.core.hashing import content_hash
from policy_atlas.core.schema import chunk as chunk_table
from policy_atlas.core.schema import chunk_embedding, source_snapshot, task_source_snapshot
from policy_atlas.core.tokens import word_tokens
from policy_atlas.core.usage import TokenUsage, UsageResult, add_token_usage
from policy_atlas.evidence_search.extract.iof_records import PROFILE_ID as IOF_PROFILE_ID
from policy_atlas.evidence_search.synthesis import synthesis_tools
from policy_atlas.evidence_search.synthesis.section_prompt import SectionProseWire
from policy_atlas.evidence_search.synthesis.synthesis_tools import (
    BOOST_CLAMP_MAX,
    BOOST_CLAMP_MIN,
    CANDIDATE_POOL_PER_LEG,
    OVERSIZED_CHUNK_WINDOW_MARGIN_CHARS,
    READ_CALLS_PER_TURN_CAP,
    SECTION_TURN_CAP,
    SYNTH_CHUNK_TOP_K,
    ChunkRetriever,
    ChunkSearchResult,
    PassThroughChunkReranker,
    RetrievalScope,
    SynthesisDirective,
    SynthesisDirectiveError,
    ToolExchange,
    ToolValidationError,
    _group_member_ids,
    build_retrieval_scope,
    build_section_tools,
    gathered_ids,
    make_lookup_reader,
    parse_synthesis_directive,
    run_section_loop,
)
from tests.helpers import (
    EVIDENCE_TYPE,
    now,
    seed_scope,
    seed_screening_result,
    seed_select_doc,
    seed_source,
    seed_task_and_run,
)


def _vector(first: float = 0.0, second: float = 0.0) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[0] = first
    vector[1] = second
    return vector


class FakeEmbedder:
    mode = "stub"

    def __init__(self, vectors: dict[str, list[float]] | None = None) -> None:
        self.vectors = vectors or {}
        self.calls: list[list[str]] = []
        self.kinds: list[str] = []

    def embed_texts(
        self, texts: list[str], *, kind: Literal["document", "query"] = "document"
    ) -> list[list[float]]:
        self.calls.append(texts)
        self.kinds.append(kind)
        return [self.vectors.get(text, _vector(1.0)) for text in texts]


class ReverseReranker:
    mode = "reverse"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def rerank(
        self, *, query: str, candidates: list[ChunkSearchResult]
    ) -> list[ChunkSearchResult]:
        self.calls.append({"query": query, "candidate_count": len(candidates)})
        return list(reversed(candidates))


class ScriptedBackend:
    mode = "stub"

    def __init__(self, turns: list[dict[str, Any]]) -> None:
        self.turns = turns
        self.calls: list[dict[str, Any]] = []

    def section_turn(
        self,
        seed: dict[str, Any],
        transcript: list[dict[str, Any]],
        *,
        force_emit: bool,
    ) -> UsageResult[dict[str, Any]]:
        self.calls.append({
            "seed": seed,
            "transcript_len": len(transcript),
            "force_emit": force_emit,
        })
        index = len(self.calls) - 1
        if index >= len(self.turns):
            return {"tool_calls": [], "claims": SectionProseWire(prose="", claims=[])}, None
        return self.turns[index], None


def _claims(text: str = "x") -> SectionProseWire:
    return SectionProseWire.model_validate(
        {"prose": text, "claims": [{"claim_type": "reasoning", "text": text}]}
    )


@dataclass(frozen=True)
class _SeededScope:
    """A retrieval scope written to the test database, with readable names.

    Attributes:
        scope: The scope the retriever searches.
        ids: Database id string per record name (documents, chunks).
        names: Record name per database id string.
    """

    scope: RetrievalScope
    ids: dict[str, str]
    names: dict[str, str]

    def name_list(self, results: Sequence[Mapping[str, Any]]) -> list[str]:
        """Return the record names of ``results``' chunk ids, in order."""
        return [self.names[str(result["chunk_record_id"])] for result in results]


def _ordered_ids(kind: int, names: Sequence[str]) -> dict[str, str]:
    """Give each name a uuid whose text sorts like the names; a uuid name stays."""
    ids: dict[str, str] = {}
    for index, name in enumerate(sorted(names)):
        try:
            ids[name] = str(uuid.UUID(name))
        except ValueError:
            ids[name] = str(uuid.UUID(int=(kind << 64) | (index + 1)))
    return ids


def _scope(
    conn: Connection,
    docs: dict[str, dict[str, Any]],
    chunks: dict[str, dict[str, Any]],
    units: list[dict[str, Any]],
) -> _SeededScope:
    """Write chunks and units to the database and build a scope over them.

    The document records stay in memory exactly as given (the prior and the
    filters read them), keyed by id; each document gets one snapshot holding its
    chunks. A unit's words come from its ``text`` and its offsets default to the
    whole chunk. Ids keep the names' sort order, so tie-breaks read naturally.
    """
    doc_ids = _ordered_ids(1, list(docs))
    chunk_ids = _ordered_ids(2, list(chunks))
    unit_ids = _ordered_ids(3, [str(unit["unit_id"]) for unit in units])
    snapshot_by_doc = {name: uuid.uuid4() for name in docs}
    for name, snapshot_id in snapshot_by_doc.items():
        conn.execute(source_snapshot.insert().values(
            source_snapshot_id=snapshot_id,
            content_hash=f"test-{snapshot_id}",
            text_basis="full_text",
            source_locator=f"test://{name}",
            metadata={},
            created_at=now(),
        ))
    for name, record in chunks.items():
        conn.execute(chunk_table.insert().values(
            chunk_id=uuid.UUID(chunk_ids[name]),
            source_snapshot_id=snapshot_by_doc[record["tss_id"]],
            sequence=record["sequence"],
            content=record["content"],
            content_hash=content_hash(record["content"]),
            locator={},
            segmentation_policy=record.get("segmentation_policy", "manual_v1"),
            created_at=now(),
        ))
    unit_index: dict[str, int] = {}
    for unit in units:
        content = chunks[unit["chunk_id"]]["content"]
        index = unit_index.get(unit["chunk_id"], 0)
        unit_index[unit["chunk_id"]] = index + 1
        conn.execute(chunk_embedding.insert().values(
            chunk_embedding_id=uuid.UUID(unit_ids[str(unit["unit_id"])]),
            chunk_id=uuid.UUID(chunk_ids[unit["chunk_id"]]),
            embedding_profile=EMBEDDING_PROFILE,
            unit_policy=UNIT_POLICY,
            unit_index=index,
            unit_locator={"start": unit.get("start", 0), "end": unit.get("end", len(content))},
            embedding=unit["vector"],
            tokens=sorted(word_tokens(unit["text"])),
            created_at=now(),
        ))
    chunk_basis = {
        record["tss_id"]: record.get("text_basis", "full_text") for record in chunks.values()
    }
    scope = RetrievalScope(
        docs={doc_ids[name]: dict(record) for name, record in docs.items()},
        snapshot_by_tss={doc_ids[name]: snapshot_by_doc[name] for name in docs},
        chunk_text_basis_by_tss={
            doc_ids[name]: chunk_basis.get(name, "full_text") for name in docs
        },
        connect=lambda: nullcontext(conn),
        unit_count=len(units),
    )
    ids = {**doc_ids, **chunk_ids}
    return _SeededScope(scope=scope, ids=ids, names={v: k for k, v in ids.items()})


def _one_chunk_scope(
    conn: Connection, *, selected_a: bool = False, selected_b: bool = False
) -> _SeededScope:
    return _scope(conn, *_one_chunk_records(selected_a=selected_a, selected_b=selected_b))


def _one_chunk_records(
    *, selected_a: bool = False, selected_b: bool = False
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    docs = {
        "doc-a": {
            "title": "A",
            "origin": "uploaded",
            "primary_evidence_type": "rct",
            "text_basis": "full_text",
            "appraisal_tier": "3",
            "tags": ["housing"],
            "selected": selected_a,
        },
        "doc-b": {
            "title": "B",
            "origin": "acquired",
            "primary_evidence_type": "review",
            "text_basis": "full_text",
            "appraisal_tier": "5",
            "tags": ["health"],
            "selected": selected_b,
        },
    }
    chunks = {
        "chunk-a": {
            "content": "alpha policy evidence",
            "sequence": 1,
            "tss_id": "doc-a",
            "segmentation_policy": "manual_v1",
            "text_basis": "full_text",
        },
        "chunk-b": {
            "content": "beta policy evidence",
            "sequence": 1,
            "tss_id": "doc-b",
            "segmentation_policy": "manual_v1",
            "text_basis": "abstract_only",
        },
    }
    units = [
        {
            "unit_id": "unit-a",
            "chunk_id": "chunk-a",
            "tss_id": "doc-a",
            "vector": _vector(1.0),
            "text": "alpha policy evidence",
        },
        {
            "unit_id": "unit-b",
            "chunk_id": "chunk-b",
            "tss_id": "doc-b",
            "vector": _vector(0.1),
            "text": "beta policy evidence",
        },
    ]
    return docs, chunks, units


def test_parse_synthesis_directive_default_absent() -> None:
    assert parse_synthesis_directive({}, grouping_group_ids=None) == SynthesisDirective()


@pytest.mark.parametrize("context", [{"synthesis": []}, {"synthesis": {"bad": 1}}])
def test_parse_synthesis_directive_rejects_non_object_and_unknown_key(
    context: dict[str, Any],
) -> None:
    with pytest.raises(SynthesisDirectiveError):
        parse_synthesis_directive(context, grouping_group_ids=None)


def test_parse_synthesis_directive_rejects_bad_sections() -> None:
    with pytest.raises(SynthesisDirectiveError, match="forbidden"):
        parse_synthesis_directive(
            {"synthesis": {"sections": [{"title": "Overview", "focus": "x"}]}},
            grouping_group_ids=None,
        )
    with pytest.raises(SynthesisDirectiveError, match="control"):
        parse_synthesis_directive(
            {"synthesis": {"sections": [{"title": "Housing\n", "focus": "x"}]}},
            grouping_group_ids=None,
        )
    with pytest.raises(SynthesisDirectiveError, match="require grouping"):
        parse_synthesis_directive(
            {
                "synthesis": {
                    "sections": [
                        {
                            "title": "Housing",
                            "focus": "x",
                            "group_ids": ["intervention:g01"],
                        }
                    ]
                }
            },
            grouping_group_ids=None,
        )
    with pytest.raises(SynthesisDirectiveError, match="<facet>:gNN"):
        parse_synthesis_directive(
            {
                "synthesis": {
                    "sections": [{"title": "Housing", "focus": "x", "group_ids": ["g1"]}]
                }
            },
            grouping_group_ids={"intervention:g01"},
        )
    with pytest.raises(SynthesisDirectiveError, match="unknown"):
        parse_synthesis_directive(
            {
                "synthesis": {
                    "sections": [
                        {"title": "Housing", "focus": "x", "group_ids": ["outcome:g02"]}
                    ]
                }
            },
            grouping_group_ids={"intervention:g01"},
        )


def test_parse_synthesis_directive_valid_sections_and_boosts_clamp() -> None:
    directive = parse_synthesis_directive(
        {
            "synthesis": {
                "sections": [
                    {
                        "title": "Rough sleeping",
                        "focus": "interventions",
                        "group_ids": ["intervention:g01"],
                    }
                ],
                "retrieval_boosts": {
                    "columns": {"origin": {"uploaded": 100}},
                    "tags": {"housing": 0.001},
                    "appraisal_tier": {"5": 2},
                },
            }
        },
        grouping_group_ids={"intervention:g01"},
    )
    assert directive.sections == [
        {
            "title": "Rough sleeping",
            "focus": "interventions",
            "group_ids": ["intervention:g01"],
        }
    ]
    assert directive.column_boosts == {"origin": {"uploaded": BOOST_CLAMP_MAX}}
    assert directive.tag_boosts == {"housing": BOOST_CLAMP_MIN}
    assert directive.appraisal_tier_boosts == {"5": 2.0}


def test_query_findings_group_id_requires_qualified_form_in_tool_loop() -> None:
    class Backend:
        def section_turn(
            self, seed: dict[str, Any], transcript: list[ToolExchange], *, force_emit: bool
        ) -> UsageResult[dict[str, Any]]:
            del seed, force_emit
            if transcript:
                return {"tool_calls": [], "claims": SectionProseWire(prose="", claims=[])}, None
            return {
                "tool_calls": [
                    {"tool": "query_findings", "arguments": {"group_id": "g01"}}
                ],
                "claims": None,
            }, None

    result = run_section_loop(
        Backend(),
        seed={},
        tools=build_section_tools(
            retriever=None,
            findings_reader=lambda _args: {"iof_findings": []},
            lookup_reader=lambda _args: {},
        ),
    )

    assert result["transcript"][0]["result"] == {
        "error": "group_id must use expected form <facet>:gNN"
    }
    assert result["rejected_tool_calls"] == 1


def test_run_section_loop_batches_a_turns_uncached_query_embeddings(
    conn: Connection,
) -> None:
    """022 rider 16: N distinct search_chunks queries requested in one turn
    embed in ONE backend call, not N sequential single-text calls."""
    embedder = FakeEmbedder({"alpha": _vector(1.0), "beta": _vector(0.1)})
    seeded = _one_chunk_scope(conn)
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=embedder,
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )

    class _TwoQueryTurnBackend:
        def section_turn(
            self, seed: dict[str, Any], transcript: list[ToolExchange], *, force_emit: bool
        ) -> UsageResult[dict[str, Any]]:
            del seed, force_emit
            if transcript:
                return {"tool_calls": [], "claims": SectionProseWire(prose="", claims=[])}, None
            return {
                "tool_calls": [
                    {"tool": "search_chunks", "arguments": {"query": "alpha"}},
                    {"tool": "search_chunks", "arguments": {"query": "beta"}},
                    # A repeated query within the same turn must not double-embed.
                    {"tool": "search_chunks", "arguments": {"query": "alpha"}},
                ],
                "claims": None,
            }, None

    tools = build_section_tools(
        retriever=retriever,
        findings_reader=None,
        lookup_reader=lambda _args: {},
    )
    result = run_section_loop(
        _TwoQueryTurnBackend(), seed={}, tools=tools, retriever=retriever
    )

    assert len(embedder.calls) == 1
    assert sorted(embedder.calls[0]) == ["alpha", "beta"]
    assert embedder.kinds == ["query"]  # Cohere embeds queries and documents differently
    # Retrieval stays correct/deterministic per query vector after batching.
    exchanges = result["transcript"]
    alpha_chunks = {
        chunk["chunk_record_id"]
        for exchange in exchanges
        if exchange["arguments"].get("query") == "alpha"
        for chunk in exchange["result"]["chunks"]
    }
    assert seeded.ids["chunk-a"] in alpha_chunks


def test_query_findings_group_member_map_rejects_legacy_group_ids() -> None:
    assert _group_member_ids(
        [{"group_id": "intervention:g01", "member_finding_ids": ["f1"]}]
    ) == {"intervention:g01": {"f1"}}

    with pytest.raises(ToolValidationError, match="<facet>:gNN"):
        _group_member_ids([{"label": "Legacy label", "member_finding_ids": ["f1"]}])


def test_parse_synthesis_directive_rejects_bad_boosts() -> None:
    with pytest.raises(SynthesisDirectiveError, match="unknown column"):
        parse_synthesis_directive(
            {"synthesis": {"retrieval_boosts": {"columns": {"year": {"2024": 2}}}}},
            grouping_group_ids=None,
        )
    with pytest.raises(SynthesisDirectiveError, match="number"):
        parse_synthesis_directive(
            {"synthesis": {"retrieval_boosts": {"tags": {"housing": "more"}}}},
            grouping_group_ids=None,
        )


def test_parse_synthesis_directive_screen_confidence_defaults_and_bounds() -> None:
    directive = parse_synthesis_directive(
        {"synthesis": {"retrieval_boosts": {"screen_confidence": {}}}},
        grouping_group_ids=None,
    )
    assert directive.screen_confidence.lo == 1.0
    assert directive.screen_confidence.hi == 2.0

    directive = parse_synthesis_directive(
        {
            "synthesis": {
                "retrieval_boosts": {"screen_confidence": {"lo": 0.5, "hi": 4.0}}
            }
        },
        grouping_group_ids=None,
    )
    assert directive.screen_confidence.lo == 0.5
    assert directive.screen_confidence.hi == 4.0

    for boost in (
        {"lo": 0.49, "hi": 2.0},
        {"lo": 2.0, "hi": 1.0},
        {"lo": 1.0, "hi": 4.01},
        {"lo": True, "hi": 2.0},
    ):
        with pytest.raises(SynthesisDirectiveError, match="screen_confidence"):
            parse_synthesis_directive(
                {"synthesis": {"retrieval_boosts": {"screen_confidence": boost}}},
                grouping_group_ids=None,
            )


def test_retriever_ranking_is_deterministic_and_lexical_match_is_reachable(
    conn: Connection,
) -> None:
    seeded = _scope(
        conn,
        docs={
            "doc-a": {
                "title": "A",
                "origin": "uploaded",
                "primary_evidence_type": None,
                "text_basis": "full_text",
                "appraisal_tier": None,
                "tags": [],
                "selected": False,
            }
        },
        chunks={
            "chunk-a": {
                "content": "needle words",
                "sequence": 1,
                "tss_id": "doc-a",
                "segmentation_policy": "manual_v1",
                "text_basis": "full_text",
            }
        },
        units=[
            {
                "unit_id": "unit-a",
                "chunk_id": "chunk-a",
                "tss_id": "doc-a",
                "vector": _vector(0.0),
                "text": "needle words",
            }
        ],
    )
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"needle": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )
    first = retriever.search("needle")
    second = retriever.search("needle")
    assert first == second
    assert seeded.name_list(first) == ["chunk-a"]


def test_retriever_selection_prior_reorders_without_excluding_unselected(
    conn: Connection,
) -> None:
    seeded = _one_chunk_scope(conn, selected_b=True)
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )
    results = retriever.search("policy")
    assert seeded.name_list(results) == ["chunk-b", "chunk-a"]
    assert {chunk["origin"] for chunk in results} == {"selected", "unselected_screened"}
    assert retriever.provenance()["selection_prior"] == 2.0


def test_shared_snapshot_is_searched_under_the_selected_document(conn: Connection) -> None:
    """task 057 review (Codex 4): two scope documents share one snapshot; the
    unselected one has the smaller id, yet the selected one carries the hit."""
    seeded = _one_chunk_scope(conn, selected_b=True)
    doc_a, doc_b = seeded.ids["doc-a"], seeded.ids["doc-b"]
    assert doc_a < doc_b
    snapshots = dict(seeded.scope.snapshot_by_tss)
    snapshots[doc_b] = snapshots[doc_a]  # doc-b now holds doc-a's text
    retriever = ChunkRetriever(
        replace(seeded.scope, snapshot_by_tss=snapshots),
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )
    results = retriever.search("policy")
    assert [(seeded.names[r["chunk_record_id"]], r["tss_id"]) for r in results] == [
        ("chunk-a", doc_b)
    ]
    assert results[0]["origin"] == "selected"


def test_retriever_search_results_expose_chunk_text_basis_values(conn: Connection) -> None:
    seeded = _one_chunk_scope(conn)
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )

    results = retriever.search("policy")

    assert {seeded.names[chunk["chunk_record_id"]]: chunk["text_basis"] for chunk in results} == {
        "chunk-a": "full_text",
        "chunk-b": "abstract_only",
    }


def test_retriever_directive_boosts_reweight_but_do_not_surface_zero_relevance(
    conn: Connection,
) -> None:
    docs, chunks, units = _one_chunk_records()
    docs["doc-c"] = {
        "title": "C",
        "origin": "acquired",
        "primary_evidence_type": "review",
        "text_basis": "full_text",
        "appraisal_tier": "5",
        "tags": ["boosted"],
        "selected": False,
    }
    chunks["chunk-c"] = {
        "content": "irrelevant text",
        "sequence": 1,
        "tss_id": "doc-c",
        "segmentation_policy": "manual_v1",
        "text_basis": "full_text",
    }
    units.append({
        "unit_id": "unit-c",
        "chunk_id": "chunk-c",
        "tss_id": "doc-c",
        "vector": _vector(0.0),
        "text": "irrelevant text",
    })
    directive = SynthesisDirective(
        column_boosts={"origin": {"acquired": 10.0}},
        tag_boosts={"boosted": 10.0, "missing": 2.0},
    )
    seeded = _scope(conn, docs, chunks, units)
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=directive,
        reranker=PassThroughChunkReranker(),
    )
    results = retriever.search("policy")
    ids = seeded.name_list(results)
    assert ids[0] == "chunk-b"
    assert "chunk-c" not in ids
    assert retriever.provenance()["unmatched_boosts"] == {"tags": ["missing"]}


def test_retriever_screen_confidence_multiplier_defaults_missing_and_suppresses(
    conn: Connection,
) -> None:
    directive = parse_synthesis_directive(
        {
            "synthesis": {
                "retrieval_boosts": {"screen_confidence": {"lo": 2.0, "hi": 4.0}}
            }
        },
        grouping_group_ids=None,
    )
    seeded = _scope(
        conn,
        docs={
            "doc-conf": {
                "title": "Confident",
                "origin": "uploaded",
                "primary_evidence_type": None,
                "text_basis": "full_text",
                "appraisal_tier": None,
                "tags": [],
                "selected": False,
                "screen_confidence": 0.25,
            },
            "doc-missing": {
                "title": "Missing",
                "origin": "uploaded",
                "primary_evidence_type": None,
                "text_basis": "full_text",
                "appraisal_tier": None,
                "tags": [],
                "selected": False,
            },
        },
        chunks={
            "chunk-conf": {
                "content": "policy confidence evidence",
                "sequence": 1,
                "tss_id": "doc-conf",
                "segmentation_policy": "manual_v1",
                "text_basis": "full_text",
            },
            "chunk-missing": {
                "content": "policy missing evidence",
                "sequence": 2,
                "tss_id": "doc-missing",
                "segmentation_policy": "manual_v1",
                "text_basis": "full_text",
            },
        },
        units=[
            {
                "unit_id": "unit-conf",
                "chunk_id": "chunk-conf",
                "tss_id": "doc-conf",
                "vector": _vector(1.0),
                "text": "policy confidence evidence",
            },
            {
                "unit_id": "unit-missing",
                "chunk_id": "chunk-missing",
                "tss_id": "doc-missing",
                "vector": _vector(1.0),
                "text": "policy missing evidence",
            },
        ],
    )
    scope = seeded.scope
    retriever = ChunkRetriever(
        scope,
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=directive,
        reranker=PassThroughChunkReranker(),
    )
    retriever.search("policy")
    factors = retriever.provenance()["soft_prior_factors"]
    assert factors[seeded.ids["chunk-conf"]]["screen_confidence"] == 2.5
    assert factors[seeded.ids["chunk-conf"]]["executed_multiplier"] == 2.5
    assert factors[seeded.ids["chunk-missing"]]["screen_confidence"] == 1.0
    assert factors[seeded.ids["chunk-missing"]]["executed_multiplier"] == 1.0

    suppressed = ChunkRetriever(
        scope,
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=directive,
        reranker=PassThroughChunkReranker(),
        selection_reference_resolved=True,
    )
    suppressed.search("policy")
    suppressed_provenance = suppressed.provenance()
    assert suppressed_provenance["confidence_suppressed"] is True
    assert (
        suppressed_provenance["soft_prior_factors"][seeded.ids["chunk-conf"]][
            "screen_confidence"
        ]
        == 1.0
    )
    assert (
        suppressed_provenance["soft_prior_factors"][seeded.ids["chunk-conf"]][
            "confidence_suppressed"
        ]
        is True
    )


def test_retriever_soft_prior_product_clamps_and_records_raw_factors(
    conn: Connection,
) -> None:
    seeded = _scope(
        conn,
        docs={
            "doc-high": {
                "title": "High",
                "origin": "uploaded",
                "primary_evidence_type": None,
                "text_basis": "full_text",
                "appraisal_tier": "5",
                "tags": ["housing"],
                "selected": True,
                "screen_confidence": 1.0,
            },
            "doc-low": {
                "title": "Low",
                "origin": "acquired",
                "primary_evidence_type": None,
                "text_basis": "full_text",
                "appraisal_tier": "1",
                "tags": ["health"],
                "selected": False,
                "screen_confidence": 0.0,
            },
        },
        chunks={
            "chunk-high": {
                "content": "policy high evidence",
                "sequence": 1,
                "tss_id": "doc-high",
                "segmentation_policy": "manual_v1",
                "text_basis": "full_text",
            },
            "chunk-low": {
                "content": "policy low evidence",
                "sequence": 2,
                "tss_id": "doc-low",
                "segmentation_policy": "manual_v1",
                "text_basis": "full_text",
            },
        },
        units=[
            {
                "unit_id": "unit-high",
                "chunk_id": "chunk-high",
                "tss_id": "doc-high",
                "vector": _vector(1.0),
                "text": "policy high evidence",
            },
            {
                "unit_id": "unit-low",
                "chunk_id": "chunk-low",
                "tss_id": "doc-low",
                "vector": _vector(1.0),
                "text": "policy low evidence",
            },
        ],
    )
    directive = SynthesisDirective(
        column_boosts={"origin": {"uploaded": 10.0, "acquired": 0.1}},
        tag_boosts={"housing": 10.0, "health": 0.1},
        appraisal_tier_boosts={"5": 10.0, "1": 0.1},
    )
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=directive,
        reranker=PassThroughChunkReranker(),
    )
    retriever.search("policy")
    factors = {
        seeded.names[chunk_id]: value
        for chunk_id, value in retriever.provenance()["soft_prior_factors"].items()
    }

    assert factors["chunk-high"]["selection"] == 2.0
    assert factors["chunk-high"]["columns"] == {"origin": {"uploaded": 10.0}}
    assert factors["chunk-high"]["tags"] == {"housing": 10.0}
    assert factors["chunk-high"]["appraisal_tier"] == 10.0
    assert factors["chunk-high"]["screen_confidence"] == 2.0
    assert factors["chunk-high"]["raw_multiplier"] == 4000.0
    assert factors["chunk-high"]["executed_multiplier"] == BOOST_CLAMP_MAX

    assert factors["chunk-low"]["raw_multiplier"] == pytest.approx(0.001)
    assert factors["chunk-low"]["executed_multiplier"] == BOOST_CLAMP_MIN


def test_retriever_reranker_invoked_and_top_k_cap_enforced(conn: Connection) -> None:
    docs: dict[str, dict[str, Any]] = {}
    chunks: dict[str, dict[str, Any]] = {}
    units: list[dict[str, Any]] = []
    for index in range(SYNTH_CHUNK_TOP_K + 3):
        doc_id = f"doc-{index:02d}"
        chunk_id = f"chunk-{index:02d}"
        docs[doc_id] = {
            "title": f"Doc {index}",
            "origin": "uploaded",
            "primary_evidence_type": None,
            "text_basis": "full_text",
            "appraisal_tier": None,
            "tags": [],
            "selected": False,
        }
        chunks[chunk_id] = {
            "content": f"policy evidence {index}",
            "sequence": index,
            "tss_id": doc_id,
            "segmentation_policy": "manual_v1",
            "text_basis": "full_text",
        }
        units.append({
            "unit_id": f"unit-{index:02d}",
            "chunk_id": chunk_id,
            "tss_id": doc_id,
            # Cosine falls as the index rises, so chunk-10 ranks last.
            "vector": _vector(1.0, index / 100),
            "text": f"policy evidence {index}",
        })
    reranker = ReverseReranker()
    seeded = _scope(conn, docs, chunks, units)
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=reranker,
    )
    results = retriever.search("policy")
    assert reranker.calls == [{"query": "policy", "candidate_count": SYNTH_CHUNK_TOP_K + 3}]
    assert len(results) == SYNTH_CHUNK_TOP_K
    assert seeded.name_list(results)[0] == "chunk-10"


def test_retriever_tie_breaks_by_unit_and_chunk_id(conn: Connection) -> None:
    docs: dict[str, dict[str, Any]] = {
        "doc-a": {
            "title": "A",
            "origin": "uploaded",
            "primary_evidence_type": None,
            "text_basis": "full_text",
            "appraisal_tier": None,
            "tags": [],
            "selected": False,
        },
        "doc-b": {
            "title": "B",
            "origin": "uploaded",
            "primary_evidence_type": None,
            "text_basis": "full_text",
            "appraisal_tier": None,
            "tags": [],
            "selected": False,
        },
    }
    chunks: dict[str, dict[str, Any]] = {
        "a": {
            "content": "same",
            "sequence": 1,
            "tss_id": "doc-a",
            "segmentation_policy": "manual_v1",
            "text_basis": "full_text",
        },
        "b": {
            "content": "same",
            "sequence": 1,
            "tss_id": "doc-b",
            "segmentation_policy": "manual_v1",
            "text_basis": "full_text",
        },
    }
    units: list[dict[str, Any]] = [
        {
            "unit_id": "2",
            "chunk_id": "b",
            "tss_id": "doc-b",
            "vector": _vector(1.0),
            "text": "same",
        },
        {
            "unit_id": "1",
            "chunk_id": "a",
            "tss_id": "doc-a",
            "vector": _vector(1.0),
            "text": "same",
        },
    ]
    seeded = _scope(conn, docs, chunks, units)
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"same": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )
    assert seeded.name_list(retriever.search("same")) == ["a", "b"]


def test_build_section_tools_substrate_availability_and_argument_validation() -> None:
    calls = {"lookup": 0}

    def lookup_reader(arguments: dict[str, Any]) -> dict[str, Any]:
        calls["lookup"] += 1
        return {"kind": arguments["kind"], "result": {}}

    tools = build_section_tools(
        retriever=None,
        findings_reader=None,
        lookup_reader=lookup_reader,
    )
    assert set(tools) == {"lookup"}
    assert tools["lookup"]({"kind": "coverage_records"}) == {
        "kind": "coverage_records",
        "result": {},
    }
    with pytest.raises(ToolValidationError):
        tools["lookup"]({"kind": "coverage_records", "extra": True})


def test_search_chunks_char_budget_charges_only_new_content_and_repeats_stay_citable(
    conn: Connection,
) -> None:
    seeded = _one_chunk_scope(conn)
    a_id, b_id = seeded.ids["chunk-a"], seeded.ids["chunk-b"]
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )
    tools = build_section_tools(
        retriever=retriever,
        findings_reader=lambda _args: {"findings": []},
        lookup_reader=lambda args: {"kind": args["kind"], "result": {}},
        char_budget=len("alpha policy evidence"),
    )
    first = tools["search_chunks"]({"query": "policy"})
    # chunk-a fits the budget; chunk-b exceeds the remainder and leaves an
    # honest skip marker (review-stack fix, 022 step 7).
    assert seeded.name_list(first["chunks"]) == ["chunk-a", "chunk-b"]
    assert first["chunks"][0]["text_basis"] == "full_text"
    assert first["chunks"][1] == {
        "id": b_id,
        "chunk_record_id": b_id,
        "skipped_over_budget": True,
    }
    assert first["truncated"] is True
    second = tools["search_chunks"]({"query": "policy"})
    # Contract 022 item 12: repeated records are reference-only and charge no
    # additional content budget while still conferring citation eligibility.
    # The budget-skipped chunk-b was never returned, so it repeats its skip
    # marker rather than an already_returned reference.
    assert second["chunks"] == [
        {"id": a_id, "chunk_record_id": a_id, "already_returned": True},
        {"id": b_id, "chunk_record_id": b_id, "skipped_over_budget": True},
    ]
    assert second["truncated"] is True
    assert gathered_ids([
        {"tool": "search_chunks", "arguments": {}, "result": second},
    ]) == {"chunk_ids": {a_id}, "finding_ids": set()}


def test_section_tools_deduplicate_findings_and_lookup_records() -> None:
    finding = {
        "kind": "iof",
        "finding_id": "finding-1",
        "document_title": "Doc",
        "intervention": "Coaching",
    }
    tools = build_section_tools(
        retriever=None,
        findings_reader=lambda _args: {"iof_findings": [finding], "iof_truncated": False},
        lookup_reader=lambda args: {
            "kind": args["kind"],
            "result": [
                {
                    "search_coverage_record_id": "coverage-1",
                    "stop_condition": "saturated",
                }
            ],
        },
    )

    first_findings = tools["query_findings"]({"kinds": ["iof"]})
    second_findings = tools["query_findings"]({"kinds": ["iof"]})
    assert first_findings["iof_findings"] == [finding]
    assert second_findings["iof_findings"] == [
        {
            "id": "finding-1",
            "finding_id": "finding-1",
            "kind": "iof",
            "already_returned": True,
        }
    ]
    assert gathered_ids([
        {"tool": "query_findings", "arguments": {}, "result": second_findings}
    ]) == {"chunk_ids": set(), "finding_ids": {"finding-1"}}

    first_lookup = tools["lookup"]({"kind": "coverage_records"})
    second_lookup = tools["lookup"]({"kind": "coverage_records"})
    assert first_lookup["result"][0]["search_coverage_record_id"] == "coverage-1"
    assert second_lookup["already_returned"] is True
    assert second_lookup["kind"] == "coverage_records"
    assert second_lookup["id"].startswith("lookup:")


def test_search_chunks_budget_skip_and_continue_returns_later_smaller_candidate(
    conn: Connection,
) -> None:
    doc_big = str(uuid.uuid4())
    doc_small = str(uuid.uuid4())
    seeded = _scope(
        conn,
        docs={
            doc_big: {
                "title": "Big",
                "origin": "uploaded",
                "primary_evidence_type": None,
                "text_basis": "full_text",
                "appraisal_tier": None,
                "tags": [],
                "selected": False,
            },
            doc_small: {
                "title": "Small",
                "origin": "uploaded",
                "primary_evidence_type": None,
                "text_basis": "full_text",
                "appraisal_tier": None,
                "tags": [],
                "selected": False,
            },
        },
        chunks={
            "chunk-big": {
                "content": "policy " + ("x" * 40),
                "sequence": 1,
                "tss_id": doc_big,
                "segmentation_policy": "manual_v1",
                "text_basis": "full_text",
            },
            "chunk-small": {
                "content": "tiny",
                "sequence": 2,
                "tss_id": doc_small,
                "segmentation_policy": "manual_v1",
                "text_basis": "full_text",
            },
        },
        units=[
            {
                "unit_id": "unit-big",
                "chunk_id": "chunk-big",
                "tss_id": doc_big,
                "vector": _vector(2.0),
                "text": "policy big",
            },
            {
                "unit_id": "unit-small",
                "chunk_id": "chunk-small",
                "tss_id": doc_small,
                "vector": _vector(1.0),
                "text": "policy tiny",
            },
        ],
    )
    big_id, small_id = seeded.ids["chunk-big"], seeded.ids["chunk-small"]
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )
    tools = build_section_tools(
        retriever=retriever,
        findings_reader=None,
        lookup_reader=lambda args: {"kind": args["kind"], "result": {}},
        char_budget=len("tiny"),
    )

    result = tools["search_chunks"]({"query": "policy"})

    # The over-budget higher-ranked chunk leaves an honest skip marker (no
    # content, not citable); the later smaller candidate still lands.
    assert seeded.name_list(result["chunks"]) == ["chunk-big", "chunk-small"]
    skipped, kept = result["chunks"]
    assert skipped == {
        "id": big_id,
        "chunk_record_id": big_id,
        "skipped_over_budget": True,
    }
    assert "content" in kept
    assert result["truncated"] is True
    # A skip marker never marks the chunk as returned: it stays out of the
    # citation-eligible transcript record set.
    assert gathered_ids(
        [{"tool": "search_chunks", "arguments": {}, "result": result}]
    ) == {"chunk_ids": {small_id}, "finding_ids": set()}


def test_windowed_returns_only_for_oversized_chunks_and_use_retained_offsets(
    conn: Connection,
) -> None:
    normal_doc = str(uuid.uuid4())
    oversized_doc = str(uuid.uuid4())
    normal_content = "normal chunk content with policy signal"
    oversized_content = (
        "a" * 900
        + "matched oversized policy unit"
        + "b" * (UNIT_CHAR_BUDGET + 200)
    )
    match_start = oversized_content.index("matched")
    match_end = match_start + len("matched oversized policy unit")
    seeded = _scope(
        conn,
        docs={
            normal_doc: {
                "title": "Normal",
                "origin": "uploaded",
                "primary_evidence_type": None,
                "text_basis": "full_text",
                "appraisal_tier": None,
                "tags": [],
                "selected": False,
            },
            oversized_doc: {
                "title": "Oversized",
                "origin": "uploaded",
                "primary_evidence_type": None,
                "text_basis": "full_text",
                "appraisal_tier": None,
                "tags": [],
                "selected": False,
            },
        },
        chunks={
            "chunk-normal": {
                "content": normal_content,
                "sequence": 1,
                "tss_id": normal_doc,
                "segmentation_policy": "manual_v1",
                "text_basis": "full_text",
            },
            "chunk-oversized": {
                "content": oversized_content,
                "sequence": 2,
                "tss_id": oversized_doc,
                "segmentation_policy": "manual_v1",
                "text_basis": "full_text",
            },
        },
        units=[
            {
                "unit_id": "unit-normal",
                "chunk_id": "chunk-normal",
                "tss_id": normal_doc,
                "vector": _vector(1.0),
                "text": normal_content,
                "start": 5,
                "end": 15,
            },
            {
                "unit_id": "unit-oversized",
                "chunk_id": "chunk-oversized",
                "tss_id": oversized_doc,
                "vector": _vector(2.0),
                "text": oversized_content[match_start:match_end],
                "start": match_start,
                "end": match_end,
            },
        ],
    )
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder(
            {"normal": _vector(1.0), "oversized": _vector(2.0)}
        ),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )

    normal = next(
        chunk
        for chunk in retriever.search("normal")
        if chunk["chunk_record_id"] == seeded.ids["chunk-normal"]
    )
    assert normal["content"] == normal_content
    assert "window_start" not in normal
    oversized = retriever.search("oversized")[0]
    window_start = max(0, match_start - OVERSIZED_CHUNK_WINDOW_MARGIN_CHARS)
    window_end = min(
        len(oversized_content),
        match_end + OVERSIZED_CHUNK_WINDOW_MARGIN_CHARS,
    )
    assert oversized["chunk_record_id"] == seeded.ids["chunk-oversized"]
    assert oversized["content"] == oversized_content[window_start:window_end]
    assert oversized["content"] in oversized_content
    assert oversized["window_start"] == window_start
    assert oversized["window_end"] == window_end


def test_search_chunks_scope_filters_fail_closed_per_argument_and_combine(
    conn: Connection,
) -> None:
    doc_a = str(uuid.uuid4())
    doc_b = str(uuid.uuid4())
    seeded = _scope(
        conn,
        docs={
            doc_a: {
                "title": "A",
                "origin": "uploaded",
                "primary_evidence_type": EVIDENCE_TYPE,
                "text_basis": "full_text",
                "appraisal_tier": None,
                "tags": ["housing"],
                "selected": False,
            },
            doc_b: {
                "title": "B",
                "origin": "uploaded",
                "primary_evidence_type": "Observational Research Studies",
                "text_basis": "full_text",
                "appraisal_tier": None,
                "tags": ["health"],
                "selected": False,
            },
        },
        chunks={
            "chunk-a": {
                "content": "alpha policy evidence",
                "sequence": 1,
                "tss_id": doc_a,
                "segmentation_policy": "manual_v1",
                "text_basis": "full_text",
            },
            "chunk-b": {
                "content": "beta policy evidence",
                "sequence": 1,
                "tss_id": doc_b,
                "segmentation_policy": "manual_v1",
                "text_basis": "full_text",
            },
        },
        units=[
            {
                "unit_id": "unit-a",
                "chunk_id": "chunk-a",
                "tss_id": doc_a,
                "vector": _vector(1.0),
                "text": "alpha policy evidence",
            },
            {
                "unit_id": "unit-b",
                "chunk_id": "chunk-b",
                "tss_id": doc_b,
                "vector": _vector(2.0),
                "text": "beta policy evidence",
            },
        ],
    )
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )
    tools = build_section_tools(
        retriever=retriever,
        findings_reader=None,
        lookup_reader=lambda args: {"kind": args["kind"], "result": {}},
        group_doc_ids_by_group_id={"intervention:g01": {doc_a}},
    )

    with pytest.raises(ToolValidationError, match="doc_ids"):
        tools["search_chunks"]({"query": "policy", "doc_ids": ["not-a-uuid"]})
    with pytest.raises(ToolValidationError, match="doc_ids"):
        tools["search_chunks"]({"query": "policy", "doc_ids": [str(uuid.uuid4())]})
    with pytest.raises(ToolValidationError, match="group_ids"):
        tools["search_chunks"]({"query": "policy", "group_ids": ["intervention:g99"]})
    with pytest.raises(ToolValidationError, match="evidence_types"):
        tools["search_chunks"]({"query": "policy", "evidence_types": ["unknown"]})
    with pytest.raises(ToolValidationError, match="tags"):
        tools["search_chunks"]({"query": "policy", "tags": ["missing"]})

    result = tools["search_chunks"]({
        "query": "policy",
        "doc_ids": [doc_a],
        "group_ids": ["intervention:g01"],
        "evidence_types": [EVIDENCE_TYPE],
        "tags": ["housing"],
    })
    assert seeded.name_list(result["chunks"]) == ["chunk-a"]


def test_loop_runner_voluntary_emission_before_cap() -> None:
    backend = ScriptedBackend([{"tool_calls": [], "claims": _claims()}])
    result = run_section_loop(backend, seed={}, tools={})
    assert result["turns_used"] == 1
    assert result["claims"] == _claims()
    assert result["turn_cap_hit"] is False
    assert result["tool_call_counts"] == {}
    assert result["rejected_tool_calls"] == 0


def test_loop_runner_forces_emission_on_cap_and_limits_tool_turns() -> None:
    turns: list[dict[str, Any]] = [
        {"tool_calls": [{"tool": "ok", "arguments": {"i": index}}], "claims": None}
        for index in range(SECTION_TURN_CAP - 1)
    ]
    turns.append({"tool_calls": [], "claims": _claims("forced")})
    result = run_section_loop(
        ScriptedBackend(turns),
        seed={},
        tools={"ok": lambda args: {"ok": args["i"]}},
    )
    assert result["turns_used"] == SECTION_TURN_CAP
    assert result["turn_cap_hit"] is True
    assert len(result["transcript"]) == SECTION_TURN_CAP - 1
    assert result["tool_call_counts"] == {"ok": SECTION_TURN_CAP - 1}


def test_loop_runner_unknown_tool_rejected_and_not_executed() -> None:
    called = False

    def sentinel(_args: dict[str, Any]) -> dict[str, Any]:
        nonlocal called
        called = True
        return {}

    backend = ScriptedBackend([
        {"tool_calls": [{"tool": "missing", "arguments": {}}], "claims": None},
        {"tool_calls": [], "claims": _claims()},
    ])
    result = run_section_loop(backend, seed={}, tools={"known": sentinel})
    assert called is False
    assert result["rejected_tool_calls"] == 1
    assert result["transcript"][0]["result"] == {"error": "unknown tool 'missing'"}


def test_loop_runner_rejects_validation_errors() -> None:
    backend = ScriptedBackend([
        {"tool_calls": [{"tool": "bad", "arguments": {"x": 1}}], "claims": None},
        {"tool_calls": [], "claims": _claims()},
    ])

    def bad(_args: dict[str, Any]) -> dict[str, Any]:
        raise ToolValidationError("bad args")

    result = run_section_loop(backend, seed={}, tools={"bad": bad})
    assert result["rejected_tool_calls"] == 1
    assert result["tool_call_counts"] == {}
    assert result["transcript"][0]["result"] == {"error": "bad args"}


def test_loop_runner_caps_read_calls_per_turn() -> None:
    """Calls past READ_CALLS_PER_TURN_CAP in one turn are refused with an
    error result and counted rejected — the prompt's "up to 6" rule is
    code-enforced, so one degenerate turn cannot blow the retrieval envelope."""
    executed: list[int] = []

    def ok(args: dict[str, Any]) -> dict[str, Any]:
        executed.append(int(args["i"]))
        return {}

    overflow = READ_CALLS_PER_TURN_CAP + 3
    backend = ScriptedBackend([
        {
            "tool_calls": [
                {"tool": "ok", "arguments": {"i": i}} for i in range(overflow)
            ],
            "claims": None,
        },
        {"tool_calls": [], "claims": _claims()},
    ])
    result = run_section_loop(backend, seed={}, tools={"ok": ok})
    assert executed == list(range(READ_CALLS_PER_TURN_CAP))
    assert result["tool_call_counts"] == {"ok": READ_CALLS_PER_TURN_CAP}
    assert result["rejected_tool_calls"] == 3
    refused = result["transcript"][READ_CALLS_PER_TURN_CAP]["result"]
    assert "read batch limit" in refused["error"]


def test_loop_runner_executes_multiple_read_calls_in_one_turn() -> None:
    """A single turn may batch several independent read-tool calls (018 C2
    round 3 cost rider): all execute, in order, within the same turn."""
    backend = ScriptedBackend([
        {
            "tool_calls": [
                {"tool": "ok", "arguments": {"i": 0}},
                {"tool": "ok", "arguments": {"i": 1}},
                {"tool": "ok", "arguments": {"i": 2}},
            ],
            "claims": None,
        },
        {"tool_calls": [], "claims": _claims()},
    ])
    result = run_section_loop(
        backend, seed={}, tools={"ok": lambda args: {"ok": args["i"]}}
    )
    assert result["turns_used"] == 2
    assert len(result["transcript"]) == 3
    assert [entry["result"] for entry in result["transcript"]] == [
        {"ok": 0},
        {"ok": 1},
        {"ok": 2},
    ]
    assert result["tool_call_counts"] == {"ok": 3}
    assert result["rejected_tool_calls"] == 0


def test_loop_runner_one_valid_read_and_one_unknown_tool_in_same_turn() -> None:
    """A batched turn mixing a valid read with an unknown tool executes the
    valid call and rejects only the unknown one — the loop continues."""
    called: list[int] = []

    def known(args: dict[str, Any]) -> dict[str, Any]:
        called.append(args["i"])
        return {"ok": args["i"]}

    backend = ScriptedBackend([
        {
            "tool_calls": [
                {"tool": "known", "arguments": {"i": 0}},
                {"tool": "missing", "arguments": {}},
            ],
            "claims": None,
        },
        {"tool_calls": [], "claims": _claims()},
    ])
    result = run_section_loop(backend, seed={}, tools={"known": known})
    assert called == [0]
    assert result["rejected_tool_calls"] == 1
    assert result["tool_call_counts"] == {"known": 1}
    assert len(result["transcript"]) == 2
    assert result["transcript"][0]["result"] == {"ok": 0}
    assert result["transcript"][1]["result"] == {"error": "unknown tool 'missing'"}
    assert result["turns_used"] == 2


def test_loop_runner_rejects_tool_calls_on_forced_emit_turn() -> None:
    backend = ScriptedBackend([
        {"tool_calls": [{"tool": "ok", "arguments": {}}], "claims": None}
    ])
    with pytest.raises(RuntimeError, match="forced emit"):
        run_section_loop(
            backend,
            seed={},
            tools={"ok": lambda _args: {}},
            turn_cap=1,
        )


def test_loop_runner_rejects_empty_non_emitting_turn() -> None:
    backend = ScriptedBackend([{"tool_calls": [], "claims": None}])
    with pytest.raises(RuntimeError, match="no claims"):
        run_section_loop(backend, seed={}, tools={})


def test_loop_runner_exhaustion_is_honest(monkeypatch: pytest.MonkeyPatch) -> None:
    """The defensive exhaustion branch retains its historical error text."""
    monkeypatch.setattr(synthesis_tools, "range", lambda *_args: (), raising=False)
    with pytest.raises(RuntimeError, match="^section loop exhausted without emission$"):
        run_section_loop(ScriptedBackend([]), seed={}, tools={})


def test_gathered_ids_extracts_chunks_and_findings() -> None:
    transcript: list[ToolExchange] = [
        {
            "tool": "search_chunks",
            "arguments": {"query": "x"},
            "result": {"chunks": [{"chunk_record_id": "c1"}, {"chunk_record_id": "c2"}]},
        },
        {
            "tool": "query_findings",
            "arguments": {},
            "result": {
                "iof_findings": [{"finding_id": "f1"}],
                "icf_findings": [{"finding_id": "f2"}],
            },
        },
        {"tool": "lookup", "arguments": {"kind": "coverage_records"}, "result": {}},
    ]
    assert gathered_ids(transcript) == {
        "chunk_ids": {"c1", "c2"},
        "finding_ids": {"f1", "f2"},
    }


def test_retriever_candidate_pool_cap_prevents_boost_only_surface(conn: Connection) -> None:
    docs: dict[str, dict[str, Any]] = {}
    chunks: dict[str, dict[str, Any]] = {}
    units: list[dict[str, Any]] = []
    for index in range(CANDIDATE_POOL_PER_LEG + 1):
        doc_id = f"doc-{index:03d}"
        chunk_id = f"chunk-{index:03d}"
        docs[doc_id] = {
            "title": f"Doc {index}",
            "origin": "acquired" if index == CANDIDATE_POOL_PER_LEG else "uploaded",
            "primary_evidence_type": None,
            "text_basis": "full_text",
            "appraisal_tier": None,
            "tags": [],
            "selected": False,
        }
        chunks[chunk_id] = {
            "content": f"content {index}",
            "sequence": index,
            "tss_id": doc_id,
            "segmentation_policy": "manual_v1",
            "text_basis": "full_text",
        }
        units.append({
            "unit_id": f"unit-{index:03d}",
            "chunk_id": chunk_id,
            "tss_id": doc_id,
            "vector": _vector(1.0),
            "text": f"content {index}",
        })
    seeded = _scope(conn, docs, chunks, units)
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"content": _vector(1.0)}),
        directive=SynthesisDirective(column_boosts={"origin": {"acquired": 10.0}}),
        reranker=PassThroughChunkReranker(),
    )
    ids = seeded.name_list(retriever.search("content"))
    assert f"chunk-{CANDIDATE_POOL_PER_LEG:03d}" not in ids


def test_loop_runner_malformed_emission_consumes_turn_and_recovers() -> None:
    """A MalformedEmissionError is a turn-consuming error exchange (the model
    reads the bounded error as data and re-emits); on the forced final turn it
    is a structural failure, never an extension."""
    from policy_atlas.evidence_search.synthesis.section_prompt import SectionProseWire
    from policy_atlas.evidence_search.synthesis.synthesis_tools import (
        MalformedEmissionError,
        run_section_loop,
    )

    class _Backend:
        mode = "stub"

        def section_turn(
            self,
            seed: dict[str, Any],
            transcript: list[ToolExchange],
            *,
            force_emit: bool,
        ) -> UsageResult[Any]:
            del seed
            if not transcript:
                raise MalformedEmissionError("gap.sparsity: Input should be an object")
            assert transcript[0]["tool"] == "emit_section"
            assert "invalid" in transcript[0]["result"]["error"]
            return {"tool_calls": [], "claims": SectionProseWire(prose="", claims=[])}, None

    result = run_section_loop(_Backend(), seed={}, tools={})
    assert result["claims"] is not None
    assert result["turns_used"] == 2
    assert result["rejected_tool_calls"] == 1

    class _AlwaysMalformed:
        mode = "stub"

        def section_turn(
            self,
            seed: dict[str, Any],
            transcript: list[ToolExchange],
            *,
            force_emit: bool,
        ) -> UsageResult[Any]:
            del seed, transcript, force_emit
            raise MalformedEmissionError("still malformed")

    with pytest.raises(RuntimeError, match="forced final turn"):
        run_section_loop(_AlwaysMalformed(), seed={}, tools={})


def test_lookup_excludes_screened_out_doc_from_tag_reads(conn: Connection) -> None:
    """A doc screened OUT of this scope must not surface via the tag-lookup
    kinds — the lookup read boundary follows screen, the same as retrieval."""
    from policy_atlas.core.schema import TOPIC_THEME, source_screening_result, source_tag

    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    tss_id = seed_select_doc(conn, task_id, run_id, scope_id, title="screened out doc")
    # Override the relevant screening seeded by seed_select_doc with not_relevant.
    conn.execute(
        source_screening_result.delete().where(
            source_screening_result.c.task_source_snapshot_id == tss_id
        )
    )
    seed_screening_result(conn, task_id, run_id, scope_id, tss_id, status="not_relevant")
    conn.execute(
        source_tag.insert().values(
            source_tag_id=uuid.uuid4(),
            task_id=task_id,
            task_source_snapshot_id=tss_id,
            tag="housing",
            tag_type=TOPIC_THEME,
            asserted_by="characterise",
            created_by_run_id=run_id,
            created_at=now(),
        )
    )

    reader = make_lookup_reader(
        conn,
        task_id=task_id,
        scope_id=scope_id,
        characterisation_run_id=None,
        selection_run_id=None,
        extraction_run_id=None,
        grouping_run_id=None,
    )

    docs = reader({"kind": "docs_by_tag", "tag": "housing"})
    assert docs["result"] == []

    aggregate = reader({"kind": "tag_aggregate", "by": "type"})
    assert TOPIC_THEME not in aggregate["result"]

    with pytest.raises(ToolValidationError, match="doc_id is unknown"):
        reader({"kind": "tags_by_doc", "doc_id": str(tss_id)})


def test_lookup_screening_by_doc_reaches_screening_rows(conn: Connection) -> None:
    """022 rider 16: `screening_by_doc` widens `lookup` to screening rows — a
    doc demoted out of effective relevance (unreachable via the other
    `_by_doc` kinds, per the test above) is still readable here, honestly
    across BOTH stages, not just the effective one."""
    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    # seed_select_doc seeds a stage-1 relevant row; a stage-2 demotion makes
    # the doc's EFFECTIVE status not_relevant while its stage-1 history stays
    # a decided relevant row — exactly the "either stage" gap the widening
    # closes (deferred.md: 013 lookup vocabulary widening).
    tss_id = seed_select_doc(conn, task_id, run_id, scope_id, title="demoted doc")
    seed_screening_result(
        conn, task_id, run_id, scope_id, tss_id, status="not_relevant", screen_stage=2
    )

    reader = make_lookup_reader(
        conn,
        task_id=task_id,
        scope_id=scope_id,
        characterisation_run_id=None,
        selection_run_id=None,
        extraction_run_id=None,
        grouping_run_id=None,
    )

    # The scope-filtered `_by_doc` kinds cannot see this doc at all — its
    # effective status is not_relevant.
    with pytest.raises(ToolValidationError, match="doc_id is unknown"):
        reader({"kind": "tags_by_doc", "doc_id": str(tss_id)})

    result = reader({"kind": "screening_by_doc", "doc_id": str(tss_id)})
    assert result["kind"] == "screening_by_doc"
    assert result["result"] == [
        {
            "screen_stage": 1,
            "status": "relevant",
            "screen_basis": "title_abstract",
            "screen_decision_confidence": 0.9,
        },
        {
            "screen_stage": 2,
            "status": "not_relevant",
            "screen_basis": "title_abstract",
            "screen_decision_confidence": 0.95,
        },
    ]

    with pytest.raises(ToolValidationError, match="doc_id is unknown"):
        reader({"kind": "screening_by_doc", "doc_id": str(uuid.uuid4())})


def test_build_retrieval_scope_exposes_abstract_basis_search_chunks(
    conn: Connection,
) -> None:
    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    tss_id = seed_select_doc(
        conn,
        task_id,
        run_id,
        scope_id,
        title="abstract-only doc",
        text_basis="abstract",
    )
    envelope_snapshot_id = conn.execute(
        select(task_source_snapshot.c.source_snapshot_id).where(
            task_source_snapshot.c.task_source_snapshot_id == tss_id
        )
    ).scalar_one()
    content = "abstract-only subsidy evidence is visible in the envelope chunk."
    chunk_id = uuid.uuid4()
    conn.execute(
        chunk_table.insert().values(
            chunk_id=chunk_id,
            source_snapshot_id=envelope_snapshot_id,
            sequence=0,
            content=content,
            content_hash=content_hash(content),
            locator={},
            segmentation_policy="abstract_v1",
            created_at=now(),
        )
    )
    conn.execute(
        chunk_embedding.insert().values(
            chunk_embedding_id=uuid.uuid4(),
            chunk_id=chunk_id,
            embedding_profile=EMBEDDING_PROFILE,
            unit_policy=UNIT_POLICY,
            unit_index=0,
            unit_locator={"start": 0, "end": len(content)},
            embedding=_vector(1.0),
            tokens=sorted(word_tokens(content)),
            created_at=now(),
        )
    )

    scope = build_retrieval_scope(
        conn,
        task_id=task_id,
        scope_id=scope_id,
        selected_tss_ids=set(),
        connect=lambda: nullcontext(conn),
    )
    retriever = ChunkRetriever(
        scope,
        embedder=FakeEmbedder({"subsidy": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )
    tools = build_section_tools(
        retriever=retriever,
        findings_reader=None,
        lookup_reader=lambda args: {"kind": args["kind"], "result": {}},
    )

    result = tools["search_chunks"]({"query": "subsidy"})

    assert scope.chunk_text_basis_by_tss[str(tss_id)] == "abstract_only"
    assert result["chunks"][0]["chunk_record_id"] == str(chunk_id)
    assert result["chunks"][0]["text_basis"] == "abstract_only"


def _seed_chunk_and_embed(
    conn: Connection, *, snapshot_id: uuid.UUID, content: str
) -> uuid.UUID:
    chunk_id = uuid.uuid4()
    conn.execute(
        chunk_table.insert().values(
            chunk_id=chunk_id,
            source_snapshot_id=snapshot_id,
            sequence=0,
            content=content,
            content_hash=content_hash(content),
            locator={},
            segmentation_policy="manual_v1",
            created_at=now(),
        )
    )
    conn.execute(
        chunk_embedding.insert().values(
            chunk_embedding_id=uuid.uuid4(),
            chunk_id=chunk_id,
            embedding_profile=EMBEDDING_PROFILE,
            unit_policy=UNIT_POLICY,
            unit_index=0,
            unit_locator={"start": 0, "end": len(content)},
            embedding=_vector(1.0),
            tokens=sorted(word_tokens(content)),
            created_at=now(),
        )
    )
    return chunk_id


def test_search_chunks_result_carries_default_metadata_set_present_and_absent(
    conn: Connection,
) -> None:
    """ADR 0015 §8 / B-B3: chunk search results carry the owner-adopted default
    metadata set (year, evidence_type, appraisal_label, venue, cited_by) when
    each value exists and OMIT each when absent — no is_retracted anywhere."""
    from sqlalchemy import update

    from policy_atlas.core.schema import source_snapshot

    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)

    # Rich doc: classification + appraisal + year + venue + cited_by.
    rich_tss = seed_select_doc(
        conn, task_id, run_id, scope_id, title="Rich metadata doc", year=2024
    )
    rich_snap = conn.execute(
        select(task_source_snapshot.c.source_snapshot_id).where(
            task_source_snapshot.c.task_source_snapshot_id == rich_tss
        )
    ).scalar_one()
    conn.execute(
        update(source_snapshot)
        .where(source_snapshot.c.source_snapshot_id == rich_snap)
        .values(
            metadata={
                "title": "Rich metadata doc",
                "abstract": "Rich abstract.",
                "year": 2024,
                "publisher_org": "Example Journal",
                "provider_fields": {"cited_by_count": 42},
            }
        )
    )
    rich_chunk = _seed_chunk_and_embed(
        conn, snapshot_id=rich_snap, content="rich subsidy evidence appears here."
    )

    # Bare doc: no classification, no appraisal, no year/venue/cited_by.
    bare_snap, bare_tss = seed_source(
        conn, task_id, meta={"title": "Bare doc"}
    )
    seed_screening_result(conn, task_id, run_id, scope_id, bare_tss, status="relevant")
    bare_chunk = _seed_chunk_and_embed(
        conn, snapshot_id=bare_snap, content="bare subsidy evidence appears here."
    )

    # Unrated doc (task 056, D7): an appraisal row with no score.
    unrated_tss = seed_select_doc(
        conn, task_id, run_id, scope_id, title="Unrated doc",
        evidence_type="Unknown / Insufficient information", unrated=True,
    )
    unrated_snap = conn.execute(
        select(task_source_snapshot.c.source_snapshot_id).where(
            task_source_snapshot.c.task_source_snapshot_id == unrated_tss
        )
    ).scalar_one()
    unrated_chunk = _seed_chunk_and_embed(
        conn, snapshot_id=unrated_snap, content="unrated subsidy evidence appears here."
    )

    scope = build_retrieval_scope(
        conn,
        task_id=task_id,
        scope_id=scope_id,
        selected_tss_ids=set(),
        connect=lambda: nullcontext(conn),
    )
    retriever = ChunkRetriever(
        scope,
        embedder=FakeEmbedder({"subsidy": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )
    tools = build_section_tools(
        retriever=retriever,
        findings_reader=None,
        lookup_reader=lambda args: {"kind": args["kind"], "result": {}},
    )
    results = {
        chunk["chunk_record_id"]: chunk
        for chunk in tools["search_chunks"]({"query": "subsidy"})["chunks"]
    }

    unrated = results[str(unrated_chunk)]
    assert unrated["appraisal_label"] == "Unrated"
    assert unrated["evidence_type"] == "Unknown / Insufficient information"
    assert unrated["appraised"] is True
    assert results[str(bare_chunk)]["appraised"] is False

    rich = results[str(rich_chunk)]
    assert rich["year"] == 2024
    assert rich["evidence_type"]  # the seeded classification value
    assert rich["appraisal_label"] == "3"
    assert rich["venue"] == "Example Journal"
    assert rich["cited_by"] == 42
    assert "is_retracted" not in rich

    bare = results[str(bare_chunk)]
    for key in ("year", "evidence_type", "appraisal_label", "venue", "cited_by"):
        assert key not in bare
    assert "is_retracted" not in bare


def test_make_findings_reader_record_carries_default_metadata_set(
    conn: Connection,
) -> None:
    """ADR 0015 §8 / B-B3: the findings reader joins classification + appraisal
    (scoped to task + evidence scope, outerjoin) and attaches the default
    metadata set to each finding record, omit-if-absent."""
    from policy_atlas.core.schema import (
        extraction_result,
        intervention_outcome_finding,
        selection_result,
        source_appraisal_result,
        source_classification_result,
        source_extraction_record,
    )
    from policy_atlas.evidence_search.synthesis.synthesis_tools import make_findings_reader
    from tests.helpers import EVIDENCE_TYPE

    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    snap_id, tss_id = seed_source(
        conn,
        task_id,
        meta={
            "title": "Finding doc",
            "year": 2021,
            "publisher_org": "Study Press",
            "provider_fields": {"cited_by_count": 9},
        },
    )
    seed_screening_result(conn, task_id, run_id, scope_id, tss_id, status="relevant")
    conn.execute(
        source_classification_result.insert().values(
            source_classification_result_id=uuid.uuid4(),
            evidence_scope_id=scope_id,
            task_source_snapshot_id=tss_id,
            task_id=task_id,
            classified_by_run_id=run_id,
            primary_evidence_type=EVIDENCE_TYPE,
            classified_at=now(),
        )
    )
    conn.execute(
        source_appraisal_result.insert().values(
            source_appraisal_result_id=uuid.uuid4(),
            evidence_scope_id=scope_id,
            task_source_snapshot_id=tss_id,
            task_id=task_id,
            appraised_by_run_id=run_id,
            quality_score=4,
            rubric_version="test-rubric",
            appraised_at=now(),
        )
    )
    extraction_record_id = uuid.uuid4()
    finding_id = uuid.uuid4()
    conn.execute(
        source_extraction_record.insert().values(
            extraction_record_id=extraction_record_id,
            task_id=task_id,
            source_snapshot_id=snap_id,
            task_source_snapshot_id=tss_id,
            extraction_fingerprint="fp-findings-reader",
            status="extracted",
            basis="full_text",
            error=None,
            finding_count=1,
            run_id=run_id,
            created_at=now(),
        )
    )
    conn.execute(
        intervention_outcome_finding.insert().values(
            finding_id=finding_id,
            task_id=task_id,
            extraction_record_id=extraction_record_id,
            intervention="Coaching",
            outcome="Scores",
            unit=None,
            comparator=None,
            effect_direction="increase",
            estimate_level="study",
            study_design=None,
            stratum_qualifiers=[],
            statistics={},
            causality_by_design=None,
            is_primary=None,
            is_prevalence_only=None,
            field_coverage={},
            grounding=[],
            created_at=now(),
        )
    )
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
    conn.execute(
        extraction_result.insert().values(
            extraction_result_id=uuid.uuid4(),
            task_id=task_id,
            evidence_scope_id=scope_id,
            run_id=run_id,
            selection_run_id=run_id,
            extraction_provenance={
                "profiles": {IOF_PROFILE_ID: {"fingerprint": "t"}}
            },
            docs=[
                {
                    "tss_id": str(tss_id),
                    "basis": "full_text",
                    "profiles": {
                        IOF_PROFILE_ID: {
                            "status": "extracted",
                            "finding_count": 1,
                            "reused": False,
                            "error": None,
                            "extraction_record_id": str(extraction_record_id),
                        }
                    },
                }
            ],
            counts={
                "selected": 1,
                "profiles": {IOF_PROFILE_ID: {"findings": {"total": 1}}},
            },
            flags={},
            created_at=now(),
        )
    )

    reader = make_findings_reader(
        conn,
        task_id=task_id,
        extraction_run_id=run_id,
        evidence_scope_id=scope_id,
        grouping_groups=None,
    )
    findings = reader({})["iof_findings"]
    assert len(findings) == 1
    record = findings[0]
    assert record["year"] == 2021
    assert record["evidence_type"] == EVIDENCE_TYPE
    assert record["appraisal_label"] == "4"
    assert record["venue"] == "Study Press"
    assert record["cited_by"] == 9
    assert "is_retracted" not in record


def _seed_reader_finding(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    scope_id: uuid.UUID,
    tss_id: uuid.UUID,
    snap_id: uuid.UUID,
    classification_evidence_type: str | None = None,
    extraction_record_evidence_type: str | None = None,
    effect_basis: str | None = None,
    study_geography: str | None = None,
    field_coverage: dict[str, str] | None = None,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Seed one finding ready for ``make_findings_reader``; returns (record_id, finding_id).

    Kept minimal (no appraisal row) — task 020 C tests only exercise
    effect_basis/study_geography carriage and the evidence-type live-vs-provenance
    split, not the full ADR 0015 default metadata set (already pinned above).
    """
    from policy_atlas.core.schema import (
        extraction_result,
        intervention_outcome_finding,
        selection_result,
        source_classification_result,
        source_extraction_record,
    )

    if classification_evidence_type is not None:
        conn.execute(
            source_classification_result.insert().values(
                source_classification_result_id=uuid.uuid4(),
                evidence_scope_id=scope_id,
                task_source_snapshot_id=tss_id,
                task_id=task_id,
                classified_by_run_id=run_id,
                primary_evidence_type=classification_evidence_type,
                classified_at=now(),
            )
        )
    extraction_record_id = uuid.uuid4()
    finding_id = uuid.uuid4()
    conn.execute(
        source_extraction_record.insert().values(
            extraction_record_id=extraction_record_id,
            task_id=task_id,
            source_snapshot_id=snap_id,
            task_source_snapshot_id=tss_id,
            extraction_fingerprint=f"fp-{extraction_record_id}",
            status="extracted",
            basis="full_text",
            primary_evidence_type=extraction_record_evidence_type,
            error=None,
            finding_count=1,
            run_id=run_id,
            created_at=now(),
        )
    )
    conn.execute(
        intervention_outcome_finding.insert().values(
            finding_id=finding_id,
            task_id=task_id,
            extraction_record_id=extraction_record_id,
            intervention="Coaching",
            outcome="Scores",
            unit=None,
            comparator=None,
            effect_direction="increase",
            estimate_level="study",
            study_design=None,
            study_geography=study_geography,
            stratum_qualifiers=[],
            statistics={},
            causality_by_design=None,
            effect_basis=effect_basis,
            is_primary=None,
            is_prevalence_only=None,
            field_coverage=field_coverage if field_coverage is not None else {},
            grounding=[],
            created_at=now(),
        )
    )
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
    conn.execute(
        extraction_result.insert().values(
            extraction_result_id=uuid.uuid4(),
            task_id=task_id,
            evidence_scope_id=scope_id,
            run_id=run_id,
            selection_run_id=run_id,
            extraction_provenance={
                "profiles": {IOF_PROFILE_ID: {"fingerprint": "t"}}
            },
            docs=[
                {
                    "tss_id": str(tss_id),
                    "basis": "full_text",
                    "profiles": {
                        IOF_PROFILE_ID: {
                            "status": "extracted",
                            "finding_count": 1,
                            "reused": False,
                            "error": None,
                            "extraction_record_id": str(extraction_record_id),
                        }
                    },
                }
            ],
            counts={
                "selected": 1,
                "profiles": {IOF_PROFILE_ID: {"findings": {"total": 1}}},
            },
            flags={},
            created_at=now(),
        )
    )
    return extraction_record_id, finding_id


def _seed_profiled_reader_findings(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    scope_id: uuid.UUID,
    tss_id: uuid.UUID,
    snap_id: uuid.UUID,
    iof_count: int,
    icf_count: int,
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    from policy_atlas.core.schema import (
        extraction_result,
        implementation_context_finding,
        intervention_outcome_finding,
        selection_result,
        source_extraction_record,
    )
    from policy_atlas.evidence_search.extract.icf_records import PROFILE_ID as ICF_PROFILE_ID
    from policy_atlas.evidence_search.extract.iof_records import PROFILE_ID as IOF_PROFILE_ID

    conn.execute(
        selection_result.insert().values(
            selection_result_id=uuid.uuid4(),
            task_id=task_id,
            evidence_scope_id=scope_id,
            run_id=run_id,
            strategy="coverage_stratified_v1",
            budget=1,
            selection_provenance={},
            selected=[{"tss_id": str(tss_id), "text_basis": "full_text"}],
            excluded={},
            flags={},
            created_at=now(),
        )
    )
    iof_record_id = uuid.uuid4()
    icf_record_id = uuid.uuid4()
    for record_id, fingerprint, count in (
        (iof_record_id, "fp-reader-iof", iof_count),
        (icf_record_id, "fp-reader-icf", icf_count),
    ):
        conn.execute(
            source_extraction_record.insert().values(
                extraction_record_id=record_id,
                task_id=task_id,
                source_snapshot_id=snap_id,
                task_source_snapshot_id=tss_id,
                extraction_fingerprint=fingerprint,
                status="extracted" if count else "no_findings",
                basis="full_text",
                error=None,
                finding_count=count,
                run_id=run_id,
                created_at=now(),
            )
        )
    iof_ids: list[uuid.UUID] = []
    for index in range(iof_count):
        finding_id = uuid.uuid4()
        iof_ids.append(finding_id)
        conn.execute(
            intervention_outcome_finding.insert().values(
                finding_id=finding_id,
                task_id=task_id,
                extraction_record_id=iof_record_id,
                intervention="Coaching",
                outcome=f"Score {index}",
                unit=None,
                comparator=None,
                effect_direction="increase",
                estimate_level="study",
                study_design=None,
                study_geography=None,
                stratum_qualifiers=[],
                statistics={},
                causality_by_design=None,
                effect_basis=None,
                is_primary=None,
                is_prevalence_only=None,
                field_coverage={},
                grounding=[],
                created_at=now(),
            )
        )
    icf_ids: list[uuid.UUID] = []
    for index in range(icf_count):
        finding_id = uuid.uuid4()
        icf_ids.append(finding_id)
        conn.execute(
            implementation_context_finding.insert().values(
                finding_id=finding_id,
                task_id=task_id,
                extraction_record_id=icf_record_id,
                context_type="barrier",
                claim=f"Training gap {index} slowed delivery.",
                intervention="Coaching",
                outcome=None,
                unit=None,
                setting=None,
                study_geography=None,
                study_design=None,
                claim_level="study",
                claim_basis="studied",
                level="provider",
                resource_requirements=None,
                workforce_requirements="training",
                field_coverage={},
                grounding=[],
                created_at=now(),
            )
        )

    def _profile_counts(total: int) -> dict[str, Any]:
        return {
            "selected": 1,
            "extracted": 1 if total else 0,
            "no_findings": 0 if total else 1,
            "failed": 0,
            "fresh": 1,
            "reused": 0,
            "findings": {
                "total": total,
                "quote_unverified": 0,
                "dedup_collapsed": 0,
                "invalid_dropped": 0,
            },
        }

    conn.execute(
        extraction_result.insert().values(
            extraction_result_id=uuid.uuid4(),
            task_id=task_id,
            evidence_scope_id=scope_id,
            run_id=run_id,
            selection_run_id=run_id,
            extraction_provenance={
                "profiles": {
                    IOF_PROFILE_ID: {"fingerprint": "fp-reader-iof", "profile": IOF_PROFILE_ID},
                    ICF_PROFILE_ID: {"fingerprint": "fp-reader-icf", "profile": ICF_PROFILE_ID},
                },
                "pass_count": 1,
            },
            docs=[
                {
                    "tss_id": str(tss_id),
                    "basis": "full_text",
                    "profiles": {
                        IOF_PROFILE_ID: {
                            "status": "extracted" if iof_count else "no_findings",
                            "basis": "full_text",
                            "finding_count": iof_count,
                            "reused": False,
                            "error": None,
                            "extraction_record_id": str(iof_record_id),
                            "order": 0,
                        },
                        ICF_PROFILE_ID: {
                            "status": "extracted" if icf_count else "no_findings",
                            "basis": "full_text",
                            "finding_count": icf_count,
                            "reused": False,
                            "error": None,
                            "extraction_record_id": str(icf_record_id),
                            "order": 0,
                        },
                    },
                }
            ],
            counts={
                "selected": 1,
                "basis": {"full_text": 1, "abstract_only": 0},
                "profiles": {
                    IOF_PROFILE_ID: _profile_counts(iof_count),
                    ICF_PROFILE_ID: _profile_counts(icf_count),
                },
            },
            flags={},
            created_at=now(),
        )
    )
    return iof_ids, icf_ids


def test_make_findings_reader_carries_effect_basis_and_study_geography(
    conn: Connection,
) -> None:
    """Task 020 C1: query_findings' record carries the two new finding-grain
    fields (always-present-nullable, exactly like ``study_design``)."""
    from policy_atlas.evidence_search.synthesis.synthesis_tools import make_findings_reader

    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    snap_id, tss_id = seed_source(conn, task_id, meta={"title": "Geo doc"})
    seed_screening_result(conn, task_id, run_id, scope_id, tss_id, status="relevant")

    _record_id, finding_id = _seed_reader_finding(
        conn,
        task_id=task_id,
        run_id=run_id,
        scope_id=scope_id,
        tss_id=tss_id,
        snap_id=snap_id,
        effect_basis="observed",
        study_geography="England",
    )

    reader = make_findings_reader(
        conn,
        task_id=task_id,
        extraction_run_id=run_id,
        evidence_scope_id=scope_id,
        grouping_groups=None,
    )
    findings = reader({})["iof_findings"]
    record = next(f for f in findings if f["finding_id"] == str(finding_id))
    assert record["effect_basis"] == "observed"
    assert record["study_geography"] == "England"


def test_make_findings_reader_effect_basis_study_geography_null_for_v1_rows(
    conn: Connection,
) -> None:
    """Old-row tolerance: a v1 row has NULL effect_basis/study_geography and a
    field_coverage dict without the new keys — the read path passes both
    through as ``None``, never a ``KeyError``."""
    from policy_atlas.evidence_search.synthesis.synthesis_tools import make_findings_reader

    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    snap_id, tss_id = seed_source(conn, task_id, meta={"title": "V1 doc"})
    seed_screening_result(conn, task_id, run_id, scope_id, tss_id, status="relevant")

    _record_id, finding_id = _seed_reader_finding(
        conn,
        task_id=task_id,
        run_id=run_id,
        scope_id=scope_id,
        tss_id=tss_id,
        snap_id=snap_id,
        effect_basis=None,
        study_geography=None,
        field_coverage={"study_design": "not_extracted"},
    )

    reader = make_findings_reader(
        conn,
        task_id=task_id,
        extraction_run_id=run_id,
        evidence_scope_id=scope_id,
        grouping_groups=None,
    )
    findings = reader({})["iof_findings"]
    record = next(f for f in findings if f["finding_id"] == str(finding_id))
    assert record["effect_basis"] is None
    assert record["study_geography"] is None
    assert "effect_basis" not in record["field_coverage"]
    assert "study_geography" not in record["field_coverage"]


def test_make_findings_reader_evidence_type_reads_live_classification_not_provenance(
    conn: Connection,
) -> None:
    """Adversarial finding 5: the writer envelope's ``evidence_type`` always
    reads the live ``source_classification_result``, never the
    ``source_extraction_record.primary_evidence_type`` extraction-call
    provenance column — the two may legitimately diverge (schema comment)."""
    from policy_atlas.evidence_search.synthesis.synthesis_tools import make_findings_reader

    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    snap_id, tss_id = seed_source(conn, task_id, meta={"title": "Divergent doc"})
    seed_screening_result(conn, task_id, run_id, scope_id, tss_id, status="relevant")

    _record_id, finding_id = _seed_reader_finding(
        conn,
        task_id=task_id,
        run_id=run_id,
        scope_id=scope_id,
        tss_id=tss_id,
        snap_id=snap_id,
        classification_evidence_type="RCTs and Quasi-Experimental Studies",
        extraction_record_evidence_type="Observational Research Studies",
    )

    reader = make_findings_reader(
        conn,
        task_id=task_id,
        extraction_run_id=run_id,
        evidence_scope_id=scope_id,
        grouping_groups=None,
    )
    findings = reader({})["iof_findings"]
    record = next(f for f in findings if f["finding_id"] == str(finding_id))
    assert record["evidence_type"] == "RCTs and Quasi-Experimental Studies"


def test_make_findings_reader_returns_kind_segregated_sections(conn: Connection) -> None:
    from policy_atlas.evidence_search.synthesis.synthesis_tools import make_findings_reader

    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    snap_id, tss_id = seed_source(conn, task_id, meta={"title": "Both kinds"})
    iof_ids, icf_ids = _seed_profiled_reader_findings(
        conn,
        task_id=task_id,
        run_id=run_id,
        scope_id=scope_id,
        tss_id=tss_id,
        snap_id=snap_id,
        iof_count=1,
        icf_count=1,
    )

    reader = make_findings_reader(
        conn,
        task_id=task_id,
        extraction_run_id=run_id,
        evidence_scope_id=scope_id,
        grouping_groups=None,
    )
    result = reader({})

    assert set(result) == {"iof_findings", "iof_truncated", "icf_findings", "icf_truncated"}
    assert result["iof_findings"][0]["finding_id"] == str(iof_ids[0])
    assert result["iof_findings"][0]["kind"] == "iof"
    assert result["icf_findings"][0]["finding_id"] == str(icf_ids[0])
    assert result["icf_findings"][0]["kind"] == "icf"
    assert "findings" not in result


def test_make_findings_reader_kind_filter_mismatch_fails_closed(conn: Connection) -> None:
    from policy_atlas.evidence_search.synthesis.synthesis_tools import make_findings_reader

    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    snap_id, tss_id = seed_source(conn, task_id)
    _seed_profiled_reader_findings(
        conn,
        task_id=task_id,
        run_id=run_id,
        scope_id=scope_id,
        tss_id=tss_id,
        snap_id=snap_id,
        iof_count=1,
        icf_count=1,
    )
    reader = make_findings_reader(
        conn,
        task_id=task_id,
        extraction_run_id=run_id,
        evidence_scope_id=scope_id,
        grouping_groups=None,
    )

    with pytest.raises(ToolValidationError, match="effect_direction requires iof"):
        reader({"kinds": ["icf"], "effect_direction": "increase"})
    with pytest.raises(ToolValidationError, match="context_type requires icf"):
        reader({"kinds": ["iof"], "context_type": "barrier"})
    # Omitted kinds defaults to both — a kind-specific filter must still fail
    # closed, never return the other kind unfiltered alongside.
    with pytest.raises(ToolValidationError, match="effect_direction requires iof"):
        reader({"effect_direction": "increase"})
    with pytest.raises(ToolValidationError, match="context_type requires icf"):
        reader({"context_type": "barrier"})
    with pytest.raises(ToolValidationError, match="context_type requires icf"):
        reader({"kinds": ["iof", "icf"], "context_type": "barrier"})


def test_make_findings_reader_group_filter_requires_resolved_qualified_ids(
    conn: Connection,
) -> None:
    from policy_atlas.evidence_search.synthesis.synthesis_tools import make_findings_reader

    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    snap_id, tss_id = seed_source(conn, task_id)
    iof_ids, _icf_ids = _seed_profiled_reader_findings(
        conn,
        task_id=task_id,
        run_id=run_id,
        scope_id=scope_id,
        tss_id=tss_id,
        snap_id=snap_id,
        iof_count=2,
        icf_count=0,
    )
    reader = make_findings_reader(
        conn,
        task_id=task_id,
        extraction_run_id=run_id,
        evidence_scope_id=scope_id,
        grouping_groups=[
            {
                "group_id": "intervention:g01",
                "member_finding_ids": [str(iof_ids[0])],
            }
        ],
    )

    result = reader({"kinds": ["iof"], "group_id": "intervention:g01"})
    assert [finding["finding_id"] for finding in result["iof_findings"]] == [
        str(iof_ids[0])
    ]
    with pytest.raises(ToolValidationError, match="<facet>:gNN"):
        reader({"kinds": ["iof"], "group_id": "g01"})
    with pytest.raises(ToolValidationError, match="unknown group_id"):
        reader({"kinds": ["iof"], "group_id": "intervention:g99"})
    with pytest.raises(ToolValidationError, match="<facet>:gNN"):
        make_findings_reader(
            conn,
            task_id=task_id,
            extraction_run_id=run_id,
            evidence_scope_id=scope_id,
            grouping_groups=[{"label": "Legacy", "member_finding_ids": [str(iof_ids[0])]}],
        )


def test_make_findings_reader_iof_only_run_reports_icf_not_extracted(
    conn: Connection,
) -> None:
    from policy_atlas.evidence_search.synthesis.synthesis_tools import make_findings_reader

    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    snap_id, tss_id = seed_source(conn, task_id)
    _record_id, finding_id = _seed_reader_finding(
        conn,
        task_id=task_id,
        run_id=run_id,
        scope_id=scope_id,
        tss_id=tss_id,
        snap_id=snap_id,
    )
    reader = make_findings_reader(
        conn,
        task_id=task_id,
        extraction_run_id=run_id,
        evidence_scope_id=scope_id,
        grouping_groups=None,
    )

    result = reader({})
    assert [finding["finding_id"] for finding in result["iof_findings"]] == [
        str(finding_id)
    ]
    assert result["icf_findings"] == "not extracted in this run"
    assert "icf_truncated" not in result
    assert set(reader({"kinds": ["iof"]})) == {"iof_findings", "iof_truncated"}


def test_make_findings_reader_caps_per_kind(conn: Connection) -> None:
    from policy_atlas.evidence_search.synthesis.synthesis_tools import make_findings_reader

    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    snap_id, tss_id = seed_source(conn, task_id)
    _seed_profiled_reader_findings(
        conn,
        task_id=task_id,
        run_id=run_id,
        scope_id=scope_id,
        tss_id=tss_id,
        snap_id=snap_id,
        iof_count=101,
        icf_count=3,
    )
    reader = make_findings_reader(
        conn,
        task_id=task_id,
        extraction_run_id=run_id,
        evidence_scope_id=scope_id,
        grouping_groups=None,
    )

    result = reader({})
    assert len(result["iof_findings"]) == 100
    assert result["iof_truncated"] is True
    assert len(result["icf_findings"]) == 3
    assert result["icf_truncated"] is False


def test_loop_runner_traces_each_executed_tool_as_a_tool_observation() -> None:
    class _Span:
        def __init__(self) -> None:
            self.updates: list[dict[str, Any]] = []

        def update(self, **payload: Any) -> None:
            self.updates.append(payload)

    class _Observation:
        def __init__(self, span: _Span) -> None:
            self.span = span

        def __enter__(self) -> _Span:
            return self.span

        def __exit__(self, *exc: Any) -> None:
            return None

    class _Client:
        def __init__(self) -> None:
            self.opened: list[tuple[str, str, _Span]] = []

        def start_as_current_observation(self, *, name: str, as_type: str) -> _Observation:
            span = _Span()
            self.opened.append((name, as_type, span))
            return _Observation(span)

    client = _Client()
    backend = ScriptedBackend([
        {"tool_calls": [{"tool": "lookup", "arguments": {"id": "x"}}], "claims": None},
        {"tool_calls": [], "claims": _claims()},
    ])
    run_section_loop(
        backend,
        seed={},
        tools={"lookup": lambda args: {"found": args["id"]}},
        langfuse_client=client,
    )
    assert [(name, kind) for name, kind, _ in client.opened] == [("tool:lookup", "tool")]
    assert client.opened[0][2].updates == [{"input": {"id": "x"}, "output": {"found": "x"}}]


def test_a_search_reads_through_the_connection_it_is_lent_and_keeps_it_open(
    conn: Connection,
) -> None:
    """A search reads through the connection its factory lends: it sees rows that
    transaction has written but not committed, and leaves the connection open and
    in its transaction."""
    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    tss_id = seed_select_doc(conn, task_id, run_id, scope_id, title="Uncommitted doc")
    snapshot_id = conn.execute(
        select(task_source_snapshot.c.source_snapshot_id).where(
            task_source_snapshot.c.task_source_snapshot_id == tss_id
        )
    ).scalar_one()
    chunk_id = _seed_chunk_and_embed(
        conn, snapshot_id=snapshot_id, content="uncommitted subsidy evidence"
    )
    scope = build_retrieval_scope(
        conn,
        task_id=task_id,
        scope_id=scope_id,
        selected_tss_ids=set(),
        connect=lambda: nullcontext(conn),
    )
    retriever = ChunkRetriever(
        scope,
        embedder=FakeEmbedder({"subsidy": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )

    first = retriever.search("subsidy")
    second = retriever.search("subsidy")

    assert [result["chunk_record_id"] for result in first] == [str(chunk_id)]
    assert first == second
    assert not conn.closed
    assert conn.in_transaction()


def test_provenance_records_prior_factors_for_returned_chunks_only(
    conn: Connection,
) -> None:
    """Owner ruling 2026-11-03: the prior's factors are recorded for the chunks
    a search returns, not for every fused candidate."""
    docs: dict[str, dict[str, Any]] = {}
    chunks: dict[str, dict[str, Any]] = {}
    units: list[dict[str, Any]] = []
    for index in range(SYNTH_CHUNK_TOP_K + 3):
        docs[f"doc-{index:02d}"] = {
            "title": f"Doc {index}",
            "origin": "uploaded",
            "primary_evidence_type": None,
            "text_basis": "full_text",
            "appraisal_tier": None,
            "tags": [],
            "selected": False,
        }
        chunks[f"chunk-{index:02d}"] = {
            "content": f"policy evidence {index}",
            "sequence": index,
            "tss_id": f"doc-{index:02d}",
        }
        units.append({
            "unit_id": f"unit-{index:02d}",
            "chunk_id": f"chunk-{index:02d}",
            "vector": _vector(1.0, index / 100),
            "text": f"policy evidence {index}",
        })
    seeded = _scope(conn, docs, chunks, units)
    retriever = ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
    )

    results = retriever.search("policy")

    factors = retriever.provenance()["soft_prior_factors"]
    assert len(results) == SYNTH_CHUNK_TOP_K
    assert set(factors) == {result["chunk_record_id"] for result in results}
    assert retriever.provenance()["unit_count"] == SYNTH_CHUNK_TOP_K + 3


# --- The writer's activity lines (task 058, N3) --------------------------------


def test_run_section_loop_publishes_the_writer_activity_with_the_section_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from policy_atlas.core import liveness

    recorded: list[tuple[str, str | None]] = []

    def _record(*, activity: str, section: str | None = None, **_counts: Any) -> None:
        recorded.append((activity, section))

    monkeypatch.setattr(liveness, "publish_progress", _record)
    backend = ScriptedBackend([
        {
            "tool_calls": [
                {"tool": "search_chunks", "arguments": {"query": "  evidence​ on\n subsidy  "}}
            ],
            "claims": None,
        },
        {"tool_calls": [{"tool": "query_findings", "arguments": {}}], "claims": None},
        {"tool_calls": [{"tool": "lookup", "arguments": {}}], "claims": None},
        {"tool_calls": [], "claims": _claims("forced")},
    ])
    section_line = "Section 2 of 5 · Costs and funding"

    result = run_section_loop(
        backend,
        seed={},
        tools={
            "search_chunks": lambda _args: {"chunks": []},
            "query_findings": lambda _args: {},
            "lookup": lambda _args: {},
        },
        turn_cap=4,
        section_line=section_line,
    )

    assert result["turn_cap_hit"] is True
    assert [activity for activity, _section in recorded] == [
        "Looking for: evidence on subsidy",
        "Reading findings",
        "Looking up sources",
        "Writing",
    ]
    assert {section for _activity, section in recorded} == {section_line}


# --- The write turn after write_section (task 058, owner 2026-11-05) -----------


class _ReadyThenStreamBackend(ScriptedBackend):
    """Scripted open turns, then the streamed write when a turn says ready."""

    def __init__(
        self,
        turns: list[dict[str, Any]],
        *,
        write_usage: TokenUsage | None = None,
    ) -> None:
        super().__init__(turns)
        self.write_usage = write_usage
        self.streamed = 0

    def section_emit_stream(
        self, seed: dict[str, Any], transcript: list[dict[str, Any]]
    ) -> UsageResult[dict[str, Any]]:
        del seed
        self.streamed += 1
        self.calls.append({"stream": True, "transcript_len": len(transcript)})
        return {"tool_calls": [], "claims": _claims("streamed")}, self.write_usage


def _ready_turn() -> dict[str, Any]:
    return {"tool_calls": [], "claims": None, "ready": True}


def test_ready_turn_runs_the_streamed_write_in_the_same_loop_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from policy_atlas.core import liveness

    recorded: list[tuple[str, str | None]] = []

    def _record(*, activity: str, section: str | None = None, **_counts: Any) -> None:
        recorded.append((activity, section))

    monkeypatch.setattr(liveness, "publish_progress", _record)
    backend = _ReadyThenStreamBackend([
        {"tool_calls": [{"tool": "lookup", "arguments": {}}], "claims": None},
        _ready_turn(),
    ])

    result = run_section_loop(
        backend,
        seed={},
        tools={"lookup": lambda _args: {}},
        turn_cap=6,
        section_line="Section 1 of 3 · Costs",
    )

    assert backend.calls == [
        {"seed": {}, "transcript_len": 0, "force_emit": False},
        {"seed": {}, "transcript_len": 1, "force_emit": False},
        {"stream": True, "transcript_len": 1},
    ]
    assert result["claims"] == _claims("streamed")
    assert result["turns_used"] == 2
    assert result["turn_cap_hit"] is False
    assert [activity for activity, _section in recorded] == ["Looking up sources", "Writing"]
    assert {section for _activity, section in recorded} == {"Section 1 of 3 · Costs"}


def test_ready_turn_and_write_usages_are_added_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ready_usage = TokenUsage(input=100, output=5, total=105, cached=90)
    write_usage = TokenUsage(input=110, output=400, total=510, cached=100, cache_write=10)

    class _Backend(_ReadyThenStreamBackend):
        def section_turn(
            self, seed: dict[str, Any], transcript: list[dict[str, Any]], *, force_emit: bool
        ) -> UsageResult[dict[str, Any]]:
            turn, _none = super().section_turn(seed, transcript, force_emit=force_emit)
            return turn, ready_usage

    backend = _Backend([_ready_turn()], write_usage=write_usage)

    result = run_section_loop(backend, seed={}, tools={})

    assert result["usage_totals"] == {
        "prompt": 210,
        "completion": 405,
        "total": 615,
        "cached": 190,
        "cache_write": 10,
        "reasoning": 0,
    }


def test_ready_turn_without_the_stream_method_uses_the_forced_tool() -> None:
    backend = ScriptedBackend([
        _ready_turn(),
        {"tool_calls": [], "claims": _claims("forced")},
    ])

    result = run_section_loop(backend, seed={}, tools={})

    assert [call["force_emit"] for call in backend.calls] == [False, True]
    assert result["claims"] == _claims("forced")
    assert result["turns_used"] == 1
    assert result["turn_cap_hit"] is False


def test_add_token_usage_sums_fields_and_keeps_unreported_ones_none() -> None:
    first = TokenUsage(input=10, output=None, total=10, cached=4)
    second = TokenUsage(input=5, output=3, total=8)

    assert add_token_usage(first, second) == TokenUsage(
        input=15, output=3, total=18, cached=4, cache_write=None, reasoning=None
    )
    assert add_token_usage(None, second) is second
    assert add_token_usage(first, None) is first
    assert add_token_usage(None, None) is None


def test_search_without_a_usable_query_reads_looking_up_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from policy_atlas.core import liveness

    recorded: list[str] = []
    monkeypatch.setattr(
        liveness, "publish_progress", lambda *, activity, **_rest: recorded.append(activity)
    )
    backend = ScriptedBackend([
        {"tool_calls": [{"tool": "search_chunks", "arguments": {"query": 7}}], "claims": None},
        {"tool_calls": [], "claims": _claims()},
    ])

    run_section_loop(backend, seed={}, tools={"search_chunks": lambda _args: {"chunks": []}})

    assert recorded == ["Looking up sources"]


def test_normalise_query_nfc() -> None:
    assert synthesis_tools.normalise_query("café") == "café"


def test_normalise_query_strips_control_and_format_characters() -> None:
    assert synthesis_tools.normalise_query("a​b\u0007c‮d") == "abcd"


def test_normalise_query_collapses_whitespace() -> None:
    assert synthesis_tools.normalise_query("  rent \n\t caps   now ") == "rent caps now"


def test_normalise_query_cuts_at_120_characters() -> None:
    assert synthesis_tools.normalise_query("q" * 300) == "q" * 120


def test_normalise_query_non_string_is_empty() -> None:
    assert synthesis_tools.normalise_query(None) == ""
    assert synthesis_tools.normalise_query(["housing"]) == ""


def _spread_scope(
    conn: Connection,
    chunks_per_doc: dict[str, int],
    *,
    chunk_chars: int = 40,
    description: str | None = None,
) -> _SeededScope:
    """Documents with the given chunk counts; earlier chunks rank higher."""
    docs: dict[str, dict[str, Any]] = {
        name: {
            "title": name.upper(),
            "origin": "uploaded",
            "primary_evidence_type": None,
            "text_basis": "full_text",
            "appraisal_tier": "3",
            "tags": [],
            "selected": False,
            **({"description": description} if description else {}),
        }
        for name in chunks_per_doc
    }
    chunks: dict[str, dict[str, Any]] = {}
    units: list[dict[str, Any]] = []
    rank = 0
    for name, count in chunks_per_doc.items():
        for sequence in range(1, count + 1):
            rank += 1
            chunk_name = f"{name}-chunk-{sequence:02d}"
            text = f"policy {chunk_name} " + "x" * max(0, chunk_chars - 30)
            chunks[chunk_name] = {"content": text, "sequence": sequence, "tss_id": name}
            units.append({
                "unit_id": f"unit-{rank:03d}",
                "chunk_id": chunk_name,
                "tss_id": name,
                "vector": _vector(1.0, rank / 100),
                "text": "policy",
            })
    return _scope(conn, docs, chunks, units)


def _spread_retriever(seeded: _SeededScope, *, spread: bool = True) -> ChunkRetriever:
    return ChunkRetriever(
        seeded.scope,
        embedder=FakeEmbedder({"policy": _vector(1.0)}),
        directive=SynthesisDirective(),
        reranker=PassThroughChunkReranker(),
        spread_documents=spread,
    )


def _docs_of(seeded: _SeededScope, results: Sequence[Mapping[str, Any]]) -> list[str]:
    return [seeded.names[str(r["tss_id"])] for r in results if "content" in r]


def test_report_retriever_spreads_passages_before_filling_from_one_document(
    conn: Connection,
) -> None:
    seeded = _spread_scope(conn, {"doc-a": 9, "doc-b": 1, "doc-c": 1})

    spread = _spread_retriever(seeded).search("policy")

    # Two from the top document, then the others, then the rest from the top one.
    assert _docs_of(seeded, spread) == ["doc-a", "doc-a", "doc-b", "doc-c"] + ["doc-a"] * 4


def test_chat_retriever_keeps_the_plain_cut_to_eight(conn: Connection) -> None:
    seeded = _spread_scope(conn, {"doc-a": 9, "doc-b": 1, "doc-c": 1})

    plain = _spread_retriever(seeded, spread=False).search("policy")

    assert _docs_of(seeded, plain) == ["doc-a"] * SYNTH_CHUNK_TOP_K
    assert all("description" not in r for r in plain)


def test_report_retriever_returns_a_full_result_from_a_single_document(
    conn: Connection,
) -> None:
    seeded = _spread_scope(conn, {"doc-a": 9})

    assert _docs_of(seeded, _spread_retriever(seeded).search("policy")) == (
        ["doc-a"] * SYNTH_CHUNK_TOP_K
    )


def test_report_search_with_a_document_filter_returns_a_full_result(
    conn: Connection,
) -> None:
    seeded = _spread_scope(conn, {"doc-a": 9, "doc-b": 3})
    tools = build_section_tools(
        retriever=_spread_retriever(seeded),
        findings_reader=None,
        lookup_reader=lambda args: {"kind": args["kind"], "result": {}},
    )

    result = tools["search_chunks"]({"query": "policy", "doc_ids": [seeded.ids["doc-a"]]})

    assert _docs_of(seeded, result["chunks"]) == ["doc-a"] * SYNTH_CHUNK_TOP_K


def test_report_passages_carry_the_first_sentence_of_the_stored_abstract(
    conn: Connection,
) -> None:
    task_id, _run_id = seed_task_and_run(conn)
    _snapshot_id, tss_id = seed_source(
        conn, task_id, {"abstract": "Abstract. Speed limits cut injuries. More detail."}
    )
    seeded = _spread_scope(conn, {str(tss_id): 1})

    [passage] = _spread_retriever(seeded).search("policy")

    assert passage["description"] == "Speed limits cut injuries."


def test_report_search_drops_passages_already_returned_before_the_cut(
    conn: Connection,
) -> None:
    seeded = _spread_scope(conn, {f"doc-{i:02d}": 2 for i in range(6)})
    tools = build_section_tools(
        retriever=_spread_retriever(seeded),
        findings_reader=None,
        lookup_reader=lambda args: {"kind": args["kind"], "result": {}},
    )

    first = tools["search_chunks"]({"query": "policy"})["chunks"]
    second = tools["search_chunks"]({"query": "policy"})["chunks"]

    third = tools["search_chunks"]({"query": "policy"})

    first_ids = {c["chunk_record_id"] for c in first}
    assert len(first) == SYNTH_CHUNK_TOP_K
    assert len(second) == 12 - SYNTH_CHUNK_TOP_K
    assert all("content" in c for c in second)
    assert first_ids.isdisjoint(c["chunk_record_id"] for c in second)
    # Nothing new is told apart from nothing found.
    assert third["chunks"] == []
    assert third["already_returned"] == 12


def test_section_budget_lets_a_third_search_return_full_passages(conn: Connection) -> None:
    seeded = _spread_scope(conn, {f"doc-{i:02d}": 2 for i in range(12)}, chunk_chars=1_500)
    tools = build_section_tools(
        retriever=_spread_retriever(seeded),
        findings_reader=None,
        lookup_reader=lambda args: {"kind": args["kind"], "result": {}},
    )

    results = [tools["search_chunks"]({"query": "policy"}) for _ in range(3)]

    assert [sum("content" in c for c in r["chunks"]) for r in results] == [8, 8, 8]
    assert not any(r["truncated"] for r in results)
