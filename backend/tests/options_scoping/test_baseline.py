"""The baseline chain: search plan, measures ledger, five papers and the one writer."""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

import httpx
import openai
import pytest
from openai.types.chat import ChatCompletionMessageParam
from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.read_models.repository import artefact_out
from policy_atlas.core.schema import (
    annotation,
    baseline_driver,
    baseline_measure,
    baseline_power,
    block,
    chunk,
    document_read,
    evidence_scope,
    scoping_paper,
    source_snapshot,
    synthesis_result,
    task_source_snapshot,
)
from policy_atlas.evidence_search.synthesis.grounding_judge import (
    ENVELOPE_VERSION,
    StubGroundingJudgeBackend,
    build_judge_messages,
)
from policy_atlas.evidence_search.synthesis.section_prompt import SummaryJudgeWire
from policy_atlas.evidence_search.synthesis.synthesis_backend import StubSynthesisBackend
from policy_atlas.options_scoping.assess.page_prompt import OPTION_PAGE_SYSTEM_PROMPT
from policy_atlas.options_scoping.assess.report_prompt import SCOPING_REPORT_SYSTEM_PROMPT
from policy_atlas.options_scoping.baseline.analyst_prompt import (
    BASELINE_PAPER_QUESTIONS,
    InPlacePaperWire,
)
from policy_atlas.options_scoping.baseline.analysts import baseline_analysts_scope, stored_papers
from policy_atlas.options_scoping.baseline.ledger import (
    apply_merge,
    insert_measures,
    measures_ledger_scope,
)
from policy_atlas.options_scoping.baseline.ledger_prompt import (
    MeasureRow,
    MeasuresLedgerWire,
    MeasuresMergeWire,
)
from policy_atlas.options_scoping.baseline.search_plan import baseline_search_plan_scope
from policy_atlas.options_scoping.baseline.search_plan_prompt import BaselineSearchPlanWire
from policy_atlas.options_scoping.baseline.text import baseline_full_text
from policy_atlas.options_scoping.baseline.write import baseline_write_scope
from policy_atlas.options_scoping.baseline.write_prompt import (
    BASELINE_SECTIONS,
    BASELINE_WRITE_SYSTEM_PROMPT,
    BaselineWire,
    DriverLink,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.analyst import RAN_OUT_PARAGRAPH, run_analyst
from policy_atlas.options_scoping.reads.analyst_prompt import (
    ANALYST_LAST_TURN,
    AnalystBrief,
    AnalystPaperWire,
)
from policy_atlas.options_scoping.reads.first_read import first_read_scope
from policy_atlas.options_scoping.reads.handles import document_handle
from policy_atlas.options_scoping.reads.limits import ANALYST_CALLS_PER_TURN, READ_LINES_MAX
from policy_atlas.options_scoping.reads.reads_backend import (
    AnalystTurn,
    OpenAIReadsBackend,
    StubReadsBackend,
)
from policy_atlas.options_scoping.reads.repair_prompt import SummaryRepairWire, WrittenRepairWire
from policy_atlas.options_scoping.reads.tools import DocumentTools
from policy_atlas.options_scoping.reads.write import (
    SCOPING_ENVELOPE_VERSION,
    WriteFailed,
    number_in_text,
    numbers_in,
)
from policy_atlas.runtime.capability_registry import OPTIONS_SCOPING, spec_for
from policy_atlas.runtime.scoping_plan import BASELINE_CONFIRM, compose_scoping
from policy_atlas.runtime.steering import PausePoint
from tests.helpers import (
    now,
    seed_screening_result,
    seed_task_and_run,
    seed_walk,
    structured_response,
    tool_call_response,
)
from tests.runtime.test_baseline_gate import scoping_plan
from tests.runtime.test_runner import _cleanup

# --- seeding ------------------------------------------------------------------


def _brief_text(opening: list[Any]) -> str:
    """An analyst's user message, its text parts joined."""
    return "".join(part["text"] for part in opening[-1]["content"])


def _walk(conn: Connection) -> tuple[uuid.UUID, Any]:
    task_id, _ = seed_task_and_run(conn)
    walk = seed_walk(
        conn,
        task_id,
        purpose="baseline",
        plan_payload=scoping_plan().model_dump(mode="json"),
        with_run=True,
    )
    return task_id, walk


def _context(walk: Any) -> ScopeContext:
    return ScopeContext(scope_id=walk.scope_id, intent="baseline", context={})


def _document(conn: Connection, task_id: uuid.UUID, walk: Any, lines: list[str]) -> uuid.UUID:
    """One screened-in document whose abstract chunk holds ``lines``, one per line."""
    snapshot_id, tss_id = uuid.uuid4(), uuid.uuid4()
    conn.execute(
        source_snapshot.insert().values(
            source_snapshot_id=snapshot_id,
            content_hash=str(uuid.uuid4()),
            text_basis="abstract_only",
            source_locator=f"https://example.org/{snapshot_id}",
            metadata={"title": "A council report", "year": 2024},
            created_at=now(),
        )
    )
    conn.execute(
        chunk.insert().values(
            chunk_id=uuid.uuid4(),
            source_snapshot_id=snapshot_id,
            sequence=1,
            content="\n".join(lines),
            content_hash=str(uuid.uuid4()),
            locator={"sequence": 1},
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


def _papers(conn: Connection, task_id: uuid.UUID, walk: Any) -> None:
    for kind in ("now", "drivers", "in_place", "outlook", "contested"):
        conn.execute(
            scoping_paper.insert().values(
                scoping_paper_id=uuid.uuid4(),
                task_id=task_id,
                capability_run_id=walk.walk_id,
                kind=kind,
                content=f"The {kind} paper.",
                meta={},
                created_at=now(),
            )
        )


def _sentence(text: str, kind: str, cites: list[str]) -> dict[str, Any]:
    return {"text": text, "kind": kind, "cites": cites}


def _baseline(body: list[dict[str, Any]]) -> BaselineWire:
    """A baseline whose second section holds ``body``; every other section one own sentence."""
    sections = []
    for index, (key, heading) in enumerate(BASELINE_SECTIONS):
        sentences = body if index == 1 else [_sentence(f"About {heading}.", "own", [])]
        sections.append(
            {
                "key": key,
                "summary": None if index == 0 else f"The {heading} in brief.",
                "paragraphs": [
                    {"form": "paragraph", "sentences": sentences, "bullets": [], "step": None}
                ],
            }
        )
    return BaselineWire.model_validate({"sections": sections, "driver_links": []})


class _RecordingJudge(StubGroundingJudgeBackend):
    def __init__(self) -> None:
        super().__init__()
        self.claims: list[str] = []

    def judge_block(self, envelope: dict[str, Any]) -> Any:
        self.claims.extend(claim["text"] for claim in envelope["claims"])
        return super().judge_block(envelope)


def _write(
    conn: Connection,
    task_id: uuid.UUID,
    walk: Any,
    backend: StubReadsBackend,
    judge: StubGroundingJudgeBackend | None = None,
    summary_judge: StubSynthesisBackend | None = None,
) -> dict[str, Any]:
    return baseline_write_scope(
        conn,
        task_id=task_id,
        run_id=walk.run_id,
        context=_context(walk),
        backend=backend,
        judge=judge or StubGroundingJudgeBackend(),
        summary_judge=summary_judge or StubSynthesisBackend(),
    )


def _payloads(conn: Connection) -> dict[str, tuple[str, dict[str, Any]]]:
    rows = conn.execute(
        select(annotation.c.annotation_type, annotation.c.payload, annotation.c.unit_id)
    ).all()
    from policy_atlas.core.schema import addressable_unit

    texts: dict[Any, str] = {
        row.unit_id: row.content
        for row in conn.execute(select(addressable_unit.c.unit_id, addressable_unit.c.content))
    }
    return {texts[row.unit_id]: (row.annotation_type, row.payload) for row in rows}


# --- the written baseline -----------------------------------------------------


def test_the_stored_baseline_has_the_eleven_sections_in_order_and_no_key_assumption(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)

    _write(conn, task_id, walk, StubReadsBackend())

    stored = artefact_out(conn, task_id)
    assert stored is not None
    assert [section.title for section in stored.sections] == [h for _, h in BASELINE_SECTIONS]
    assert "Key assumption" not in [section.title for section in stored.sections]


def test_the_stored_baseline_is_titled_with_the_plans_short_name(conn: Connection) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)

    _write(conn, task_id, walk, StubReadsBackend())

    stored = artefact_out(conn, task_id)
    assert stored is not None
    assert stored.title == scoping_plan().title
    assert stored.template == "baseline"
    assert stored.sections[1].summary_status == "verified"


def test_every_sentence_is_stored_with_its_kind(conn: Connection) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    doc = _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023.", "Second line."])
    cite = f"{document_handle(doc)} L1-1"
    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline(
                [
                    _sentence("Fares rose by 12 percent in 2023.", "sourced", [cite]),
                    _sentence("One document reports the rise.", "counted", [cite]),
                    _sentence("The rise is likely to continue.", "own", []),
                ]
            )
        }
    )

    _write(conn, task_id, walk, backend)

    payloads = _payloads(conn)
    assert payloads["Fares rose by 12 percent in 2023."][0] == "citation"
    assert payloads["Fares rose by 12 percent in 2023."][1]["kind"] == "sourced"
    assert payloads["One document reports the rise."][1]["kind"] == "counted"
    assert payloads["The rise is likely to continue."][0] == "reasoning"
    assert payloads["The rise is likely to continue."][1]["kind"] == "own"
    stored = artefact_out(conn, task_id)
    assert stored is not None
    (sourced,) = [c for c in stored.sections[1].blocks[0].claims if c.text.startswith("Fares")]
    assert [citation.quote for citation in sourced.citations] == [
        "Fares rose by 12 percent in 2023."
    ]


