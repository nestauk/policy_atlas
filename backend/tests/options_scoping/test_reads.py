"""The reads module: numbered lines, the first read, and the analysts' tools."""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from openai.types.responses import EasyInputMessageParam
from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core import events, liveness
from policy_atlas.core.embeddings import NO_EMBEDDING_KEY
from policy_atlas.core.inference import StubEchoProvider
from policy_atlas.core.openai_client import AnswerCutOff
from policy_atlas.core.schema import chunk, document_read, source_snapshot, task_source_snapshot
from policy_atlas.core.usage import TokenUsage
from policy_atlas.evidence_search.sourcing import ingest_full_text as ingest_full_text_module
from policy_atlas.evidence_search.sourcing.ingest_full_text import (
    IngestFullTextContext,
    ingest_full_text_sources,
)
from policy_atlas.evidence_search.sourcing.ingest_queue import SendResult
from policy_atlas.options_scoping.assess.first_read import landed_reader
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads import first_read as first_read_module
from policy_atlas.options_scoping.reads.first_read import chosen_documents, first_read_scope
from policy_atlas.options_scoping.reads.first_read_prompt import FirstReadWire, ReadNote
from policy_atlas.options_scoping.reads.handles import document_handle, resolve_handle
from policy_atlas.options_scoping.reads.lines import (
    LINE_WIDTH,
    ChunkPart,
    chunks_for_range,
    document_text,
)
from policy_atlas.options_scoping.reads.reads_backend import StubReadsBackend
from policy_atlas.options_scoping.reads.tools import DocumentTools
from policy_atlas.runtime.harness import run_harness
from policy_atlas.runtime.run_spec import Plan, compile
from policy_atlas.runtime.step_io import StepIO
from tests.helpers import now, seed_screening_result, seed_task_and_run, seed_walk
from tests.runtime.test_baseline_gate import scoping_plan
from tests.runtime.test_runner import _cleanup

# --- numbered lines -----------------------------------------------------------


def _chunk(sequence: int, content: str, heading_path: list[str] | None = None) -> Any:
    locator = {"heading_path": heading_path} if heading_path is not None else {}
    return SimpleNamespace(
        chunk_id=uuid.uuid4(), sequence=sequence, content=content, locator=locator
    )


_LONG = " ".join(f"word{i:03d}" for i in range(60))  # 479 characters, one line


def _document(*chunks: Any) -> Any:
    return document_text(
        task_source_snapshot_id=uuid.uuid4(),
        snapshot_id=uuid.uuid4(),
        text_kind="full text",
        chunks=list(chunks),
    )


def test_a_line_range_across_a_chunk_boundary_maps_to_each_chunk() -> None:
    first = _chunk(1, "First line.\n\nSecond line of the first chunk.")
    second = _chunk(2, "Opening of the second chunk.\nIts last line.")
    doc = _document(second, first)  # any order: the sequence decides

    assert [line.text for line in doc.lines] == [
        "First line.",
        "Second line of the first chunk.",
        "Opening of the second chunk.",
        "Its last line.",
    ]
    assert chunks_for_range(doc, 2, 3) == [
        ChunkPart(first.chunk_id, "Second line of the first chunk."),
        ChunkPart(second.chunk_id, "Opening of the second chunk."),
    ]


def test_a_heading_held_only_in_the_locator_is_its_own_line_in_no_chunk() -> None:
    intro = _chunk(1, "Body of the introduction.", ["Report", "Introduction"])
    table = _chunk(2, "| cost | 12 |", ["Report", "Introduction"])
    costs = _chunk(3, "Costs were high.", ["Report", "Costs"])
    doc = _document(intro, table, costs)

    assert [(line.text, line.chunk_id) for line in doc.lines] == [
        ("Report", None),
        ("Introduction", None),
        ("Body of the introduction.", intro.chunk_id),
        ("| cost | 12 |", table.chunk_id),
        ("Costs", None),
        ("Costs were high.", costs.chunk_id),
    ]
    assert chunks_for_range(doc, 1, 2) == []
    assert chunks_for_range(doc, 5, 6) == [ChunkPart(costs.chunk_id, "Costs were high.")]


