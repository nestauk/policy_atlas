"""One option's chain, page and preferences, and the reruns and searches around them.

Each test assesses "Youth guarantee" through the route on a built longlist
task with the stub reads backend (see ``test_option_assessment.py``), then
reads the stored rows or the assessment route.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
from openai.types.chat import ChatCompletionMessageParam
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from policy_atlas.core.schema import (
    addressable_unit,
    annotation,
    baseline_driver,
    block,
    event_log,
    evidence_scope,
    option,
    runs,
    source_screening_result,
    synthesis_result,
)
from policy_atlas.evidence_search.synthesis.grounding_judge import StubGroundingJudgeBackend
from policy_atlas.evidence_search.synthesis.section_prompt import SummaryJudgeWire
from policy_atlas.evidence_search.synthesis.synthesis_backend import StubSynthesisBackend
from policy_atlas.options_scoping.assess.analyst_prompt import (
    OPTION_PAPER_QUESTIONS,
    HappenedPaperWire,
)
from policy_atlas.options_scoping.assess.chain_repair_prompt import OptionChainRepairWire
from policy_atlas.options_scoping.assess.inputs import held_documents
from policy_atlas.options_scoping.assess.page import rewrite_page
from policy_atlas.options_scoping.assess.page_prompt import OptionPageWire
from policy_atlas.options_scoping.assess.placement_prompt import OptionPlacementWire
from policy_atlas.options_scoping.assess.preferences_prompt import OptionPreferencesWire
from policy_atlas.options_scoping.assess.search_plan_prompt import LANES, OptionSearchPlanWire
from policy_atlas.options_scoping.reads.handles import document_handle
from policy_atlas.options_scoping.reads.reads_backend import (
    StructuredResponder,
    StubReadsBackend,
    _data_after,
    _stub_option_step,
    stub_option_page,
)
from policy_atlas.options_scoping.reads.repair_prompt import SummaryRepairWire, WrittenRepairWire
from policy_atlas.runtime.runner import COMPONENT_RETRY_CAP
from policy_atlas.runtime.scoping_plan import TRANSFERABILITY_DEFAULT, find_default
from policy_atlas.theory_of_change.check.grade import (
    PERFECT,
    DocAppraisal,
    Judgement,
    link_verdict,
    quality,
)
from policy_atlas.theory_of_change.graph import chain_from_json, check_graph
from policy_atlas.theory_of_change.import_prompt import ImportResponse
from tests.api.resource_support import (  # noqa: F401 — autouse teardown
    end_walks,
    remove_committed_tasks_after_walks,
)
from tests.api.test_longlist_routes import _Built
from tests.helpers import now, oa_record, seed_baseline
from tests.options_scoping.test_option_assessment import (
    _Analysts,
    _assessments,
    _baseline_documents,
    _documents,
    _paper_fields,
    _PerQuery,
    _run,
    _screen_drops_dropped,
    _user_message,
)
from tests.runtime.test_baseline_gate import scoping_plan

_HANDLE = re.compile(r"\bD(?!FFFFFFFF)[0-9A-F]{8}\b")

#: A chain in every layer, the option to the impact; s1 names the held documents.
_LAYERS = ("input", "output", "outcome_short", "outcome_long", "impact")


def _chain(handles: list[str]) -> dict[str, Any]:
    return {
        "boxes": [
            {"ref": f"b{i}", "layer": layer, "text": f"The {layer}."}
            for i, layer in enumerate(_LAYERS, start=1)
        ],
        "links": [
            {
                "ref": f"s{i}",
                "source": f"b{i}",
                "target": f"b{i + 1}",
                "sentence": f"If step {i}, then the next, because.",
                "known": f"Step {i} is known a little.",
                "conditions": ["Staff are hired.", "Money is set aside.", "A third."]
                if i == 1
                else [],
                "documents": handles if i == 1 else [],
            }
            for i in range(1, len(_LAYERS))
        ],
        "leap": "s3",
        "leap_why": "Nothing measured it.",
    }


class _Chained(_Analysts):
    """Analysts whose ``happened`` paper gives :func:`_chain` over the documents its brief names."""

    def __init__(self, chain: dict[str, Any] | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.chain = chain

    def analyst_turn(self, **kwargs: Any) -> Any:
        brief = str(kwargs["opening"][-1]["content"])
        if f"YOUR QUESTION: {OPTION_PAPER_QUESTIONS['happened']}" in brief:
            handles = sorted(set(_HANDLE.findall(brief)))
            chain = self.chain if self.chain is not None else _chain(handles)
            with self._lock:
                self.briefs.setdefault("happened", []).append(brief)
            paper = HappenedPaperWire.model_validate({**_paper_fields("happened"), **chain})
            return {"paper": paper, "tool_calls": []}, None
        return super().analyst_turn(**kwargs)


def _place(bad_quote_for: str | None = None) -> StructuredResponder:
    """Each document with notes is placed ``strong`` on its first note's quote."""

    def answer(messages: list[ChatCompletionMessageParam]) -> BaseModel:
        documents = _data_after(messages, "and its notes with quotes and line numbers):")
        return OptionPlacementWire.model_validate(
            {
                "placements": [
                    {
                        "document": item["id"],
                        "support": "strong",
                        "quote": "Words that are in no document at all."
                        if item["id"] == bad_quote_for
                        else item["notes"][0]["quote"],
                        "relevance": 3,
                        "relevance_reason": "The option itself.",
                        "robust_model": None,
                    }
                    for item in documents
                    if item["notes"]
                ]
            }
        )

    return answer