class _EnvelopeJudge(StubGroundingJudgeBackend):
    def __init__(self) -> None:
        super().__init__()
        self.envelopes: list[dict[str, Any]] = []

    def judge_block(self, envelope: dict[str, Any]) -> Any:
        self.envelopes.append(envelope)
        return super().judge_block(envelope)


def _judged_write(conn: Connection) -> tuple[_EnvelopeJudge, Connection]:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    doc = _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    cite = f"{document_handle(doc)} L1-1"
    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline(
                [_sentence("Fares rose by 12 percent in 2023.", "sourced", [cite])]
            )
        }
    )
    judge = _EnvelopeJudge()
    _write(conn, task_id, walk, backend, judge=judge)
    return judge, conn


def test_the_scoping_judge_request_gives_each_chunks_title_year_and_publisher(
    conn: Connection,
) -> None:
    judge, _ = _judged_write(conn)

    (envelope,) = judge.envelopes
    request = str(build_judge_messages(envelope)[1]["content"])
    (chunk_entry,) = envelope["chunks"]
    assert (chunk_entry["title"], chunk_entry["year"], chunk_entry["publisher"]) == (
        "A council report", 2024, None
    )
    assert '"title": "A council report"' in request
    assert '"year": 2024' in request
    assert '"publisher": null' in request


def test_a_judged_scoping_sentence_stores_the_scoping_envelope_version(conn: Connection) -> None:
    _, conn = _judged_write(conn)

    payload = _payloads(conn)["Fares rose by 12 percent in 2023."][1]
    assert payload["envelope_version"] == SCOPING_ENVELOPE_VERSION
    assert payload["envelope_version"] != ENVELOPE_VERSION


def test_the_whole_baseline_reads_with_citations_for_the_report_and_without_for_an_option(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    doc = _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    cite = f"{document_handle(doc)} L1-1"
    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline(
                [
                    _sentence("Fares rose by 12 percent in 2023.", "sourced", [cite]),
                    _sentence("The rise is likely to continue.", "own", []),
                ]
            )
        }
    )
    _write(conn, task_id, walk, backend)

    cited = baseline_full_text(conn, task_id)
    plain = baseline_full_text(conn, task_id, cited=False)

    assert f"Fares rose by 12 percent in 2023. [{cite}]" in cited
    assert "Fares rose by 12 percent in 2023. The rise is likely to continue." in plain
    assert document_handle(doc) not in plain
    assert plain.replace(f" [{cite}]", "") == cited.replace(f" [{cite}]", "")


def test_a_failed_sentence_gets_one_repair_and_failing_again_stays_visible_and_flagged(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    doc = _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    text = "Fares stubunsupported tripled."
    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline(
                [_sentence(text, "sourced", [f"{document_handle(doc)} L1-1"])]
            )
        }
    )

    summary = _write(conn, task_id, walk, backend)

    repairs = [step for step, _ in backend.structured_calls if step == "baseline_write_repair"]
    assert len(repairs) == 1
    kind, payload = _payloads(conn)[text]
    assert kind == "citation"
    assert (payload["flagged"], payload["repaired"], payload["flags"]) == (True, True, ["judge"])
    assert payload["verdict"] == "unsupported_mis_cited"
    assert summary["flagged"] == 1
    stored = artefact_out(conn, task_id)
    assert stored is not None
    assert text in stored.sections[1].blocks[0].prose
    (claim,) = [c for c in stored.sections[1].blocks[0].claims if c.text == text]
    assert claim.grounding_tier == "unsupported_mis_cited"


def test_a_number_not_in_the_cited_lines_is_flagged(conn: Connection) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    doc = _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    text = "Fares rose by 15 percent in 2023."
    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline(
                [_sentence(text, "sourced", [f"{document_handle(doc)} L1-1"])]
            )
        }
    )

    _write(conn, task_id, walk, backend)

    _, payload = _payloads(conn)[text]
    assert payload["flagged"] is True
    assert payload["flags"] == ["numbers"]
    assert payload["numbers_not_found"] == ["15"]


def test_a_sentence_the_repair_makes_own_while_it_states_a_figure_stays_flagged(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    doc = _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    text = "Fares rose by 15 percent."

    def repair(_messages: list[ChatCompletionMessageParam]) -> WrittenRepairWire:
        return WrittenRepairWire.model_validate(
            {"repaired": [{"id": "S2", "sentence": {"text": text, "kind": "own", "cites": []}}]}
        )

    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline(
                [_sentence(text, "sourced", [f"{document_handle(doc)} L1-1"])]
            ),
            "baseline_write_repair": repair,
        }
    )

    summary = _write(conn, task_id, walk, backend)

    _, payload = _payloads(conn)[text]
    assert (payload["kind"], payload["flags"]) == ("own", ["numbers"])
    assert summary["flagged"] == 1
    stored = artefact_out(conn, task_id)
    assert stored is not None
    (claim,) = [c for c in stored.sections[1].blocks[0].claims if c.text == text]
    assert (claim.grounding_tier, claim.flags) == ("unsupported_mis_cited", ["numbers"])


def test_a_cite_wider_than_one_line_read_is_dropped(conn: Connection) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    lines = ["Fares rose by 12 percent in 2023."] + [
        f"Line {n}." for n in range(2, READ_LINES_MAX + 2)
    ]
    handle = document_handle(_document(conn, task_id, walk, lines))
    text = "Fares rose by 12 percent in 2023."
    wide, widest_kept = f"{handle} L1-{READ_LINES_MAX + 1}", f"{handle} L1-{READ_LINES_MAX}"
    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline(
                [_sentence(text, "sourced", [wide, widest_kept])]
            )
        }
    )

    _write(conn, task_id, walk, backend)

    _, payload = _payloads(conn)[text]
    assert payload["cites_dropped"] == 1


def _repair_input(backend: StubReadsBackend) -> list[dict[str, Any]]:
    (messages,) = [m for step, m in backend.structured_calls if step == "baseline_write_repair"]
    items: list[dict[str, Any]] = json.loads(
        str(messages[-1]["content"]).split("before and after it):", 1)[1]
    )
    return items