def test_a_long_line_is_wrapped_at_words_and_maps_back_to_its_exact_text() -> None:
    long = _chunk(1, _LONG)
    doc = _document(long)

    assert len(doc.lines) == 3
    assert all(len(line.text) <= LINE_WIDTH for line in doc.lines)
    assert " ".join(line.text for line in doc.lines) == _LONG
    assert all(not line.text.startswith(" ") and not line.text.endswith(" ") for line in doc.lines)
    assert chunks_for_range(doc, 1, 3) == [ChunkPart(long.chunk_id, _LONG)]
    assert chunks_for_range(doc, 2, 2)[0].text == doc.lines[1].text


# --- seeding ------------------------------------------------------------------


def _scoping_walk(conn: Connection) -> tuple[uuid.UUID, Any]:
    task_id, _ = seed_task_and_run(conn)
    walk = seed_walk(
        conn,
        task_id,
        purpose="baseline",
        plan_payload=scoping_plan().model_dump(mode="json"),
        with_run=True,
    )
    return task_id, walk


def _document_row(
    conn: Connection,
    task_id: uuid.UUID,
    walk: Any,
    contents: list[str],
    *,
    title: str = "A document",
    backend: str = "openalex",
) -> uuid.UUID:
    """One acquired document whose envelope holds ``contents`` as chunks, screened in."""
    snapshot_id, tss_id = uuid.uuid4(), uuid.uuid4()
    conn.execute(
        source_snapshot.insert().values(
            source_snapshot_id=snapshot_id,
            content_hash=str(uuid.uuid4()),
            text_basis="abstract_only",
            source_locator=f"https://example.org/{snapshot_id}",
            metadata={
                "title": title,
                "year": 2024,
                "abstract": " ".join(contents),
                "backend": backend,
            },
            created_at=now(),
        )
    )
    for sequence, content in enumerate(contents, start=1):
        conn.execute(
            chunk.insert().values(
                chunk_id=uuid.uuid4(),
                source_snapshot_id=snapshot_id,
                sequence=sequence,
                content=content,
                content_hash=str(uuid.uuid4()),
                locator={"sequence": sequence},
                segmentation_policy="metadata_envelope_v1",
                created_at=now(),
            )
        )
    conn.execute(
        task_source_snapshot.insert().values(
            task_source_snapshot_id=tss_id,
            task_id=task_id,
            source_snapshot_id=snapshot_id,
            origin="acquired",
            run_id=walk.run_id,
            ingested_at=now(),
        )
    )
    seed_screening_result(conn, task_id, walk.run_id, walk.scope_id, tss_id)
    return tss_id


def test_past_the_read_limit_a_policy_document_is_chosen_before_a_paper_at_equal_confidence(
    conn: Connection,
) -> None:
    task_id, walk = _scoping_walk(conn)
    # Research papers first in id order would win a tie broken by id alone.
    papers = sorted(_document_row(conn, task_id, walk, ["A paper."]) for _ in range(3))
    policy = _document_row(conn, task_id, walk, ["A policy."], backend="overton")

    chosen = chosen_documents(conn, task_id=task_id, scope_id=walk.scope_id, limit=2)

    assert chosen[0] == policy
    assert chosen[1] == papers[0]


def _first_read(conn: Connection, task_id: uuid.UUID, walk: Any, backend: StubReadsBackend) -> Any:
    return first_read_scope(
        StepIO.over_connection(conn, task_id=task_id, run_id=walk.run_id),
        task_id=task_id,
        run_id=walk.run_id,
        context=ScopeContext(scope_id=walk.scope_id, intent="baseline", context={}),
        backend=backend,
    )


def _reads(conn: Connection, task_id: uuid.UUID, purpose: str) -> list[Any]:
    return list(
        conn.execute(
            select(document_read)
            .where(document_read.c.task_id == task_id)
            .where(document_read.c.purpose == purpose)
        )
    )


def _wire(notes: list[ReadNote]) -> FirstReadWire:
    return FirstReadWire(
        card="A council report on bus fares.",
        kind="statistics_or_audit",
        publisher_kind="government",
        schemes=[],
        notes=notes,
        outline=[],
    )