@pytest.fixture
def walk_executor() -> Iterator[ThreadPoolExecutor]:
    """A real walk executor: the parent walk runs on it, as in the product."""
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="test-walks")
    yield executor
    executor.shutdown(wait=True)


def _row(engine: Engine, option_id: uuid.UUID) -> Any:
    return _assessments(engine, option_id)[-1]


# --- the chain ------------------------------------------------------------------------


def test_the_stored_chain_passes_the_theory_of_change_check_and_loads_as_its_import_form(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    backend = _Chained(answers={"option_placement": _place()})
    _built, option_id = _run(engine, tmp_path, walk_executor, backend)

    chain = _row(engine, option_id).chain
    graph = chain_from_json(chain)
    assert check_graph(graph, as_drawn=True) == []
    assert [p.kind for p in graph.pathways] == ["success"]
    assert [link.key for link in graph.links.values() if link.key == chain["critical_link"]] == [
        "s3"
    ]
    assert graph.links["s1"].conditions == ["Staff are hired.", "Money is set aside."]
    assert chain["form_problems"] == []
    assert not any(step == "option_chain_repair" for step, _ in backend.structured_calls)

    imported = ImportResponse.model_validate(
        {
            "is_theory_of_change": True,
            "title": None,
            "boxes": [
                {"ref": box["key"], "text": box["text"], "layer": box["layer"], "shown_as": None}
                for box in chain["boxes"]
            ],
            "arrows": [
                {"source": link["source"], "target": link["target"], "how": "drawn",
                 "label": link["sentence"]}
                for link in chain["links"]
            ],
            "groups": [],
            "notes": [],
            "unreadable": [],
        }
    )
    assert [box.ref for box in imported.boxes] == ["b1", "b2", "b3", "b4", "b5"]
    assert check_graph(chain_from_json(json.loads(json.dumps(chain))), as_drawn=True) == []


def test_a_chain_that_fails_its_check_gets_one_repair_and_failing_again_fails_the_step(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    broken = _chain([])
    broken["links"][1]["target"] = "b9"  # a box the chain does not have

    def still_broken(_messages: list[ChatCompletionMessageParam]) -> BaseModel:
        return OptionChainRepairWire.model_validate(
            {"boxes": broken["boxes"], "links": broken["links"], "leap": "s3"}
        )

    backend = _Chained(chain=broken, answers={"option_chain_repair": still_broken})
    _built, option_id = _run(engine, tmp_path, walk_executor, backend)

    row = _row(engine, option_id)
    assert row.state == "failed"
    assert row.chain is None
    repairs = [step for step, _ in backend.structured_calls if step == "option_chain_repair"]
    # One repair in each attempt of the step (the runner retries a model step once).
    assert len(repairs) == COMPONENT_RETRY_CAP + 1
    assert "step s2 joins an unknown box" in _user_message(
        next(m for step, m in backend.structured_calls if step == "option_chain_repair")
    )


def test_a_repair_that_moves_the_critical_link_stores_no_reason_for_it(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    broken = _chain([])
    broken["links"][1]["target"] = "b9"  # a box the chain does not have
    fixed = _chain([])

    def moved(_messages: list[ChatCompletionMessageParam]) -> BaseModel:
        return OptionChainRepairWire.model_validate(
            {"boxes": fixed["boxes"], "links": fixed["links"], "leap": "s2"}
        )

    backend = _Chained(chain=broken, answers={"option_chain_repair": moved})
    _built, option_id = _run(engine, tmp_path, walk_executor, backend)

    chain = _row(engine, option_id).chain
    assert chain["critical_link"] == "s2"
    assert chain["leap_why"] is None


def test_a_chain_left_with_only_form_problems_is_stored_with_them(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    skips = _chain([])
    skips["boxes"] = [skips["boxes"][0], skips["boxes"][4]]
    skips["links"] = [{**skips["links"][0], "target": "b5", "documents": []}]
    skips["leap"] = "s1"

    def unchanged(_messages: list[ChatCompletionMessageParam]) -> BaseModel:
        return OptionChainRepairWire.model_validate(
            {"boxes": skips["boxes"], "links": skips["links"], "leap": "s1"}
        )

    backend = _Chained(chain=skips, answers={"option_chain_repair": unchanged})
    _built, option_id = _run(engine, tmp_path, walk_executor, backend)

    row = _row(engine, option_id)
    assert row.state == "assessed"
    assert row.chain["form_problems"] == ["step s1: an input cannot lead straight to an impact"]
    assert row.chain["counts"]["form_problems"] == 1


def test_a_placement_whose_quote_is_not_in_the_document_is_removed_and_counted(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    def placer(messages: list[ChatCompletionMessageParam]) -> BaseModel:
        first = _data_after(messages, "and its notes with quotes and line numbers):")[0]["id"]
        return _place(bad_quote_for=first)(messages)

    built, option_id = _run(
        engine, tmp_path, walk_executor, _Chained(answers={"option_placement": placer})
    )

    chain = _row(engine, option_id).chain
    (step,) = [link for link in chain["links"] if link["key"] == "s1"]
    assert len(step["documents"]) == 2
    assert len(step["placements"]) == 1
    assert chain["counts"]["quotes_removed"] == 1
    (kept,) = step["placements"]
    assert kept["line_from"] is not None and kept["line_to"] >= kept["line_from"]


def test_a_placement_on_a_first_read_notes_quote_is_found_in_its_document(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    def read(messages: list[ChatCompletionMessageParam]) -> Any:
        """One note over the first two lines (or the one line) of the text sent."""
        wire, _ = StubReadsBackend().first_read(messages)
        text = str(messages[-1]["content"]).split("THE TEXT, with line numbers (data):", 1)[-1]
        last = min(2, len(re.findall(r"^\d+\| ", text, re.MULTILINE)))
        notes = [note.model_copy(update={"line_to": last}) for note in wire.notes[:1]]
        return wire.model_copy(update={"notes": notes})

    built, option_id = _run(
        engine, tmp_path, walk_executor,
        _Chained(responder=read, answers={"option_placement": _place()}),
    )

    chain = _row(engine, option_id).chain
    (step,) = [link for link in chain["links"] if link["key"] == "s1"]
    assert chain["counts"]["quotes_removed"] == 0
    assert len(step["placements"]) == 2
    assert all(p["quote"] and p["line_from"] is not None for p in step["placements"])


def test_a_steps_stored_balance_is_link_verdict_over_its_stored_placements(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    _built, option_id = _run(
        engine, tmp_path, walk_executor, _Chained(answers={"option_placement": _place()})
    )

    for step in _row(engine, option_id).chain["links"]:
        placements = step["placements"]
        expected = link_verdict(
            [
                Judgement(p["document_id"], p["support"], p["relevance"], p["robust_model"])
                for p in placements
            ],
            {p["document_id"]: DocAppraisal(**p["appraisal"]) for p in placements},
        )
        assert {k: v for k, v in step["verdict"].items() if k != "label"} == asdict(expected)
    s1 = next(link for link in _row(engine, option_id).chain["links"] if link["key"] == "s1")
    assert s1["verdict"]["n_documents"] == 2


def test_the_count_by_scheme_counts_two_documents_of_one_scheme_once(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    _built, option_id = _run(
        engine, tmp_path, walk_executor, _Chained(answers={"option_placement": _place()})
    )

    s1 = next(link for link in _row(engine, option_id).chain["links"] if link["key"] == "s1")
    assert len(s1["placements"]) == 2
    assert s1["by_scheme"] == {"supporting": 1, "mixed": 0, "refuting": 0, "no_scheme": 0}


# --- the page -------------------------------------------------------------------------


def test_every_chain_step_has_an_evidence_paragraph_that_stores_its_step(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    _built, option_id = _run(engine, tmp_path, walk_executor, _Chained())

    row = _row(engine, option_id)
    (evidence,) = [section for section in row.sections if section["key"] == "evidence"]
    steps = [paragraph["step"] for paragraph in evidence["paragraphs"]]
    assert sorted(steps) == sorted(link["key"] for link in row.chain["links"])
    assert [p["index"] for p in evidence["paragraphs"]] == list(range(len(steps)))


def test_a_step_paragraph_emptied_by_repair_goes_and_the_later_paragraphs_keep_their_steps(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    def page(messages: list[ChatCompletionMessageParam]) -> BaseModel:
        wire = stub_option_page(messages)
        assert isinstance(wire, OptionPageWire)
        (evidence,) = [section for section in wire.sections if section.key == "evidence"]
        (failing,) = [p for p in evidence.paragraphs if p.step == "s2"]
        failing.sentences[0].kind = "sourced"  # no citation: it fails and goes to repair
        return wire

    def repair(messages: list[ChatCompletionMessageParam]) -> BaseModel:
        return WrittenRepairWire.model_validate(
            {
                "repaired": [
                    {"id": item["id"], "sentence": {"text": "", "kind": "own", "cites": []}}
                    for item in _data_after(messages, "before and after it):")
                ]
            }
        )

    backend = _Chained(answers={"page_write": page, "page_write_repair": repair})
    _built, option_id = _run(engine, tmp_path, walk_executor, backend)

    row = _row(engine, option_id)
    (evidence,) = [section for section in row.sections if section["key"] == "evidence"]
    steps = [paragraph["step"] for paragraph in evidence["paragraphs"]]
    with engine.connect() as conn:
        prose = conn.execute(
            select(block.c.content).where(block.c.block_id == uuid.UUID(evidence["block_id"]))
        ).scalar_one()
    expected = sorted(link["key"] for link in row.chain["links"] if link["key"] != "s2")
    assert sorted(steps) == expected
    assert [p["index"] for p in evidence["paragraphs"]] == list(range(len(steps)))
    assert prose.split("\n\n") == [f"Stub step {step}." for step in steps]


def test_a_page_that_misses_a_step_is_refused(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    def misses(messages: list[ChatCompletionMessageParam]) -> BaseModel:
        return stub_option_page(messages, skip_step="s2")

    backend = _Chained(answers={"page_write": misses})
    _built, option_id = _run(engine, tmp_path, walk_executor, backend)

    row = _row(engine, option_id)
    assert row.state == "failed"
    assert row.artefact_id is None
    writes = [step for step, _ in backend.structured_calls if step == "page_write"]
    assert len(writes) == 2 * (COMPONENT_RETRY_CAP + 1)  # one more attempt within each step


def test_the_page_of_an_option_in_place_in_part_receives_what_exists_and_what_would_be_new(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    def in_part(built: _Built, option_id: uuid.UUID) -> None:
        with engine.begin() as conn:
            conn.execute(
                option.update()
                .where(option.c.option_id == option_id)
                .values(
                    status="in_place_in_part",
                    status_basis={"phrase": "a guarantee for under-19s in Wales"},
                    would_be_new="It would cover everyone under 25.",
                )
            )

    backend = _Chained()
    _run(engine, tmp_path, walk_executor, backend, before=in_part)

    page_input = next(_user_message(m) for step, m in backend.structured_calls
                      if step == "page_write")
    assert "What exists: a guarantee for under-19s in Wales." in page_input
    assert "What would be new: It would cover everyone under 25." in page_input


_FLAGGED_BLOCK = "SENTENCES THAT FAILED A SOURCE CHECK"


def store_sentence(conn: Any, block_id: uuid.UUID, text: str, *, flagged: bool) -> None:
    """Store one sentence of a block with its annotation, flagged or not, as a writer does."""
    unit_id = uuid.uuid4()
    conn.execute(
        addressable_unit.insert().values(
            unit_id=unit_id, block_id=block_id, unit_type="text_span",
            locator={"start": 0, "end": len(text)}, content=text, created_at=now(),
        )
    )
    conn.execute(
        annotation.insert().values(
            annotation_id=uuid.uuid4(), block_id=block_id, unit_id=unit_id,
            annotation_type="citation",
            payload={"flagged": flagged, "flags": ["judge"] if flagged else []},
            created_at=now(),
        )
    )


def test_a_flagged_baseline_sentence_reaches_the_page_writer_as_one_not_to_restate(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    flagged, checked = "Youth unemployment rose 40% in 2023.", "Youth unemployment is high."

    def baseline(built: _Built, option_id: uuid.UUID) -> None:
        with engine.begin() as conn:
            seed_baseline(conn, task_id=built.task_id, scope_id=built.scope_id,
                          run_id=built.run_id, key_findings=f"{checked} {flagged}")
            specs = conn.execute(
                select(synthesis_result.c.blocks)
                .where(synthesis_result.c.task_id == built.task_id)
            ).scalar_one()
            block_id = uuid.UUID(specs[0]["block_id"])
            store_sentence(conn, block_id, checked, flagged=False)
            store_sentence(conn, block_id, flagged, flagged=True)

    backend = _Chained()
    _run(engine, tmp_path, walk_executor, backend, before=baseline)

    page_input = next(_user_message(m) for step, m in backend.structured_calls
                      if step == "page_write")
    block = page_input.split(_FLAGGED_BLOCK, 1)[1]
    assert f"- {flagged}" in block
    assert checked not in block


def test_with_no_flagged_sentence_the_page_writer_is_told_none(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    backend = _Chained()
    _run(engine, tmp_path, walk_executor, backend)

    page_input = next(_user_message(m) for step, m in backend.structured_calls
                      if step == "page_write")
    assert page_input.split(_FLAGGED_BLOCK, 1)[1].rstrip().endswith(":\nnone")


def test_the_page_stores_no_synthesis_result_and_the_artefact_read_stays_the_baseline(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    seeded: dict[str, Any] = {}

    def baseline(built: _Built, option_id: uuid.UUID) -> None:
        with engine.begin() as conn:
            seed_baseline(conn, task_id=built.task_id, scope_id=built.scope_id,
                          run_id=built.run_id)
            seeded["results"] = conn.execute(
                select(func.count()).select_from(synthesis_result)
                .where(synthesis_result.c.task_id == built.task_id)
            ).scalar_one()
            seeded["artefact_id"] = conn.execute(
                select(synthesis_result.c.artefact_id)
                .where(synthesis_result.c.task_id == built.task_id)
            ).scalar_one()

    def read(client: Any, owner: Any, built: _Built, option_id: uuid.UUID) -> None:
        response = client.get(f"/api/v1/tasks/{built.task_id}/artefact", headers=owner.headers)
        assert response.status_code == 200
        seeded["read"] = response.json()["artefact_id"]

    built, option_id = _run(
        engine, tmp_path, walk_executor, _Chained(), before=baseline, after=read
    )

    assert _row(engine, option_id).artefact_id is not None
    with engine.connect() as conn:
        results = conn.execute(
            select(func.count()).select_from(synthesis_result)
            .where(synthesis_result.c.task_id == built.task_id)
        ).scalar_one()
    assert results == seeded["results"]
    assert seeded["read"] == str(seeded["artefact_id"])


class _HeadlineJudge(StubSynthesisBackend):
    """Fails the stub page's headline and its repair as summaries; passes every other."""

    failing = ("The option may help.", "It will surely work.")

    def judge_summary(self, *, summary: str, detail: dict[str, Any]) -> Any:
        if summary in self.failing:
            return SummaryJudgeWire(verdict="fail", reason="It says more than the findings."), None
        return super().judge_summary(summary=summary, detail=detail)


def test_a_headline_that_fails_as_a_summary_of_the_key_findings_after_repair_is_not_shown(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    def repair(messages: list[ChatCompletionMessageParam]) -> BaseModel:
        items = _data_after(messages, "the section's sentences):")
        return SummaryRepairWire.model_validate(
            {
                "repaired": [
                    {
                        "key": item["key"],
                        "summary": "It will surely work." if item["key"] == "headline"
                        else item["summary"],
                    }
                    for item in items
                ]
            }
        )

    backend = _Chained(answers={"page_write_summary_repair": repair})
    built, option_id = _run(
        engine, tmp_path, walk_executor, backend, synthesis=_HeadlineJudge()
    )

    (messages,) = [
        m for step, m in backend.structured_calls if step == "page_write_summary_repair"
    ]
    (asked,) = [
        item for item in _data_after(messages, "the section's sentences):")
        if item["key"] == "headline"
    ]
    assert (asked["heading"], asked["summary"]) == ("Key findings", "The option may help.")
    assert _row(engine, option_id).headline is None
    with engine.connect() as conn:
        (written,) = [
            row.payload
            for row in conn.execute(
                select(event_log.c.payload)
                .where(event_log.c.task_id == built.task_id)
                .where(event_log.c.event_type == "component.completed")
                .where(event_log.c.payload["component"].astext == "page_write")
            )
        ]
    assert written["headline_failed"] == 1


class _RecordingJudge(StubGroundingJudgeBackend):
    def __init__(self) -> None:
        super().__init__()
        self.claims: list[str] = []

    def judge_block(self, envelope: dict[str, Any]) -> Any:
        self.claims.extend(claim["text"] for claim in envelope["claims"])
        return super().judge_block(envelope)


def test_an_own_sentence_that_states_a_fact_is_not_judged_and_not_flagged(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    fact = "Youth unemployment rose by 99 percent last year."

    def page(messages: list[ChatCompletionMessageParam]) -> BaseModel:
        wire = stub_option_page(messages)
        assert isinstance(wire, OptionPageWire)
        wire.sections[1].paragraphs[0].sentences[0].text = fact
        return wire

    judge = _RecordingJudge()
    _built, option_id = _run(
        engine, tmp_path, walk_executor, _Chained(answers={"page_write": page}),
        grounding_judge=judge,
    )

    row = _row(engine, option_id)
    with engine.connect() as conn:
        payloads = [
            (kind, payload)
            for kind, payload in conn.execute(
                select(annotation.c.annotation_type, annotation.c.payload).where(
                    annotation.c.block_id.in_(
                        [uuid.UUID(section["block_id"]) for section in row.sections]
                    )
                )
            )
        ]
    assert fact not in judge.claims
    assert payloads and all(kind == "reasoning" for kind, _ in payloads)
    assert not any(payload.get("flagged") for _, payload in payloads)


def test_a_page_rewrite_makes_no_search_read_or_analyst_call(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    search = _Counting()
    built, option_id = _run(engine, tmp_path, walk_executor, _Chained(), search=search)
    before = _row(engine, option_id)
    searched = search.calls

    again = StubReadsBackend()
    with engine.begin() as conn:
        rewrite_page(
            conn,
            task_id=built.task_id,
            option_id=option_id,
            backend=again,
            judge=StubGroundingJudgeBackend(),
            summary_judge=StubSynthesisBackend(),
        )

    after = _row(engine, option_id)
    assert after.option_assessment_id == before.option_assessment_id
    assert after.artefact_id not in (None, before.artefact_id)
    assert [step for step, _ in again.structured_calls] == ["page_write"]
    assert again.calls == [] and again.analyst_calls == []
    assert search.calls == searched


# --- preferences ----------------------------------------------------------------------


def test_a_preference_never_excludes_an_option(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    sent: list[dict[str, Any]] = []

    def not_met(messages: list[ChatCompletionMessageParam]) -> BaseModel:
        sent.extend(
            json.loads(
                _user_message(messages).split("the preference in the user's words):", 1)[1]
                .split("WHAT THE ASSESSMENT FOUND", 1)[0]
            )
        )
        return OptionPreferencesWire.model_validate(
            {
                "checks": [
                    {"id": sent[0]["id"], "result": "not_met", "reason": "It costs a lot."},
                    {"id": "pref-99", "result": "met", "reason": "Not a preference."},
                ]
            }
        )

    _built, option_id = _run(
        engine, tmp_path, walk_executor, _Chained(answers={"option_preferences": not_met})
    )

    row = _row(engine, option_id)
    assert row.state == "assessed"
    assert [c["id"] for c in row.preference_checks] == [item["id"] for item in sent]
    assert row.preference_checks[0]["result"] == "not_met"
    assert all(
        (c["result"], c["reason"]) == ("cannot_check", "Not checked.")
        for c in row.preference_checks[1:]
    )
    with engine.connect() as conn:
        state = conn.execute(
            select(option.c.shortlist_state).where(option.c.option_id == option_id)
        ).scalar_one()
    assert state == "added_by_you"


def test_the_default_transferability_preference_is_checked_at_assessment(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    sent: list[dict[str, Any]] = []

    def record(messages: list[ChatCompletionMessageParam]) -> BaseModel:
        sent.extend(
            json.loads(
                _user_message(messages).split("the preference in the user's words):", 1)[1]
                .split("WHAT THE ASSESSMENT FOUND", 1)[0]
            )
        )
        return OptionPreferencesWire.model_validate({"checks": []})

    _built, option_id = _run(
        engine, tmp_path, walk_executor, _Chained(answers={"option_preferences": record})
    )

    default = find_default(scoping_plan(), TRANSFERABILITY_DEFAULT)
    assert default is not None
    assert default.text in [item["preference"] for item in sent]
    assert default.text in [c["preference"] for c in _row(engine, option_id).preference_checks]


# --- the route ------------------------------------------------------------------------


def _page_with_a_scheme(messages: list[ChatCompletionMessageParam]) -> BaseModel:
    """The stub page (no sentence cites anything) with one scheme row citing a held document."""
    wire = stub_option_page(messages)
    handle = sorted(set(_HANDLE.findall(_user_message(messages))))[0]
    return OptionPageWire.model_validate(
        {
            **wire.model_dump(),
            "schemes": [
                {
                    "scheme": "A scheme", "place": "Wales", "period": "2019",
                    "what_was_done": "A guarantee.", "state_now": "In force",
                    "evaluated_by": "Not evaluated", "comparable_because": None,
                    "cites": [f"{handle} L1-1", "DFFFFFFFF L1-2"],
                }
            ]
        }
    )


def test_the_route_returns_the_page_in_the_artefact_shape_with_its_chain_and_tables(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    body: dict[str, Any] = {}

    def read(client: Any, owner: Any, built: _Built, option_id: uuid.UUID) -> None:
        response = client.get(
            f"/api/v1/tasks/{built.task_id}/options/{option_id}/assessment",
            headers=owner.headers,
        )
        assert response.status_code == 200, response.text
        body.update(response.json())

    _built, option_id = _run(
        engine, tmp_path, walk_executor,
        _Chained(answers={"option_placement": _place(), "page_write": _page_with_a_scheme}),
        after=read,
    )

    assert body["state"] == "assessed"
    assert body["headline"] == "The option may help."
    assert body["ratings"]["cost"] == "Not reported"
    assert body["page"]["artefact_id"] == body["artefact_id"]
    assert len(body["page"]["sections"]) == len(body["sections"]) == 10
    assert body["page"]["sections"][2]["title"] == body["sections"][2]["heading"]
    assert [lane["lane"] for lane in body["basis"]["lanes"]] == list(LANES)
    assert body["basis"]["held"] == 2
    steps = body["chain"]["steps"]
    assert [step["critical"] for step in steps] == [False, False, True, False]
    assert body["chain"]["leap"] == "s3"
    assert {p["title"] for p in steps[0]["placements"]} == {
        "A review of effects", "A scheme with no abstract"
    }
    (scheme,) = body["schemes"]
    assert [cite["line_from"] for cite in scheme["cites"]] == [1]
    evidence = next(s for s in body["sections"] if s["key"] == "evidence")
    assert [p["step"] for p in evidence["paragraphs"]] == ["s1", "s2", "s3", "s4"]


def test_a_document_only_a_table_row_cites_is_in_the_references_by_its_id(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    body: dict[str, Any] = {}

    def read(client: Any, owner: Any, built: _Built, option_id: uuid.UUID) -> None:
        response = client.get(
            f"/api/v1/tasks/{built.task_id}/options/{option_id}/assessment",
            headers=owner.headers,
        )
        assert response.status_code == 200, response.text
        body.update(response.json())

    _run(
        engine, tmp_path, walk_executor,
        _Chained(answers={"option_placement": _place(), "page_write": _page_with_a_scheme}),
        after=read,
    )

    (cite,) = body["schemes"][0]["cites"]
    (reference,) = body["page"]["references"]
    assert reference["source_id"] == cite["task_source_snapshot_id"]
    assert reference["n"] == 1
    assert reference["title"] != "Unknown source"


def test_a_placement_on_the_route_weighs_quality_times_relevance_over_nine(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    body: dict[str, Any] = {}

    def read(client: Any, owner: Any, built: _Built, option_id: uuid.UUID) -> None:
        response = client.get(
            f"/api/v1/tasks/{built.task_id}/options/{option_id}/assessment",
            headers=owner.headers,
        )
        assert response.status_code == 200, response.text
        body.update(response.json())

    _built, option_id = _run(
        engine, tmp_path, walk_executor, _Chained(answers={"option_placement": _place()}),
        after=read,
    )

    stored = {
        (link["key"], p["document_id"]): p
        for link in _row(engine, option_id).chain["links"]
        for p in link["placements"]
    }
    sent = [(step["key"], p) for step in body["chain"]["steps"] for p in step["placements"]]
    assert sent
    for key, placement in sent:
        kept = stored[(key, placement["document_id"])]
        q = quality(DocAppraisal(**kept["appraisal"]), kept["robust_model"])
        assert placement["weight"] == pytest.approx(q * kept["relevance"] / PERFECT)


# --- reruns and searches --------------------------------------------------------------


class _Counting(_PerQuery):
    """The stub search backend, counting its searches; one record is retracted."""

    def __init__(self) -> None:
        self.calls = 0

    def search(self, query: str, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls += 1
        if query == "stub delivery":
            return [{**oa_record(rid="https://openalex.org/W8104", title="Retracted paper"),
                     "is_retracted": True}]
        return super().search(query, **kwargs)


def test_a_rerun_of_a_failed_option_makes_no_search_and_keeps_its_documents(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    search = _Counting()
    backend = _Chained(failing="views")
    counted: dict[str, int] = {}

    def heal() -> None:
        backend.failing = None
        counted["searches"] = search.calls

    _built, option_id = _run(
        engine, tmp_path, walk_executor, backend, runs=2, between=heal, search=search
    )

    first, second = _assessments(engine, option_id)
    assert counted["searches"] > 0
    assert search.calls == counted["searches"]
    assert second.state == "assessed"
    assert (second.basis["documents_found"], second.basis["held"]) == (
        first.basis["documents_found"], first.basis["held"]
    )
    assert second.basis["searches_run"] == first.basis["searches_run"]


def test_the_option_screen_excludes_a_retracted_document_without_a_call(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    backend = _Chained()
    built, option_id = _run(engine, tmp_path, walk_executor, backend, search=_Counting())

    retracted = _documents(engine, built.task_id)["Retracted paper"]
    row = _row(engine, option_id)
    assert row.basis["documents"][str(retracted)]["keep"] is False
    assert row.basis["documents"][str(retracted)]["retracted"] is True
    with engine.connect() as conn:
        status = conn.execute(
            select(source_screening_result.c.status)
            .where(source_screening_result.c.task_source_snapshot_id == retracted)
            .where(source_screening_result.c.evidence_scope_id == row.evidence_scope_id)
        ).scalar_one()
    assert status == "excluded_retracted"
    sent = [_user_message(m) for step, m in backend.structured_calls if step == "option_screen"]
    assert not any("Retracted paper" in message for message in sent)


def test_a_planned_query_the_runner_would_refuse_is_dropped_and_its_lane_kept_empty(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    def plan(messages: list[ChatCompletionMessageParam]) -> BaseModel:
        wire = _stub_option_step("option_search_plan", messages)
        assert isinstance(wire, OptionSearchPlanWire)
        dumped = wire.model_dump(mode="json")
        dumped["lanes"][0]["searches"][0]["search"]["from_year"] = 1700
        return OptionSearchPlanWire.model_validate(dumped)

    _built, option_id = _run(
        engine, tmp_path, walk_executor, _Chained(answers={"option_search_plan": plan})
    )

    row = _row(engine, option_id)
    assert row.state == "assessed"
    with engine.connect() as conn:
        context = conn.execute(
            select(evidence_scope.c.context)
            .where(evidence_scope.c.evidence_scope_id == row.evidence_scope_id)
        ).scalar_one()
    groups = {group["lane"]: group["queries"] for group in context["search_plan"]["groups"]}
    assert groups[LANES[0]] == []
    assert all(groups[lane] for lane in LANES[1:])
    assert row.basis["searches_run"] == len(LANES) - 1


# --- the baseline's documents on the page -----------------------------------------------


def _baseline_citing(engine: Engine, seeded: dict[str, uuid.UUID]) -> Any:
    """Seed the baseline's documents and a driver whose evidence cites two of them."""
    seed_documents = _baseline_documents(engine, seeded)

    def before(built: _Built, option_id: uuid.UUID) -> None:
        seed_documents(built, option_id)
        kept = document_handle(seeded["Baseline paper kept"])
        dropped = document_handle(seeded["Dropped baseline paper"])
        with engine.begin() as conn:
            conn.execute(
                baseline_driver.insert().values(
                    baseline_driver_id=uuid.uuid4(),
                    task_id=built.task_id,
                    capability_run_id=conn.execute(
                        select(runs.c.capability_run_id).where(runs.c.run_id == built.run_id)
                    ).scalar_one(),
                    name="Few jobs",
                    evidence=f"Jobs fell [{kept} L1-1; {dropped} L1-1].",
                    measures=[],
                    sources=[],
                    position=0,
                    created_at=now(),
                )
            )

    return before


def test_the_page_writer_and_the_analysts_see_no_handle_the_option_does_not_hold(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    seeded: dict[str, uuid.UUID] = {}
    backend = _Chained(answers={"option_screen": _screen_drops_dropped})
    built, option_id = _run(
        engine, tmp_path, walk_executor, backend, before=_baseline_citing(engine, seeded)
    )

    with engine.connect() as conn:
        held = {
            document_handle(tss_id)
            for tss_id in held_documents(
                conn, task_id=built.task_id, scope_id=_row(engine, option_id).evidence_scope_id
            )
        }
    page_input = next(
        _user_message(m) for step, m in backend.structured_calls if step == "page_write"
    )
    briefs = [brief for kind_briefs in backend.briefs.values() for brief in kind_briefs]
    assert document_handle(seeded["Baseline paper kept"]) in held
    assert document_handle(seeded["Dropped baseline paper"]) not in held
    for text in [page_input, *briefs]:
        assert set(_HANDLE.findall(text)) <= held


def test_a_page_sentence_citing_a_held_baseline_document_passes_the_citation_check(
    engine: Engine, tmp_path: Path, walk_executor: ThreadPoolExecutor
) -> None:
    seeded: dict[str, uuid.UUID] = {}

    def page(messages: list[ChatCompletionMessageParam]) -> BaseModel:
        wire = stub_option_page(messages)
        assert isinstance(wire, OptionPageWire)
        sentence = wire.sections[1].paragraphs[0].sentences[0]
        sentence.text = "Full text."
        sentence.kind = "sourced"
        sentence.cites = [f"{document_handle(seeded['Baseline paper kept'])} L1-1"]
        return wire

    _built, option_id = _run(
        engine,
        tmp_path,
        walk_executor,
        _Chained(answers={"option_screen": _screen_drops_dropped, "page_write": page}),
        before=_baseline_citing(engine, seeded),
    )

    row = _row(engine, option_id)
    with engine.connect() as conn:
        payloads = list(
            conn.execute(
                select(annotation.c.payload).where(
                    annotation.c.block_id.in_(
                        [uuid.UUID(section["block_id"]) for section in row.sections]
                    )
                )
            ).scalars()
        )
    (cited,) = [payload for payload in payloads if payload.get("cites")]
    assert [cite["task_source_snapshot_id"] for cite in cited["cites"]] == [
        str(seeded["Baseline paper kept"])
    ]
    assert cited["flagged"] is False
    assert row.basis["held_from_baseline"] == 1