def test_the_repair_is_shown_each_failed_sentences_neighbours(conn: Connection) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    doc = _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    failing = _sentence("Fares stubunsupported tripled.", "sourced", [f"{document_handle(doc)} L1"])
    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline(
                [
                    _sentence("Fares matter.", "own", []),
                    failing,
                    _sentence("So do buses.", "own", []),
                ]
            )
        }
    )

    _write(conn, task_id, walk, backend)

    (item,) = _repair_input(backend)
    assert (item["before"], item["after"]) == ("Fares matter.", "So do buses.")


def test_a_sentence_repaired_to_empty_text_is_removed_and_counted(conn: Connection) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    doc = _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    cite = f"{document_handle(doc)} L1"
    failing = "Fares stubunsupported tripled."

    def repair(messages: list[ChatCompletionMessageParam]) -> WrittenRepairWire:
        del messages
        return WrittenRepairWire.model_validate(
            {
                "repaired": [
                    {"id": "S3", "sentence": {"text": " ", "kind": "sourced", "cites": [cite]}}
                ]
            }
        )

    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline(
                [
                    _sentence("Fares rose by 12 percent in 2023.", "sourced", [cite]),
                    _sentence(failing, "sourced", [cite]),
                    _sentence("So do buses.", "own", []),
                ]
            ),
            "baseline_write_repair": repair,
        }
    )

    summary = _write(conn, task_id, walk, backend)

    stored = artefact_out(conn, task_id)
    assert stored is not None
    assert stored.sections[1].blocks[0].prose == "Fares rose by 12 percent in 2023. So do buses."
    assert failing not in _payloads(conn)
    assert summary["flagged"] == 0
    (row,) = conn.execute(select(synthesis_result.c.counts)).all()
    assert row.counts["removed_by_repair"] == 1


class _SummaryJudge(StubSynthesisBackend):
    """Fails the summaries it is given, with a reason; passes every other."""

    def __init__(self, failing: set[str]) -> None:
        super().__init__()
        self.failing = failing

    def judge_summary(self, *, summary: str, detail: dict[str, Any]) -> Any:
        if summary in self.failing:
            return SummaryJudgeWire(verdict="fail", reason="It says more than the section."), None
        return super().judge_summary(summary=summary, detail=detail)


_KEY, _HEADING = BASELINE_SECTIONS[1]
_OVERSTATED = f"The {_HEADING} in brief."


def _summary_repair(text: str) -> Any:
    def answer(_messages: list[ChatCompletionMessageParam]) -> SummaryRepairWire:
        return SummaryRepairWire.model_validate({"repaired": [{"key": _KEY, "summary": text}]})

    return answer


def _stored_summaries(conn: Connection) -> list[tuple[str | None, str | None]]:
    return [(row.summary, row.summary_status) for row in conn.execute(select(block))]


def _summary_counts(conn: Connection) -> dict[str, int]:
    (row,) = conn.execute(select(synthesis_result.c.counts)).all()
    counts: dict[str, int] = row.counts["summaries"]
    return counts


def test_a_failed_summary_is_repaired_judged_again_and_stored_verified(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline([_sentence("Fares matter.", "own", [])]),
            "baseline_write_summary_repair": _summary_repair("Fares matter here."),
        }
    )
    judge = _SummaryJudge({_OVERSTATED})

    _write(conn, task_id, walk, backend, summary_judge=judge)

    (messages,) = [
        m for step, m in backend.structured_calls if step == "baseline_write_summary_repair"
    ]
    (item,) = json.loads(str(messages[-1]["content"]).split("the section's sentences):", 1)[1])
    assert item == {
        "key": _KEY,
        "heading": _HEADING,
        "summary": _OVERSTATED,
        "why_it_failed": "It says more than the section.",
        "sentences": ["Fares matter."],
    }
    assert "Fares matter here." in [i["summary"] for i in judge.summary_judge_inputs]
    stored = _stored_summaries(conn)
    assert ("Fares matter here.", "verified") in stored
    assert _OVERSTATED not in [summary for summary, _ in stored]
    assert (_summary_counts(conn)["repair_asked"], _summary_counts(conn)["repaired"]) == (1, 1)


def test_a_repaired_summary_that_fails_again_stays_failed_and_the_write_succeeds(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline([_sentence("Fares matter.", "own", [])]),
            "baseline_write_summary_repair": _summary_repair("Still overstated."),
        }
    )

    judge = _SummaryJudge({_OVERSTATED, "Still overstated."})

    _write(conn, task_id, walk, backend, summary_judge=judge)

    counts = _summary_counts(conn)
    assert (counts["failed"], counts["repair_asked"], counts["repaired"]) == (1, 1, 0)
    assert (None, "failed") in _stored_summaries(conn)
    assert "Still overstated." not in [summary for summary, _ in _stored_summaries(conn)]


def test_a_summary_repair_call_that_errors_leaves_the_summary_failed_and_the_write_succeeds(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)

    def broken(_messages: list[ChatCompletionMessageParam]) -> SummaryRepairWire:
        raise openai.APITimeoutError(request=httpx.Request("POST", "https://example.org"))

    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline([_sentence("Fares matter.", "own", [])]),
            "baseline_write_summary_repair": broken,
        }
    )

    _write(conn, task_id, walk, backend, summary_judge=_SummaryJudge({_OVERSTATED}))

    counts = _summary_counts(conn)
    assert (counts["failed"], counts["repair_asked"], counts["repaired"]) == (1, 1, 0)
    assert (None, "failed") in _stored_summaries(conn)


def test_a_writer_call_that_fails_in_transport_is_not_sent_again_by_the_step(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)

    def timeout(_messages: list[ChatCompletionMessageParam]) -> BaselineWire:
        raise openai.APITimeoutError(request=httpx.Request("POST", "https://example.org"))

    backend = StubReadsBackend(answers={"baseline_write": timeout})

    with pytest.raises(WriteFailed):
        _write(conn, task_id, walk, backend)

    assert [step for step, _ in backend.structured_calls] == ["baseline_write"]


def test_a_writer_call_that_fails_with_a_programming_error_is_not_sent_again(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)

    def broken(_messages: list[ChatCompletionMessageParam]) -> BaselineWire:
        raise TypeError("a bug, not a stalled stream")

    backend = StubReadsBackend(answers={"baseline_write": broken})

    with pytest.raises(WriteFailed):
        _write(conn, task_id, walk, backend)

    assert [step for step, _ in backend.structured_calls] == ["baseline_write"]


def _stalls_then(answers: list[BaselineWire | None]) -> Any:
    """A writer answer that goes silent mid-stream (``None``) or answers, in turn."""

    def answer(_messages: list[ChatCompletionMessageParam]) -> BaselineWire:
        reply = answers.pop(0)
        if reply is None:
            raise httpx.ReadTimeout("no piece within the step's timeout")
        return reply

    return answer