def _note(line_from: int, line_to: int) -> ReadNote:
    return ReadNote(
        topic="problem", note="A note.", basis="measured", line_from=line_from, line_to=line_to
    )


# --- the first read -----------------------------------------------------------


def test_a_note_whose_range_runs_past_the_text_is_dropped_and_counted(conn: Connection) -> None:
    task_id, walk = _scoping_walk(conn)
    tss_id = _document_row(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    backend = StubReadsBackend(lambda _messages: _wire([_note(1, 1), _note(1, 2), _note(2, 1)]))

    summary = _first_read(conn, task_id, walk, backend)

    (row,) = _reads(conn, task_id, "first_read")
    assert [note["quote"] for note in row.content["notes"]] == [
        "Fares rose by 12 percent in 2023."
    ]
    assert row.content["notes_out_of_range"] == 2
    assert summary["notes_out_of_range"] == 2
    card = conn.execute(
        select(task_source_snapshot.c.card).where(
            task_source_snapshot.c.task_source_snapshot_id == tss_id
        )
    ).scalar_one()
    assert card == "A council report on bus fares."


def test_a_note_is_stored_with_the_quote_taken_from_its_lines(conn: Connection) -> None:
    task_id, walk = _scoping_walk(conn)
    _document_row(
        conn, task_id, walk, ["Bus use fell.", "Fares rose by  12 percent\nin 2023.", "End."]
    )
    backend = StubReadsBackend(lambda _messages: _wire([_note(2, 3)]))

    _first_read(conn, task_id, walk, backend)

    (row,) = _reads(conn, task_id, "first_read")
    (note,) = row.content["notes"]
    assert (note["line_from"], note["line_to"]) == (2, 3)
    assert note["quote"] == "Fares rose by 12 percent in 2023."


def test_a_note_pointing_to_more_than_eight_lines_keeps_its_range_and_quotes_the_first_eight(
    conn: Connection,
) -> None:
    task_id, walk = _scoping_walk(conn)
    _document_row(conn, task_id, walk, [f"Line {i}." for i in range(1, 13)])
    backend = StubReadsBackend(lambda _messages: _wire([_note(2, 12)]))

    _first_read(conn, task_id, walk, backend)

    (row,) = _reads(conn, task_id, "first_read")
    (note,) = row.content["notes"]
    assert (note["line_from"], note["line_to"]) == (2, 12)
    assert note["quote"] == " ".join(f"Line {i}." for i in range(2, 10))


def test_a_second_run_makes_no_second_first_read(conn: Connection) -> None:
    task_id, walk = _scoping_walk(conn)
    _document_row(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    backend = StubReadsBackend()

    _first_read(conn, task_id, walk, backend)
    second = _first_read(conn, task_id, walk, backend)

    assert len(_reads(conn, task_id, "first_read")) == 1
    assert len(backend.calls) == 1
    assert (second["read"], second["already_read"]) == (0, 1)


def test_a_first_read_outlasts_a_later_failure_of_the_step(engine: Engine) -> None:
    task_id: uuid.UUID | None = None
    try:
        with engine.begin() as conn:
            task_id, walk = _scoping_walk(conn)
            tss_id = _document_row(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
        backend = StubReadsBackend(lambda _messages: _wire([]))
        context = ScopeContext(scope_id=walk.scope_id, intent="baseline", context={})

        with pytest.raises(RuntimeError), engine.begin() as conn:
            first_read_scope(
                StepIO.over_connection(conn, task_id=task_id, run_id=walk.run_id),
                task_id=task_id,
                run_id=walk.run_id,
                context=context,
                backend=backend,
                connect=engine.begin,
            )
            raise RuntimeError("the step failed after the reads")

        with engine.connect() as conn:
            assert len(_reads(conn, task_id, "first_read")) == 1
            card = conn.execute(
                select(task_source_snapshot.c.card).where(
                    task_source_snapshot.c.task_source_snapshot_id == tss_id
                )
            ).scalar_one()
            assert card == "A council report on bus fares."
            rerun = _first_read(conn, task_id, walk, backend)
        assert (rerun["read"], rerun["already_read"]) == (0, 1)
    finally:
        _cleanup(engine, task_id)


def test_a_document_another_walk_read_during_the_step_is_not_stored_twice(
    engine: Engine,
) -> None:
    task_id: uuid.UUID | None = None
    try:
        with engine.begin() as conn:
            task_id, walk = _scoping_walk(conn)
            raced = _document_row(conn, task_id, walk, ["Read by another walk meanwhile."])
            _document_row(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])

        def answer(messages: list[EasyInputMessageParam]) -> FirstReadWire:
            if "another walk" in str(messages[-1]["content"]):
                with engine.begin() as other:
                    other.execute(
                        document_read.insert().values(
                            document_read_id=uuid.uuid4(),
                            task_id=task_id,
                            task_source_snapshot_id=raced,
                            purpose="first_read",
                            step="first_read",
                            prompt_version="another walk",
                            line_policy="another walk",
                            created_at=now(),
                        )
                    )
                    other.execute(
                        task_source_snapshot.update()
                        .where(task_source_snapshot.c.task_source_snapshot_id == raced)
                        .values(card="The other walk's card.")
                    )
            return _wire([])

        with engine.connect() as conn:
            summary = first_read_scope(
                StepIO.over_connection(conn, task_id=task_id, run_id=walk.run_id),
                task_id=task_id,
                run_id=walk.run_id,
                context=ScopeContext(scope_id=walk.scope_id, intent="baseline", context={}),
                backend=StubReadsBackend(answer),
                connect=engine.begin,
            )
            rows = _reads(conn, task_id, "first_read")
            card = conn.execute(
                select(task_source_snapshot.c.card).where(
                    task_source_snapshot.c.task_source_snapshot_id == raced
                )
            ).scalar_one()

        assert (summary["read"], summary["already_read"]) == (1, 1)
        assert len(rows) == 2
        assert [row.prompt_version for row in rows if row.task_source_snapshot_id == raced] == [
            "another walk"
        ]
        assert card == "The other walk's card."
    finally:
        _cleanup(engine, task_id)


def test_a_failed_call_is_counted_and_the_other_documents_are_read(conn: Connection) -> None:
    task_id, walk = _scoping_walk(conn)
    _document_row(conn, task_id, walk, ["This document cannot be read."])
    _document_row(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])

    def answer(messages: list[EasyInputMessageParam]) -> FirstReadWire:
        if "cannot be read" in str(messages[-1]["content"]):
            raise RuntimeError("provider down")
        return _wire([])

    summary = _first_read(conn, task_id, walk, StubReadsBackend(answer))

    assert (summary["read"], summary["failed"]) == (1, 1)
    assert len(_reads(conn, task_id, "first_read")) == 1


def test_a_first_read_cut_off_at_the_output_limit_is_counted_failed_and_named(
    conn: Connection,
) -> None:
    task_id, walk = _scoping_walk(conn)
    _document_row(conn, task_id, walk, ["A very long report."], title="Healthy weight")
    _document_row(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])

    def answer(messages: list[EasyInputMessageParam]) -> FirstReadWire:
        if "A very long report." in str(messages[-1]["content"]):
            raise AnswerCutOff("first_read")
        return _wire([])

    summary = _first_read(conn, task_id, walk, StubReadsBackend(answer))

    assert (summary["read"], summary["failed"]) == (1, 1)
    assert summary["failed_documents"] == ["Healthy weight"]


def test_document_text_holding_template_braces_reaches_the_model_unchanged(
    conn: Connection,
) -> None:
    task_id, walk = _scoping_walk(conn)
    text = "Raise the {{levy}} for {name} by {0} and {}."
    _document_row(conn, task_id, walk, [text], title="The {title} {{report}}")
    backend = StubReadsBackend()

    _first_read(conn, task_id, walk, backend)

    (messages,) = backend.calls
    assert f"1| {text}" in messages[-1]["content"]
    assert "The {title} {{report}}" in messages[-1]["content"]


# --- the first read as documents land -----------------------------------------


class _LandingQueue:
    """A queue whose documents land one at a time, one at each poll wait.

    Landing writes a final status on its own committed transaction, as a fetch
    worker does. ``at_wait`` runs a check before the n-th wait's landing.
    """

    stage_deadline_s = 600.0

    def __init__(self, engine: Engine, order: list[uuid.UUID]) -> None:
        self.engine = engine
        self.order = order
        self.waits = 0
        self.at_wait: dict[int, Any] = {}

    def send(self, messages: Any, *, group_id: str | None = None) -> SendResult:
        return SendResult(sent=[m["link_row_id"] for m in messages])

    def clock(self) -> float:
        return float(self.waits)

    def sleep(self, _seconds: float) -> None:
        self.waits += 1
        if self.waits in self.at_wait:
            self.at_wait[self.waits]()
        if self.waits <= len(self.order):
            with self.engine.begin() as c:
                c.execute(
                    task_source_snapshot.update()
                    .where(
                        task_source_snapshot.c.task_source_snapshot_id
                        == self.order[self.waits - 1]
                    )
                    .values(full_text_status="fetch_failed", full_text_error="paywall")
                )