def test_a_writer_stream_that_goes_silent_once_is_sent_again_and_stored(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    reply = _baseline([_sentence("About it.", "own", [])])
    backend = StubReadsBackend(answers={"baseline_write": _stalls_then([None, reply])})

    _write(conn, task_id, walk, backend)

    assert [step for step, _ in backend.structured_calls] == ["baseline_write"] * 2
    assert artefact_out(conn, task_id) is not None


def test_a_writer_stream_that_goes_silent_twice_fails_the_write_after_two_calls(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    backend = StubReadsBackend(answers={"baseline_write": _stalls_then([None, None, None])})

    with pytest.raises(WriteFailed):
        _write(conn, task_id, walk, backend)

    assert [step for step, _ in backend.structured_calls] == ["baseline_write"] * 2


def test_a_writer_answer_with_the_wrong_sections_is_asked_for_once_more(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    wrong = _baseline([_sentence("About it.", "own", [])]).model_copy(update={"sections": []})
    backend = StubReadsBackend(answers={"baseline_write": lambda _m: wrong})

    with pytest.raises(WriteFailed):
        _write(conn, task_id, walk, backend)

    assert [step for step, _ in backend.structured_calls] == ["baseline_write"] * 2


def test_a_section_after_the_first_with_no_summary_is_asked_for_once_more_then_counted(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    reply = _baseline([_sentence("About it.", "own", [])])
    reply.sections[2].summary = None
    backend = StubReadsBackend(answers={"baseline_write": lambda _m: reply})

    _write(conn, task_id, walk, backend)

    assert [step for step, _ in backend.structured_calls] == ["baseline_write"] * 2
    assert _summary_counts(conn)["missing"] == 1
    stored = artefact_out(conn, task_id)
    assert stored is not None
    assert (stored.sections[2].summary, stored.sections[2].summary_status) == (None, None)


def _missing(sentence: str, lines: str) -> list[str]:
    return [n for n in numbers_in(sentence) if not number_in_text(n, lines)]


@pytest.mark.parametrize(
    ("sentence", "lines"),
    [
        (
            "A study of 129,893 children found a 2% rise per 100,000 people.",
            "Categorical variables (n 129 893)\nfor each ten outlets (per 100\n000 population),"
            " there was a 2 % higher level",
        ),
        ("The odds ratio was 1.002.", "density of fast food outlets OR 1·002 (95 % CI"),
        (
            "Halving meant 4.8% at ages 4–5 and 10.0% at ages 10–11.",
            "reduce levels to 4.8% in 4 to 5 year olds, and 10% in 10 to 11 year olds",
        ),
        ("The change was −0.96 percentage points in Year 6.", "| Treat*Post | −0.961 (0.981) |"),
        (
            "Spending fell 53% between 2010/11 and 2016/17, in 2018/19 prices.",
            "Between 2010/2011 and 2016/2017, spending decreased by 53% (2018/2019 prices)",
        ),
        ("Spending fell between 2010/2011 and 2016/2017.", "Between 2010/11 and 2016/17"),
        ("In Wales in 2022/23, 11.4% had obesity.", "The Programme 2022-23 shows 11.4%"),
        (
            "The gap reached 16.1 points in Year 6 in 2023/24, wider than in 2007/08.",
            "16.1 for children aged 10–11 years in 2023/24, having increased since 2007/08.",
        ),
        ("Primary 1 and Reception 2 prevalence was 16%.", "at risk of obesity (16%)"),
    ],
)
def test_the_number_check_reads_the_forms_the_cited_lines_write(
    sentence: str, lines: str
) -> None:
    assert _missing(sentence, lines) == []


@pytest.mark.parametrize(
    ("sentence", "lines", "missing"),
    [
        (
            "The model estimated £8.7 billion in losses.",
            "was £6 (5.9–6.1) billion (£3.5 (3.4–3.5) billion discounted)",
            ["8.7"],
        ),
        (
            "It rose from 24% to 29% in the lowest fifth while remaining about 13% in the highest.",
            "28.7% (22.5, 34.9) and 29.5% (24.1, 34.9) of those in the lowest; 13.9% (12.9, 15.4)",
            ["24", "29", "13"],
        ),
        ("The change was 0.97 points.", "| Treat*Post | −0.961 (0.981) |", ["0.97"]),
    ],
)
def test_the_number_check_still_flags_a_figure_the_lines_do_not_give(
    sentence: str, lines: str, missing: list[str]
) -> None:
    assert _missing(sentence, lines) == missing


def test_an_ordinal_gives_no_number_not_even_its_leading_digits() -> None:
    assert numbers_in("at or above the 95th centile, the 2nd and the 103rd") == []
    assert numbers_in("the 12th of 300 cases in 2023.") == ["300"]


@pytest.mark.parametrize(
    "system",
    [BASELINE_WRITE_SYSTEM_PROMPT, OPTION_PAGE_SYSTEM_PROMPT, SCOPING_REPORT_SYSTEM_PROMPT],
)
def test_each_writer_is_told_to_name_a_person_only_in_a_public_role(system: str) -> None:
    assert "Name a person only in a public role" in system
    assert "Do not name a private individual." in system


@pytest.mark.parametrize(
    ("sentence", "figures"),
    [
        ("Fares rose in 2019, since 2008 and by 2030.", []),
        ("Spending fell over 2008-2012, 2016/17, 2022-23 and 2016/2017.", []),
        ("It started on 1 April 2018, on April 1 and on 31 March.", []),
        ("Children aged 4-5, aged 4 to 5, ages 10–11 and age 7.", []),
        ("For 10-11-year-olds, 5 year olds and each 11-year-old.", []),
        ("For under 18s, under-5s, over 65s, those aged 16 and over and aged 16+.", []),
        ("Sales stop at 9pm, 9 pm, 5.30pm, 17:30, 21:00 or 9am.", []),
        ("It reached 43.6% of 12,500 children.", ["43.6", "12500"]),
        ("It cost £2,019, then £1.2 million, for 2,019 pupils.", ["2019", "1.2"]),
        ("The ratio was 3:1 and the effect 0.32 in 2 million people.", ["3", "1", "0.32", "2"]),
        ("A rise of 2019% on £2019 and 2019 million.", ["2019"]),
    ],
)
def test_the_number_check_counts_only_figures_that_carry_a_quantity(
    sentence: str, figures: list[str]
) -> None:
    assert numbers_in(sentence) == figures


def test_a_sourced_sentence_whose_only_numbers_carry_no_quantity_is_not_flagged(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    doc = _document(conn, task_id, walk, ["Fares rose by 12 percent for older children."])
    dated = "Fares rose for children aged 10-11 after 9pm from 2019."
    figure = "Fares rose by 15 percent for older children."
    cite = [f"{document_handle(doc)} L1-1"]
    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline(
                [_sentence(dated, "sourced", cite), _sentence(figure, "sourced", cite)]
            )
        }
    )

    _write(conn, task_id, walk, backend)

    payloads = _payloads(conn)
    assert "numbers" not in payloads[dated][1]["flags"]
    assert payloads[figure][1]["flags"] == ["numbers"]


def test_the_read_model_gives_a_sentences_flags_and_the_baselines_time(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    doc = _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    text = "Fares rose by 15 percent in 2023."
    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline(
                [_sentence(text, "sourced", [f"{document_handle(doc)} L1-1"])]
            )
        }
    )

    _write(conn, task_id, walk, backend)

    stored = artefact_out(conn, task_id)
    assert stored is not None
    claims = {c.text: c for c in stored.sections[1].blocks[0].claims}
    assert claims[text].flags == ["numbers"]
    assert all(c.flags == [] for c in stored.sections[0].blocks[0].claims)
    assert stored.created_at is not None


def test_an_own_sentence_that_states_a_fact_is_not_judged_and_not_flagged(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _papers(conn, task_id, walk)
    doc = _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
    own = "Fares rose by 99 percent stubunsupported."
    handle = document_handle(doc)
    backend = StubReadsBackend(
        answers={
            "baseline_write": lambda _m: _baseline(
                [
                    _sentence("Fares rose by 12 percent.", "sourced", [f"{handle} L1"]),
                    _sentence(own, "own", []),
                ]
            )
        }
    )
    judge = _RecordingJudge()

    _write(conn, task_id, walk, backend, judge)

    assert judge.claims == ["Fares rose by 12 percent."]
    kind, payload = _payloads(conn)[own]
    assert (kind, payload["kind"], "flagged" in payload) == ("reasoning", "own", False)


# --- the search plan ----------------------------------------------------------


def test_the_stored_search_plan_names_its_departments_and_tiers(conn: Connection) -> None:
    task_id, walk = _walk(conn)

    def plan(_messages: list[ChatCompletionMessageParam]) -> BaselineSearchPlanWire:
        query = {
            "source": "overton",
            "query": "youth guarantee",
            "government_sources_only": True,
            "from_year": 2020,
        }
        return BaselineSearchPlanWire.model_validate(
            {
                "groups": [
                    {"covers": "Lead department: employment", "need": "policy", "queries": [query]},
                    {"covers": "Scotland", "need": "policy", "queries": [query]},
                    {"covers": "Local authorities", "need": "figures", "queries": [query]},
                ]
            }
        )

    baseline_search_plan_scope(
        conn,
        task_id=task_id,
        run_id=walk.run_id,
        context=_context(walk),
        backend=StubReadsBackend(answers={"baseline_search_plan": plan}),
    )

    context = conn.execute(
        select(evidence_scope.c.context).where(evidence_scope.c.evidence_scope_id == walk.scope_id)
    ).scalar_one()
    assert [group["covers"] for group in context["search_plan"]["groups"]] == [
        "Lead department: employment",
        "Scotland",
        "Local authorities",
    ]


def test_a_planned_query_the_runner_would_refuse_is_dropped_and_counted(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)

    def plan(_messages: list[ChatCompletionMessageParam]) -> BaselineSearchPlanWire:
        good = {"source": "overton", "query": "youth guarantee",
                "government_sources_only": True, "from_year": 2020}
        return BaselineSearchPlanWire.model_validate(
            {
                "groups": [
                    {"covers": "Lead department", "need": "policy",
                     "queries": [good, {**good, "from_year": 1700}]},
                    {"covers": "Scotland", "need": "policy",
                     "queries": [{**good, "query": "x" * 5000}]},
                ]
            }
        )

    summary = baseline_search_plan_scope(
        conn,
        task_id=task_id,
        run_id=walk.run_id,
        context=_context(walk),
        backend=StubReadsBackend(answers={"baseline_search_plan": plan}),
    )

    context = conn.execute(
        select(evidence_scope.c.context).where(evidence_scope.c.evidence_scope_id == walk.scope_id)
    ).scalar_one()
    groups = context["search_plan"]["groups"]
    assert [len(group["queries"]) for group in groups] == [1, 0]
    assert summary["queries_dropped"] == 2


# --- the measures ledger ------------------------------------------------------


def _row(name: str, events: list[dict[str, Any]], documents: list[str]) -> MeasureRow:
    return MeasureRow.model_validate(
        {
            "name": name,
            "what_it_does": "Pays for places.",
            "responsible_body": "Department for Work and Pensions",
            "tier": "national",
            "applies_in": "England",
            "state": "in_force",
            "events": events,
            "newest_support": "2025",
            "documents": documents,
            "unsure": None,
        }
    )


def test_a_measures_dates_are_stored_as_dated_events_and_a_malformed_date_is_not(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    doc = _document(conn, task_id, walk, ["The Youth Guarantee started in April 2024."])
    conn.execute(
        document_read.insert().values(
            document_read_id=uuid.uuid4(),
            task_id=task_id,
            task_source_snapshot_id=doc,
            purpose="first_read",
            step="first_read",
            prompt_version="first_read_v1",
            line_policy="lines_v1",
            line_from=1,
            line_to=1,
            content={
                "notes": [
                    {
                        "topic": "measures",
                        "note": "The Youth Guarantee started in April 2024.",
                        "basis": "set_in_law_or_guidance",
                        "quote": "The Youth Guarantee started in April 2024.",
                        "line_from": 1,
                        "line_to": 1,
                    }
                ],
                "schemes": [],
                "publisher_kind": "government",
            },
            capability_run_id=walk.walk_id,
            created_at=now(),
        )
    )
    events = [
        {"date": "2024-04", "marks": "started", "confirmed": True},
        {"date": "April 2025", "marks": "ended", "confirmed": False},
    ]
    backend = StubReadsBackend(
        answers={
            "measures_ledger_part": lambda _m: MeasuresLedgerWire(
                measures=[_row("Youth Guarantee", events, [document_handle(doc)])]
            )
        }
    )

    summary = measures_ledger_scope(
        conn, task_id=task_id, run_id=walk.run_id, context=_context(walk), backend=backend
    )

    (row,) = conn.execute(select(baseline_measure)).all()
    assert row.events == [{"date": "2024-04", "marks": "started", "confirmed": True}]
    assert row.newest_support == date(2025, 1, 1)
    assert row.sources == [str(doc)]
    assert row.origin == "model"
    assert summary["events_dropped"] == 1


def _measures_read(conn: Connection, task_id: uuid.UUID, walk: Any, doc: uuid.UUID) -> None:
    """A first read of ``doc`` with one measures note."""
    conn.execute(
        document_read.insert().values(
            document_read_id=uuid.uuid4(),
            task_id=task_id,
            task_source_snapshot_id=doc,
            purpose="first_read",
            step="first_read",
            prompt_version="first_read_v1",
            line_policy="lines_v1",
            line_from=1,
            line_to=1,
            content={
                "notes": [
                    {
                        "topic": "measures",
                        "note": "A fare cap is in force.",
                        "basis": "set_in_law_or_guidance",
                        "quote": "A fare cap is in force.",
                        "line_from": 1,
                        "line_to": 1,
                    }
                ],
                "schemes": [],
                "publisher_kind": "government",
            },
            capability_run_id=walk.walk_id,
            created_at=now(),
        )
    )


def test_the_ledger_call_gets_a_first_read_notes_quote_taken_from_its_lines(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _document(conn, task_id, walk, ["Intro.", "The fare cap started", "in April 2024."])

    def read(messages: list[ChatCompletionMessageParam]) -> Any:
        wire, _ = StubReadsBackend().first_read(messages)
        note = wire.notes[0].model_copy(update={"topic": "measures", "line_from": 2, "line_to": 3})
        return wire.model_copy(update={"notes": [note]})

    first_read_scope(
        conn, task_id=task_id, run_id=walk.run_id, context=_context(walk),
        backend=StubReadsBackend(read),
    )
    backend = StubReadsBackend()

    measures_ledger_scope(
        conn, task_id=task_id, run_id=walk.run_id, context=_context(walk), backend=backend
    )

    parts = [m for step, m in backend.structured_calls if step == "measures_ledger_part"]
    assert parts
    assert "The fare cap started in April 2024." in str(parts[0][-1]["content"])


def test_the_merge_joins_and_drops_part_rows_by_id_and_stores_the_unions(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    docs = [_document(conn, task_id, walk, ["A fare cap is in force."]) for _ in range(3)]
    for doc in docs:
        _measures_read(conn, task_id, walk, doc)
    handles = [document_handle(doc) for doc in docs]
    rows = [
        _row(
            f"Measure {index}",
            [{"date": str(2000 + index % 3), "marks": "started", "confirmed": True}],
            [handles[index % 3]],
        )
        for index in range(300)
    ]
    rows[2] = rows[2].model_copy(update={"newest_support": "2026", "what_it_does": "Caps fares."})
    merge = MeasuresMergeWire.model_validate(
        {
            "joins": [
                {
                    "rows": ["R001", "R002", "R003", "R999"],
                    "name": "Bus fare cap",
                    "responsible_body": "Department for Transport",
                    "tier": "national",
                    "state": "in_force",
                    "unsure": None,
                },
                {
                    "rows": ["R004", "R007", "R002"],
                    "name": "Levy",
                    "responsible_body": "HM Treasury",
                    "tier": "national",
                    "state": "announced",
                    "unsure": None,
                },
            ],
            "drops": [{"row": "R010", "why": "A study."}, {"row": "R011", "why": "News."}],
            "state_fixes": [{"row": "r020", "state": "ended"}],
        }
    )
    backend = StubReadsBackend(
        answers={
            "measures_ledger_part": lambda _m: MeasuresLedgerWire(measures=rows),
            "measures_ledger_merge": lambda _m: merge,
        }
    )

    summary = measures_ledger_scope(
        conn, task_id=task_id, run_id=walk.run_id, context=_context(walk), backend=backend
    )

    stored = {
        row.name: row
        for row in conn.execute(select(baseline_measure).order_by(baseline_measure.c.created_at))
    }
    merge_calls = [m for step, m in backend.structured_calls if step == "measures_ledger_merge"]
    assert len(merge_calls) == 1 and '"id":"R300"' in str(merge_calls[0][-1]["content"])
    assert len(stored) == 300 - 2 - 1 - 2
    fare_cap = stored["Bus fare cap"]
    assert sorted(fare_cap.sources) == sorted(str(doc) for doc in docs)
    assert [event["date"] for event in fare_cap.events] == ["2000", "2001", "2002"]
    assert fare_cap.what_it_does == "Caps fares."
    assert fare_cap.newest_support == date(2026, 1, 1)
    # R004 and R007 started in the same year: the event is kept once.
    assert [event["date"] for event in stored["Levy"].events] == ["2000"]
    assert "Measure 9" not in stored and "Measure 10" not in stored
    assert stored["Measure 19"].state == "ended"
    assert summary["unknown_ids"] == 1 and summary["repeated_ids"] == 1


def test_a_join_with_one_known_row_is_skipped_and_its_row_stays_free() -> None:
    rows = [_row(f"Measure {index}", [], []) for index in range(2)]
    answer = MeasuresMergeWire.model_validate(
        {
            "joins": [
                {
                    "rows": ["R001", "R999"],
                    "name": "Bus fare cap",
                    "responsible_body": "Department for Transport",
                    "tier": "national",
                    "state": "ended",
                    "unsure": None,
                }
            ],
            "drops": [],
            "state_fixes": [{"row": "R001", "state": "announced"}],
        }
    )

    merged, counts = apply_merge(rows, answer)

    assert [(row.name, row.state) for row in merged] == [
        ("Measure 0", "announced"),
        ("Measure 1", "in_force"),
    ]
    assert counts["joins"] == 0 and counts["short_joins"] == 1


def test_part_ledgers_outlast_a_failed_merge_and_a_rerun_makes_no_part_call(
    engine: Engine,
) -> None:
    task_id: uuid.UUID | None = None
    try:
        with engine.begin() as conn:
            task_id, walk = _walk(conn)
            doc = _document(conn, task_id, walk, ["A fare cap is in force."])
            _measures_read(conn, task_id, walk, doc)
        merge_fails = True

        def merge(_m: Any) -> MeasuresMergeWire:
            if merge_fails:
                raise RuntimeError("the model call failed")
            return MeasuresMergeWire(joins=[], drops=[], state_fixes=[])

        backend = StubReadsBackend(
            answers={
                "measures_ledger_part": lambda _m: MeasuresLedgerWire(
                    measures=[_row("Fare cap", [], [document_handle(doc)])]
                ),
                "measures_ledger_merge": merge,
            }
        )

        def run() -> dict[str, Any]:
            with engine.begin() as conn:
                return measures_ledger_scope(
                    conn,
                    task_id=task_id,
                    run_id=walk.run_id,
                    context=_context(walk),
                    backend=backend,
                    connect=engine.begin,
                )

        with pytest.raises(RuntimeError):
            run()
        with engine.connect() as conn:
            kinds = conn.execute(
                select(scoping_paper.c.kind).where(scoping_paper.c.task_id == task_id)
            ).scalars().all()
            # A stored part is not an analyst's paper.
            papers = stored_papers(conn, task_id=task_id, capability_run_id=walk.walk_id)
        assert kinds == ["ledger_part"]
        assert papers == {}

        merge_fails = False
        backend.structured_calls.clear()
        summary = run()

        assert [step for step, _ in backend.structured_calls] == ["measures_ledger_merge"]
        assert summary["parts_reused"] == 1 and summary["measures"] == 1
    finally:
        _cleanup(engine, task_id)


# --- the papers ---------------------------------------------------------------


def test_the_analysts_store_five_papers(conn: Connection) -> None:
    task_id, walk = _walk(conn)
    _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])

    baseline_analysts_scope(
        conn,
        task_id=task_id,
        run_id=walk.run_id,
        context=_context(walk),
        backend=StubReadsBackend(),
    )

    kinds = conn.execute(select(scoping_paper.c.kind)).scalars().all()
    assert sorted(kinds) == ["contested", "drivers", "in_place", "now", "outlook"]


def test_the_in_place_papers_corrections_reach_the_stored_ledger(conn: Connection) -> None:
    task_id, walk = _walk(conn)
    doc = _document(conn, task_id, walk, ["A line."])
    handle = document_handle(doc)
    insert_measures(
        conn,
        [
            _row("Fare cap", [{"date": "2023", "marks": "started", "confirmed": True}], []),
            _row("Bus fare cap", [{"date": "2024", "marks": "ended", "confirmed": True}], [handle]),
            _row("Not a measure", [], []),
            _row("Levy", [], []),
        ],
        task_id=task_id,
        capability_run_id=walk.walk_id,
        held=None,
    )
    paper = {
        "paper_markdown": "What is in place.",
        "how_sure": "Fairly.",
        "looked_for_not_found": [],
        "changes": [
            {"row": "M004", "state": "announced", "replace_with": None, "reason": "Not yet."}
        ],
        "joins": [{"rows": ["M001", "M002"], "reason": "One measure."}],
        "removals": [{"row": "M003", "reason": "Not a measure."}],
        "additions": [_row("Youth Guarantee", [], [handle]).model_dump()],
        "powers": [],
    }

    def analyst(step: str, wire: type[AnalystPaperWire], _t: Any, _f: str | None) -> AnalystTurn:
        values = paper if wire is InPlacePaperWire else {
            key: value for key, value in paper.items() if key in AnalystPaperWire.model_fields
        }
        if "drivers" in wire.model_fields:
            values = {**values, "drivers": []}
        return {"paper": wire.model_validate(values), "tool_calls": []}

    backend = StubReadsBackend(analyst=analyst)
    baseline_analysts_scope(
        conn, task_id=task_id, run_id=walk.run_id, context=_context(walk), backend=backend
    )

    rows = {
        row.name: row
        for row in conn.execute(
            select(baseline_measure).order_by(baseline_measure.c.created_at)
        )
    }
    assert rows["Fare cap"].removed is False
    assert rows["Fare cap"].sources == [str(doc)]
    assert [event["date"] for event in rows["Fare cap"].events] == ["2023", "2024"]
    assert rows["Bus fare cap"].removed is True
    assert rows["Not a measure"].removed is True
    assert rows["Levy"].state == "announced"
    assert rows["Youth Guarantee"].removed is False
    # The last analyst, briefed after the corrections, sees the corrected ledger.
    contested = next(
        _brief_text(opening)
        for _, opening, _ in backend.analyst_calls
        if f"YOUR QUESTION: {BASELINE_PAPER_QUESTIONS['contested']}" in _brief_text(opening)
    )
    assert '"name": "Youth Guarantee"' in contested
    assert '"name": "Not a measure"' not in contested


def test_drivers_and_powers_are_stored_as_rows_and_the_writer_links_measures_to_drivers(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    doc = _document(conn, task_id, walk, ["A line."])
    handle = document_handle(doc)
    insert_measures(
        conn,
        [_row("Fare cap", [], [handle])],
        task_id=task_id,
        capability_run_id=walk.walk_id,
        held=None,
    )
    base = {
        "paper_markdown": "A paper.",
        "how_sure": "Fairly.",
        "looked_for_not_found": [],
    }
    extra: dict[str, dict[str, Any]] = {
        "drivers": {
            "drivers": [
                {"name": "High fares", "evidence": "Fares rose.", "size": None,
                 "documents": [handle]}
            ]
        },
        "in_place": {
            "changes": [], "joins": [], "removals": [], "additions": [],
            "powers": [
                {"level": "Scottish Government", "body": "Transport Scotland",
                 "powers": "Sets fares.", "documents": [handle]}
            ],
        },
    }

    def analyst(_s: str, wire: type[AnalystPaperWire], _t: Any, _f: str | None) -> AnalystTurn:
        values = base
        if "drivers" in wire.model_fields:
            values = {**base, **extra["drivers"]}
        elif wire is InPlacePaperWire:
            values = {**base, **extra["in_place"]}
        return {"paper": wire.model_validate(values), "tool_calls": []}

    baseline_analysts_scope(
        conn,
        task_id=task_id,
        run_id=walk.run_id,
        context=_context(walk),
        backend=StubReadsBackend(analyst=analyst),
    )
    reply = _baseline([_sentence("About it.", "own", [])]).model_copy(
        update={"driver_links": [DriverLink(driver="High fares", measures=["m001"])]}
    )
    _write(conn, task_id, walk, StubReadsBackend(answers={"baseline_write": lambda _m: reply}))

    measure_id = conn.execute(select(baseline_measure.c.baseline_measure_id)).scalar_one()
    (driver,) = conn.execute(select(baseline_driver)).all()
    assert (driver.name, driver.sources, driver.measures) == (
        "High fares",
        [str(doc)],
        [str(measure_id)],
    )
    (power,) = conn.execute(select(baseline_power)).all()
    assert (power.body, power.sources) == ("Transport Scotland", [str(doc)])


def test_only_the_in_place_analyst_gets_the_whole_ledger_and_each_card_is_one_sentence(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    doc = _document(conn, task_id, walk, ["A line."])
    conn.execute(
        task_source_snapshot.update()
        .where(task_source_snapshot.c.task_source_snapshot_id == doc)
        .values(card="Fares rose by 12 percent. Bus use fell in every region.")
    )
    insert_measures(
        conn,
        [_row("Fare cap", [], [document_handle(doc)])],
        task_id=task_id,
        capability_run_id=walk.walk_id,
        held=None,
    )
    backend = StubReadsBackend()

    baseline_analysts_scope(
        conn, task_id=task_id, run_id=walk.run_id, context=_context(walk), backend=backend
    )

    briefs = {
        kind: _brief_text(opening)
        for _, opening, _ in backend.analyst_calls
        for kind, question in BASELINE_PAPER_QUESTIONS.items()
        if f"YOUR QUESTION: {question}" in _brief_text(opening)
    }
    assert sorted(briefs) == ["contested", "drivers", "in_place", "now", "outlook"]
    for kind, brief in briefs.items():
        assert "M001" in brief and "Fare cap" in brief and "in_force" in brief
        assert ("Pays for places." in brief) is (kind == "in_place")
        assert "Fares rose by 12 percent." in brief
        assert "Bus use fell" not in brief


class _FailingOnce(StubReadsBackend):
    """Stub analysts that name their paper by its question; one kind can be made to fail."""

    def __init__(self, failing: str | None, line_read_for: str, document: str) -> None:
        super().__init__()
        self.failing = failing
        self.line_read_for = line_read_for
        self.document = document
        self.kinds: list[str] = []

    def analyst_turn(self, **kwargs: Any) -> Any:
        brief = _brief_text(kwargs["opening"])
        kind = next(
            k for k, q in BASELINE_PAPER_QUESTIONS.items() if f"YOUR QUESTION: {q}" in brief
        )
        if not kwargs["transcript"]:
            self.kinds.append(kind)
            if kind == self.failing:
                raise RuntimeError("the model call failed")
            if kind == self.line_read_for:
                call = {"document": self.document, "line_from": 1, "line_to": 1}
                calls = [{"tool": "read_lines", "arguments": call}]
                return {"paper": None, "tool_calls": calls}, None
        if kind == "in_place":
            paper = {
                **_stub_paper_fields(),
                "changes": [],
                "joins": [],
                "removals": [],
                "additions": [_row("Youth Guarantee", [], []).model_dump()],
                "powers": [],
            }
            return {"paper": InPlacePaperWire.model_validate(paper), "tool_calls": []}, None
        return super().analyst_turn(**kwargs)


def _stub_paper_fields() -> dict[str, Any]:
    return {
        "paper_markdown": "What is in place.",
        "how_sure": "Fairly.",
        "looked_for_not_found": [],
    }


def test_finished_papers_outlast_a_failed_analyst_and_a_rerun_makes_only_the_rest(
    engine: Engine,
) -> None:
    task_id: uuid.UUID | None = None
    try:
        with engine.begin() as conn:
            task_id, walk = _walk(conn)
            doc = _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
        backend = _FailingOnce("now", "in_place", document_handle(doc))

        def run() -> dict[str, Any]:
            with engine.begin() as conn:
                return baseline_analysts_scope(
                    conn,
                    task_id=task_id,
                    run_id=walk.run_id,
                    context=_context(walk),
                    backend=backend,
                    connect=engine.begin,
                )

        with pytest.raises(RuntimeError):
            run()
        with engine.connect() as conn:
            kinds = conn.execute(
                select(scoping_paper.c.kind).where(scoping_paper.c.task_id == task_id)
            ).scalars().all()
            reads = conn.execute(
                select(document_read.c.step).where(document_read.c.task_id == task_id)
                .where(document_read.c.purpose == "analyst")
            ).scalars().all()
        assert sorted(kinds) == ["drivers", "in_place", "outlook"]
        assert reads == ["baseline_analyst"]

        backend.failing = None
        backend.kinds.clear()
        summary = run()

        assert sorted(backend.kinds) == ["contested", "now"]
        assert summary["papers"] == 5 and summary["written"] == 2
        with engine.connect() as conn:
            added = conn.execute(
                select(baseline_measure.c.name).where(baseline_measure.c.task_id == task_id)
            ).scalars().all()
        # The in_place paper's addition was applied once, when it was stored.
        assert added == ["Youth Guarantee"]
    finally:
        _cleanup(engine, task_id)


class _TwoReaders(StubReadsBackend):
    """Two first analysts read a line on their first turn; the other two wait for both
    reads to be under way, so the first two connections opened in an analyst thread
    are the two tool calls."""

    def __init__(self, document: str, both_in: threading.Event) -> None:
        super().__init__()
        self.document = document
        self.both_in = both_in

    def analyst_turn(self, **kwargs: Any) -> Any:
        brief = _brief_text(kwargs["opening"])
        kind = next(
            k for k, q in BASELINE_PAPER_QUESTIONS.items() if f"YOUR QUESTION: {q}" in brief
        )
        if not kwargs["transcript"] and kind in {"now", "outlook"}:
            call = {"document": self.document, "line_from": 1, "line_to": 1}
            return {"paper": None, "tool_calls": [{"tool": "read_lines", "arguments": call}]}, None
        if kind in {"in_place", "drivers"}:
            self.both_in.wait(timeout=10)
        return super().analyst_turn(**kwargs)


def test_analysts_with_their_own_connections_read_at_the_same_time(engine: Engine) -> None:
    task_id: uuid.UUID | None = None
    both_in = threading.Event()
    guard = threading.Lock()
    seen = {"entries": 0, "inside": 0, "most": 0}

    @contextmanager
    def connect() -> Iterator[Connection]:
        waits = False
        if threading.current_thread().name.startswith("analyst"):
            with guard:
                seen["entries"] += 1
                seen["inside"] += 1
                seen["most"] = max(seen["most"], seen["inside"])
                waits = seen["entries"] <= 2
                if seen["inside"] >= 2:
                    both_in.set()
        try:
            if waits:
                both_in.wait(timeout=5)
            with engine.begin() as conn:
                yield conn
        finally:
            if threading.current_thread().name.startswith("analyst"):
                with guard:
                    seen["inside"] -= 1

    try:
        with engine.begin() as conn:
            task_id, walk = _walk(conn)
            doc = _document(conn, task_id, walk, ["Fares rose by 12 percent in 2023."])
        with engine.begin() as conn:
            baseline_analysts_scope(
                conn,
                task_id=task_id,
                run_id=walk.run_id,
                context=_context(walk),
                backend=_TwoReaders(document_handle(doc), both_in),
                connect=connect,
            )
        assert seen["most"] >= 2
    finally:
        _cleanup(engine, task_id)


def test_an_analyst_that_reaches_the_tool_call_limit_still_returns_a_paper_marked_cut_short(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    doc = _document(conn, task_id, walk, ["A line."])
    finals: list[str | None] = []

    def analyst(_s: str, wire: type[AnalystPaperWire], _t: Any, final: str | None) -> AnalystTurn:
        finals.append(final)
        if final is None:
            return {"paper": None, "tool_calls": [{"tool": "catalogue", "arguments": {}}]}
        return {
            "paper": wire.model_validate(
                {
                    "paper_markdown": "From what was read.",
                    "how_sure": "Not very.",
                    "looked_for_not_found": [],
                }
            ),
            "tool_calls": [],
        }

    result = run_analyst(
        step="baseline_analyst",
        brief=AnalystBrief(shared="TODAY: 2026-11-30", own="YOUR QUESTION: Where does it stand?"),
        wire=AnalystPaperWire,
        tools=DocumentTools(
            db=conn,
            task_id=task_id,
            held=frozenset({doc}),
            purpose="analyst",
            step="baseline_analyst",
            prompt_version="analyst_v1",
        ),
        backend=StubReadsBackend(analyst=analyst),
        prompt_version="baseline_analyst_v1",
        tool_call_limit=3,
    )

    assert result.paper.paper_markdown == f"From what was read.\n\n{RAN_OUT_PARAGRAPH}"
    assert result.tool_calls_ran_out is True
    assert result.meta()["tool_calls_ran_out"] is True
    assert finals == [None, None, None, ANALYST_LAST_TURN]


def test_a_stored_paper_whose_tool_calls_ran_out_ends_with_the_line_that_says_so(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    _document(conn, task_id, walk, ["A line."])

    def analyst(_s: str, wire: type[AnalystPaperWire], _t: Any, final: str | None) -> AnalystTurn:
        if final is None:
            return {"paper": None, "tool_calls": [{"tool": "catalogue", "arguments": {}}] * 16}
        values = {**_stub_paper_fields(), "drivers": [], "changes": [], "joins": [],
                  "removals": [], "additions": [], "powers": []}
        return {"paper": wire.model_validate(
            {k: v for k, v in values.items() if k in wire.model_fields}
        ), "tool_calls": []}

    baseline_analysts_scope(
        conn, task_id=task_id, run_id=walk.run_id, context=_context(walk),
        backend=StubReadsBackend(analyst=analyst),
    )

    contents = conn.execute(
        select(scoping_paper.c.content).where(scoping_paper.c.task_id == task_id)
    ).scalars().all()
    assert len(contents) == 5
    assert all(content.endswith(f"\n\n{RAN_OUT_PARAGRAPH}") for content in contents)


def test_a_stored_paper_with_the_old_reading_fields_in_its_meta_still_rebuilds(
    conn: Connection,
) -> None:
    task_id, walk = _walk(conn)
    conn.execute(
        scoping_paper.insert().values(
            scoping_paper_id=uuid.uuid4(),
            task_id=task_id,
            capability_run_id=walk.walk_id,
            kind="in_place",
            content="What is in place.",
            meta={
                "how_sure": "Fairly.",
                "looked_for_not_found": [],
                "read_closely": ["D00000001"],
                "used_from_notes": [],
                "reading_cut_short": "no",
                "changes": [],
                "joins": [],
                "removals": [],
                "additions": [_row("Youth Guarantee", [], []).model_dump(mode="json")],
                "powers": [],
                "tool_calls_ran_out": False,
            },
            created_at=now(),
        )
    )

    baseline_analysts_scope(
        conn, task_id=task_id, run_id=walk.run_id, context=_context(walk),
        backend=StubReadsBackend(),
    )

    added = conn.execute(
        select(baseline_measure.c.name).where(baseline_measure.c.task_id == task_id)
    ).scalars().all()
    assert added == ["Youth Guarantee"]


def _paper_or_calls(calls: int, finals: list[str | None]) -> Any:
    """A stub analyst that asks for ``calls`` catalogue calls each open turn."""

    def analyst(_s: str, wire: type[AnalystPaperWire], _t: Any, final: str | None) -> AnalystTurn:
        finals.append(final)
        if final is None:
            return {"paper": None, "tool_calls": [{"tool": "catalogue", "arguments": {}}] * calls}
        return {"paper": wire.model_validate(_stub_paper_fields()), "tool_calls": []}

    return analyst


def _analyst_tools(conn: Connection) -> DocumentTools:
    task_id, walk = _walk(conn)
    doc = _document(conn, task_id, walk, ["A line."])
    return DocumentTools(
        db=conn,
        task_id=task_id,
        held=frozenset({doc}),
        purpose="analyst",
        step="baseline_analyst",
        prompt_version="analyst_v1",
    )


def test_a_turn_runs_its_first_calls_up_to_the_per_turn_cap_and_reports_the_rest_not_run(
    conn: Connection,
) -> None:
    finals: list[str | None] = []
    asked = ANALYST_CALLS_PER_TURN + 4

    result = run_analyst(
        step="baseline_analyst",
        brief=AnalystBrief(shared="TODAY: 2026-11-30", own="YOUR QUESTION: Where does it stand?"),
        wire=AnalystPaperWire,
        tools=_analyst_tools(conn),
        backend=StubReadsBackend(analyst=_paper_or_calls(asked, finals)),
        prompt_version="baseline_analyst_v1",
        tool_call_limit=asked,
    )

    assert ANALYST_CALLS_PER_TURN == 16
    assert result.tool_call_counts == {"catalogue": ANALYST_CALLS_PER_TURN}
    assert result.rejected_tool_calls == 4
    assert result.tool_calls_ran_out is True
    assert finals == [None, ANALYST_LAST_TURN]


def test_each_analyst_request_starts_with_the_whole_previous_request_and_leaves_storing_on(
    conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The provider reads a cached prompt only for a request that starts with a
    # whole earlier request it stored; explicit cache options store only at
    # breakpoints, so the turns before would never be stored.
    answers = [
        tool_call_response(("catalogue", {}), ("catalogue", {})),
        structured_response(_stub_paper_fields()),
    ]
    sent: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=answers[len(sent) - 1].to_dict())

    monkeypatch.setattr(
        "policy_atlas.core.openai_client.OpenAI",
        lambda **kwargs: openai.OpenAI(
            **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(handle))
        ),
    )

    run_analyst(
        step="baseline_analyst",
        brief=AnalystBrief(shared="TODAY: 2026-11-30", own="YOUR QUESTION: Where does it stand?"),
        wire=AnalystPaperWire,
        tools=_analyst_tools(conn),
        backend=OpenAIReadsBackend(api_key="throwaway"),
        prompt_version="baseline_analyst_v1",
    )

    first, second = sent
    assert second["input"][: len(first["input"])] == first["input"]
    assert len(second["input"]) > len(first["input"])
    assert "prompt_cache_options" not in first and "prompt_cache_options" not in second


def test_an_analyst_that_reaches_the_turn_limit_is_asked_for_its_paper(
    conn: Connection,
) -> None:
    finals: list[str | None] = []

    result = run_analyst(
        step="baseline_analyst",
        brief=AnalystBrief(shared="TODAY: 2026-11-30", own="YOUR QUESTION: Where does it stand?"),
        wire=AnalystPaperWire,
        tools=_analyst_tools(conn),
        backend=StubReadsBackend(analyst=_paper_or_calls(1, finals)),
        prompt_version="baseline_analyst_v1",
        turn_limit=3,
    )

    assert result.tool_calls == 2
    assert result.tool_calls_ran_out is True
    assert finals == [None, None, ANALYST_LAST_TURN]


# --- the chain ----------------------------------------------------------------


def test_the_baseline_chain_pauses_for_the_check_in_after_the_writer() -> None:
    chain = compose_scoping(scoping_plan(), "baseline")

    assert chain.components[-1] == "baseline_write"
    assert chain.components[0] == "baseline_search_plan"
    assert spec_for(OPTIONS_SCOPING).lattice[BASELINE_CONFIRM] == PausePoint(
        "after_component", "baseline_write"
    )