class _PricedReads(StubReadsBackend):
    """The stub reads backend, with a token count on each first read."""

    def first_read(self, messages: list[EasyInputMessageParam]) -> Any:
        wire, _ = super().first_read(messages)
        return wire, TokenUsage(prompt=100, completion=10, total=110)


def _landing_walk(engine: Engine, n: int) -> tuple[uuid.UUID, Any, list[uuid.UUID]]:
    """A committed baseline walk with no embedding and ``n`` screened-in documents."""
    with engine.begin() as conn:
        task_id, _ = seed_task_and_run(conn)
        walk = seed_walk(
            conn,
            task_id,
            purpose="baseline",
            plan_payload=scoping_plan().model_dump(mode="json"),
            context={NO_EMBEDDING_KEY: True},
            with_run=True,
        )
        docs = [
            _document_row(conn, task_id, walk, [f"Document {i}: fares rose by {i} percent."])
            for i in range(n)
        ]
    return task_id, walk, docs


def _ingest_with_reader(
    engine: Engine, task_id: uuid.UUID, walk: Any, queue: _LandingQueue, backend: Any
) -> dict[str, Any]:
    context = ScopeContext(
        scope_id=walk.scope_id, intent="baseline", context={NO_EMBEDDING_KEY: True}
    )
    with engine.connect() as conn:
        reader = landed_reader(
            conn, task_id=task_id, run_id=walk.run_id, context=context, backend=backend,
            connect=engine.begin,
        )
        summary = ingest_full_text_sources(
            StepIO.over_connection(conn, task_id=task_id, run_id=walk.run_id),
            task_id=task_id,
            run_id=walk.run_id,
            context=IngestFullTextContext(
                scope_id=walk.scope_id, intent="baseline", context=context.context
            ),
            fetcher=None,  # type: ignore[arg-type]  # the queue never fetches
            queue=queue,
            connect=engine.begin,
            poll_interval_s=1.0,
            clock=queue.clock,
            sleep=queue.sleep,
            reader=reader,
        )
        conn.commit()
    return summary


def _wait_for_read(engine: Engine, task_id: uuid.UUID, tss_id: uuid.UUID) -> bool:
    for _ in range(200):
        with engine.connect() as conn:
            rows = _reads(conn, task_id, "first_read")
        if any(row.task_source_snapshot_id == tss_id for row in rows):
            return True
        time.sleep(0.05)
    return False


def test_a_landed_document_is_read_before_the_fetch_stage_returns(engine: Engine) -> None:
    task_id: uuid.UUID | None = None
    try:
        task_id, walk, docs = _landing_walk(engine, 2)
        queue = _LandingQueue(engine, docs)
        seen: list[bool] = []
        # The first document lands at the first wait; at the second wait the
        # second has not landed and the stage is still polling.
        queue.at_wait[2] = lambda: seen.append(_wait_for_read(engine, task_id, docs[0]))

        summary = _ingest_with_reader(engine, task_id, walk, queue, StubReadsBackend())

        assert seen == [True]
        assert summary["first_read"]["read"] == 2
        assert summary["fetch_failed"] == 2
    finally:
        _cleanup(engine, task_id)


def test_a_failed_fetch_stage_drops_the_reads_still_waiting(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id: uuid.UUID | None = None
    release = threading.Event()
    three_submitted = threading.Event()
    failed = threading.Event()
    submitted: list[object] = []
    calls_after_failure: list[bool] = []

    class _Pool(ThreadPoolExecutor):
        # Cancels the waiting reads before the running one may finish, so no
        # worker can pick up a waiting read in between.
        def submit(self, fn: Any, /, *args: Any, **kwargs: Any) -> Any:
            submitted.append(fn)
            if len(submitted) == 3:
                three_submitted.set()
            return super().submit(fn, *args, **kwargs)

        def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
            super().shutdown(wait=False, cancel_futures=cancel_futures)
            release.set()
            super().shutdown(wait=wait)

    monkeypatch.setattr(first_read_module, "FIRST_READ_WIDTH", 1)
    monkeypatch.setattr(first_read_module, "ThreadPoolExecutor", _Pool)

    def answer(_messages: list[EasyInputMessageParam]) -> FirstReadWire:
        calls_after_failure.append(failed.is_set())
        assert release.wait(30)
        return _wire([])

    def fail_the_stage() -> None:
        assert three_submitted.wait(30)
        failed.set()
        raise RuntimeError("the fetch stage failed")

    try:
        task_id, walk, docs = _landing_walk(engine, 4)
        queue = _LandingQueue(engine, docs)
        # Three documents have landed and been handed over; one read runs, two wait.
        queue.at_wait[4] = fail_the_stage

        with pytest.raises(RuntimeError, match="the fetch stage failed"):
            _ingest_with_reader(engine, task_id, walk, queue, StubReadsBackend(answer))

        assert calls_after_failure == [False]
    finally:
        _cleanup(engine, task_id)


def test_the_landed_reader_publishes_no_progress_line_of_its_own(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id: uuid.UUID | None = None
    lines: list[str] = []
    monkeypatch.setattr(
        liveness, "publish_progress", lambda **kwargs: lines.append(kwargs["activity"])
    )
    monkeypatch.setattr(
        ingest_full_text_module, "publish_progress", lambda **kwargs: lines.append("ingest")
    )
    try:
        task_id, walk, docs = _landing_walk(engine, 2)

        summary = _ingest_with_reader(
            engine, task_id, walk, _LandingQueue(engine, docs), StubReadsBackend()
        )

        assert summary["first_read"]["read"] == 2
        assert lines and set(lines) == {"ingest"}
    finally:
        _cleanup(engine, task_id)


def test_after_early_reads_the_step_reads_each_document_once_and_counts_them_read(
    engine: Engine,
) -> None:
    task_id: uuid.UUID | None = None
    try:
        task_id, walk, docs = _landing_walk(engine, 2)
        backend = StubReadsBackend()
        _ingest_with_reader(engine, task_id, walk, _LandingQueue(engine, docs), backend)

        with engine.connect() as conn:
            summary = _first_read(conn, task_id, walk, backend)
            rows = _reads(conn, task_id, "first_read")

        assert sorted(r.task_source_snapshot_id for r in rows) == sorted(docs)
        assert (summary["read"], summary["already_read"]) == (0, 2)
        assert len(backend.calls) == 2
    finally:
        _cleanup(engine, task_id)


def test_the_fetch_stage_summary_carries_the_early_reads_usage(engine: Engine) -> None:
    task_id: uuid.UUID | None = None
    try:
        task_id, walk, docs = _landing_walk(engine, 2)

        summary = _ingest_with_reader(
            engine, task_id, walk, _LandingQueue(engine, docs), _PricedReads()
        )

        assert summary["usage_totals"]["prompt"] == 200
        assert summary["usage_totals"]["total"] == 220
    finally:
        _cleanup(engine, task_id)


def test_a_document_whose_early_read_failed_is_not_read_again_by_the_step(
    engine: Engine,
) -> None:
    task_id: uuid.UUID | None = None
    try:
        task_id, walk, docs = _landing_walk(engine, 2)

        def answer(messages: list[EasyInputMessageParam]) -> FirstReadWire:
            if "Document 0" in str(messages[-1]["content"]):
                raise RuntimeError("provider down")
            return _wire([])

        stage = _ingest_with_reader(
            engine, task_id, walk, _LandingQueue(engine, docs), StubReadsBackend(answer)
        )
        with engine.begin() as conn:  # as the runner records the stage's end
            events.append(
                conn, task_id=task_id, run_id=walk.run_id, event_type="component.completed",
                payload={"component": "ingest_full_text", **stage},
            )
        backend = StubReadsBackend()
        with engine.connect() as conn:
            summary = _first_read(conn, task_id, walk, backend)

        assert stage["first_read"]["failed"] == 1
        assert backend.calls == []
        assert (summary["read"], summary["already_read"], summary["failed"]) == (0, 1, 1)
        assert summary["failed_documents"] == ["A document"]
    finally:
        _cleanup(engine, task_id)


def test_a_reader_error_leaves_the_fetch_stage_counts_and_statuses_unchanged(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id: uuid.UUID | None = None

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("the reader's load failed")

    monkeypatch.setattr(first_read_module, "load_documents", broken)
    try:
        task_id, walk, docs = _landing_walk(engine, 2)

        summary = _ingest_with_reader(
            engine, task_id, walk, _LandingQueue(engine, docs), StubReadsBackend()
        )

        assert (summary["eligible"], summary["attempted"]) == (2, 2)
        assert (summary["fetch_failed"], summary["by_reason"]) == (2, {"paywall": 2})
        assert summary["first_read"]["read"] == 0
        with engine.connect() as conn:
            statuses = conn.execute(
                select(task_source_snapshot.c.full_text_status).where(
                    task_source_snapshot.c.task_source_snapshot_id.in_(docs)
                )
            ).scalars().all()
        assert statuses == ["fetch_failed", "fetch_failed"]
    finally:
        _cleanup(engine, task_id)


# --- the tools ----------------------------------------------------------------


def _tools(conn: Connection, task_id: uuid.UUID, held: set[uuid.UUID]) -> DocumentTools:
    return DocumentTools(
        db=conn,
        task_id=task_id,
        held=frozenset(held),
        purpose="analyst",
        step="baseline_analyst",
        prompt_version="analyst_v1",
    )


def test_no_tool_reads_a_document_of_another_task(conn: Connection) -> None:
    task_id, walk = _scoping_walk(conn)
    other_task, other_walk = _scoping_walk(conn)
    own = _document_row(conn, task_id, walk, ["Own text about buses."])
    foreign = _document_row(conn, other_task, other_walk, ["Foreign text about trams."])
    tools = _tools(conn, task_id, {own, foreign})  # even when the caller lists it
    handle = document_handle(foreign)

    assert "error" in tools.read_lines(handle, 1, 1)
    assert "error" in tools.document_notes(handle)
    assert tools.search_text("trams")["total"] == 0
    assert [d["document"] for d in tools.catalogue()["documents"]] == [document_handle(own)]
    assert resolve_handle(conn, task_id=task_id, handle=handle) is None
    assert tools.read_lines(document_handle(own), 1, 1)["lines"] == "1| Own text about buses."
    assert _reads(conn, other_task, "analyst") == []


def test_a_line_read_is_stored_with_its_range_and_purpose(conn: Connection) -> None:
    task_id, walk = _scoping_walk(conn)
    own = _document_row(conn, task_id, walk, ["One.", "Two.", "Three."])
    tools = _tools(conn, task_id, {own})

    result = tools.read_lines(document_handle(own).lower(), 2, 3)

    assert result["lines"] == "2| Two.\n3| Three."
    (row,) = _reads(conn, task_id, "analyst")
    assert (row.task_source_snapshot_id, row.line_from, row.line_to) == (own, 2, 3)
    assert (row.line_policy, row.content, row.step) == ("lines_v1", None, "baseline_analyst")


def test_search_finds_a_phrase_across_a_line_break_with_the_lines_around_it(
    conn: Connection,
) -> None:
    task_id, walk = _scoping_walk(conn)
    own = _document_row(conn, task_id, walk, ["Intro.\nThe bus\nfare cap held.\nEnd."])

    result = _tools(conn, task_id, {own}).search_text("BUS fare")

    assert result["total"] == 1
    (hit,) = result["hits"]
    assert (hit["document"], hit["line"]) == (document_handle(own), 2)
    assert hit["lines"] == "1| Intro.\n2| The bus\n3| fare cap held.\n4| End."


def test_two_search_hits_five_lines_apart_give_an_analyst_one_window_with_every_line_once(
    conn: Connection,
) -> None:
    task_id, walk = _scoping_walk(conn)
    lines = [f"Line {n}." for n in range(1, 13)]
    lines[2], lines[7] = "The fare cap.", "A fare rise."
    own = _document_row(conn, task_id, walk, ["\n".join(lines)])

    result = _tools(conn, task_id, {own}).search_text("fare")

    (hit,) = result["hits"]
    assert result["total"] == 2
    assert (hit["line"], hit["also_at"]) == (3, [8])
    assert hit["lines"] == "\n".join(f"{n}| {lines[n - 1]}" for n in range(1, 11))


def test_search_hits_five_lines_apart_stay_two_windows_for_chat(conn: Connection) -> None:
    task_id, walk = _scoping_walk(conn)
    lines = [f"Line {n}." for n in range(1, 13)]
    lines[2], lines[7] = "The fare cap.", "A fare rise."
    own = _document_row(conn, task_id, walk, ["\n".join(lines)])
    tools = replace(_tools(conn, task_id, {own}), purpose="chat")

    result = tools.search_text("fare")

    assert [hit["line"] for hit in result["hits"]] == [3, 8]


def test_notes_give_an_analyst_the_quotes_without_the_card_and_chat_the_card(
    conn: Connection,
) -> None:
    task_id, walk = _scoping_walk(conn)
    own = _document_row(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    _first_read(conn, task_id, walk, StubReadsBackend())
    analyst = _tools(conn, task_id, {own})

    for_analyst = analyst.document_notes(document_handle(own))
    for_chat = replace(analyst, purpose="chat").document_notes(document_handle(own))

    assert "card" not in for_analyst
    assert [note["quote"] for note in for_analyst["notes"]] == [
        "Fares rose by 12 percent in 2023."
    ]
    assert for_chat["card"] == "Stub card."
    assert for_chat["notes"] == for_analyst["notes"]


def test_search_refuses_too_few_letters_and_too_many_words(conn: Connection) -> None:
    task_id, walk = _scoping_walk(conn)
    own = _document_row(conn, task_id, walk, ["The bus fare cap held."])
    tools = _tools(conn, task_id, {own})

    assert "error" in tools.search_text("e")
    assert "error" in tools.search_text("a b c d e f g h i")


def test_the_notes_tool_gives_a_first_read_note_with_the_quote_from_its_lines(
    conn: Connection,
) -> None:
    task_id, walk = _scoping_walk(conn)
    own = _document_row(conn, task_id, walk, ["Bus use fell.", "Fares rose\nby 12 percent."])
    _first_read(conn, task_id, walk, StubReadsBackend(lambda _messages: _wire([_note(2, 3)])))

    notes = _tools(conn, task_id, {own}).document_notes(document_handle(own))

    (note,) = notes["notes"]
    assert (note["quote"], note["line_from"], note["line_to"]) == (
        "Fares rose by 12 percent.", 2, 3
    )


def test_notes_of_a_document_with_no_first_read_are_its_numbered_abstract(
    conn: Connection,
) -> None:
    task_id, walk = _scoping_walk(conn)
    own = _document_row(conn, task_id, walk, ["Title line.", "Abstract line."])

    notes = _tools(conn, task_id, {own}).document_notes(document_handle(own))

    assert notes["abstract"] == "1| Title line.\n2| Abstract line."


def test_the_harness_runs_the_first_read_step_on_the_reads_backend(conn: Connection) -> None:
    task_id, walk = _scoping_walk(conn)
    _document_row(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    backend = StubReadsBackend()

    outcome = run_harness(
        conn,
        config=compile(Plan(component="first_read", evidence_scope_id=walk.scope_id)),
        task_id=task_id,
        run_id=walk.run_id,
        provider=StubEchoProvider(),
        reads_backend=backend,
    )

    assert outcome["error"] is None
    assert outcome["summary"] is not None
    assert outcome["summary"]["read"] == 1
    assert len(backend.calls) == 1
