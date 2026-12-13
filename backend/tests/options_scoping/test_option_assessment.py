"""One option's assessment, from the search plan to the six working papers.

Each test starts an assessment through the route on a built longlist task,
with an OpenAlex-shaped search backend that answers each planned query with
its own records and the stub reads backend, then reads the stored rows. The
tests that only read share one assessment (``walked``); a test with its own
input runs its own.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import openai
import pytest
from openai.lib._parsing._responses import type_to_text_format_param
from openai.types.responses import EasyInputMessageParam
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from policy_atlas.api.deps import get_runner_backends
from policy_atlas.core import events, limits
from policy_atlas.core.schema import (
    capability_run,
    chunk,
    chunk_embedding,
    document_read,
    option,
    option_assessment,
    runs,
    scoping_paper,
    source_screening_result,
    source_snapshot,
    task_source_snapshot,
)
from policy_atlas.evidence_search.sourcing.acquire import BackendCaps
from policy_atlas.options_scoping.assess.analyst_prompt import (
    OPTION_FIRST_PAPERS,
    OPTION_PAPER_QUESTIONS,
    HappenedPaperWire,
    OptionPaperKind,
    build_option_analyst_brief,
    option_paper_wire,
)
from policy_atlas.options_scoping.assess.inputs import held_documents
from policy_atlas.options_scoping.assess.limits import OPTION_LANE_SEARCH_LIMIT
from policy_atlas.options_scoping.assess.map_prompt import OptionMapWire
from policy_atlas.options_scoping.assess.placement_prompt import (
    Placement,
    build_option_placement_messages,
)
from policy_atlas.options_scoping.assess.scheme_ledger_prompt import SchemeLedgerWire
from policy_atlas.options_scoping.assess.screen_prompt import OptionScreenWire
from policy_atlas.options_scoping.assess.search_plan import planned_groups
from policy_atlas.options_scoping.assess.search_plan_prompt import LANES
from policy_atlas.options_scoping.reads.analyst_prompt import build_analyst_messages
from policy_atlas.options_scoping.reads.limits import FIRST_READ_WIDTH
from policy_atlas.options_scoping.reads.reads_backend import (
    OpenAIReadsBackend,
    StubReadsBackend,
    _data_after,
)
from policy_atlas.options_scoping.reads.tools import DocumentTools
from policy_atlas.runtime.runner import RunnerBackends
from tests.api.org_support import tenancy_client
from tests.api.resource_support import (  # noqa: F401 — autouse teardown
    await_walks_ended,
    delete_committed_tasks,
    end_walks,
    remove_committed_tasks_after_walks,
)
from tests.api.test_longlist_routes import _Built, _org_build
from tests.helpers import (
    oa_record,
    seed_baseline,
    seed_ingested_full_text,
    seed_screening_result,
    seed_source,
    structured_response,
)
from tests.options_scoping.test_assessment_walks import _assess, _shortlist

#: The record each lane's stub query finds; ``against`` finds one the screen drops.
_RECORDS: dict[str, dict[str, Any]] = {
    "stub effects": oa_record(rid="https://openalex.org/W8101", title="A review of effects"),
    "stub schemes": oa_record(
        rid="https://openalex.org/W8102", title="A scheme with no abstract", abstract=None
    ),
    "stub against": oa_record(rid="https://openalex.org/W8103", title="Dropped paper"),
}


class _PerQuery:
    """An OpenAlex-shaped backend: each query finds the records of :data:`_RECORDS`."""

    name = "openalex"
    trust_class = "academic_aggregator"
    mode = "scripted"
    caps = BackendCaps(has_snowball=False, has_title_lookup=False)

    def search(self, query: str, **_kwargs: Any) -> list[dict[str, Any]]:
        record = _RECORDS.get(query)
        return [record] if record is not None else []

    def search_semantic(self, text: str, **_kwargs: Any) -> list[dict[str, Any]]:
        return []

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


def _screen(messages: list[EasyInputMessageParam]) -> BaseModel:
    """Keep every document but the one titled "Dropped paper"."""
    documents = _data_after(messages, "the lane\nthat found it):")
    return OptionScreenWire.model_validate(
        {
            "decisions": [
                {
                    "id": item["id"],
                    "keep": item["title"] != "Dropped paper",
                    "about": "option",
                    "worth": 3,
                    "why": "Stub.",
                }
                for item in documents
            ]
        }
    )


def _ledger(messages: list[EasyInputMessageParam]) -> BaseModel:
    """One scheme named by every record, and one handle no document has."""
    records = _data_after(messages, "start and state):")
    return SchemeLedgerWire.model_validate(
        {
            "schemes": [
                {
                    "name": "A scheme",
                    "place": "Wales",
                    "country": "United Kingdom",
                    "period": "2019",
                    "state": "in_force",
                    "kind": "option",
                    "relative_of": None,
                    "documents": [*(record["id"] for record in records), "DFFFFFFFF"],
                    "has_evaluation": False,
                    "has_official_appraisal": False,
                }
            ],
            "named_not_held": [],
            "unsure": [],
        }
    )


def _map(messages: list[EasyInputMessageParam]) -> BaseModel:
    """One theme over every document, and a core document no document has."""
    catalogue = _data_after(messages, "notes cover):")
    return OptionMapWire.model_validate(
        {
            "questions": [
                {
                    "question": "happened",
                    "themes": [
                        {
                            "label": "Effects",
                            "about": "Stub.",
                            "documents": [entry["id"] for entry in catalogue],
                        }
                    ],
                }
            ],
            "core": [{"id": "DFFFFFFFF", "why": "Stub."}],
            "splits": [],
            "thin": [],
        }
    )


def _brief_text(opening: list[Any]) -> str:
    """An analyst's user message, its text parts joined."""
    return "".join(part["text"] for part in opening[-1]["content"])


def _paper_fields(kind: str) -> dict[str, Any]:
    return {
        "paper_markdown": f"The {kind} paper.",
        "how_sure": "Fairly.",
        "looked_for_not_found": [],
    }


class _Analysts(StubReadsBackend):
    """Analysts that name their paper by its question; one kind can be made to fail."""

    def __init__(self, failing: str | None = None, **kwargs: Any) -> None:
        super().__init__(
            answers={"option_screen": _screen, "scheme_ledger": _ledger, "option_map": _map,
                     **kwargs.pop("answers", {})},
            **kwargs,
        )
        self.failing = failing
        self.briefs: dict[str, list[str]] = {}

    def analyst_turn(self, **kwargs: Any) -> Any:
        brief = _brief_text(kwargs["opening"])
        kind = next(
            k for k, q in OPTION_PAPER_QUESTIONS.items() if f"YOUR QUESTION: {q}" in brief
        )
        with self._lock:
            self.briefs.setdefault(kind, []).append(brief)
        if kind == self.failing:
            raise RuntimeError("the model call failed")
        if kind == "happened":
            paper = HappenedPaperWire.model_validate(
                {
                    **_paper_fields(kind),
                    "boxes": [
                        {"ref": "b1", "layer": "input", "text": "The option."},
                        {"ref": "b2", "layer": "impact", "text": "Fewer out of work."},
                    ],
                    "links": [
                        {
                            "ref": "s1",
                            "source": "b1",
                            "target": "b2",
                            "sentence": "If the option, then fewer, because.",
                            "known": "Little.",
                            "conditions": [],
                            "documents": [],
                        }
                    ],
                    "leap": "s1",
                    "leap_why": "Nothing measured it.",
                }
            )
            return {"paper": paper, "tool_calls": []}, None
        stub = super().analyst_turn(**kwargs)[0]["paper"]
        assert stub is not None
        return {
            "paper": stub.model_copy(update={"paper_markdown": f"The {kind} paper."}),
            "tool_calls": [],
        }, None


def _client(
    tmp_path: Path, backend: StubReadsBackend, search: Any = None, **kwargs: Any
) -> Any:
    def backends() -> RunnerBackends:
        return RunnerBackends(search_backends=[search or _PerQuery()], reads=backend, **kwargs)

    overrides: dict[Callable[..., object], Callable[..., object]] = {
        get_runner_backends: backends,
    }
    return tenancy_client(tmp_path, overrides=overrides)


def _run(
    engine: Engine,
    tmp_path: Path,
    backend: StubReadsBackend,
    before: Callable[[_Built, uuid.UUID], None] | None = None,
    runs: int = 1,
    between: Callable[[], None] | None = None,
    search: Any = None,
    after: Callable[[Any, Any, _Built, uuid.UUID], None] | None = None,
    **backends: Any,
) -> tuple[_Built, uuid.UUID]:
    """Assess "Youth guarantee" ``runs`` times; return the build and the option.

    ``after`` is called with the client, the owner, the build and the option
    while the client is open.
    """
    with _client(tmp_path, backend, search, **backends) as (
        client,
        (owner, colleague, _),
    ):
        built = _org_build(engine, owner, colleague, linked=False)
        (option_id,) = _shortlist(engine, built, "Youth guarantee")
        if before is not None:
            before(built, option_id)
        for index in range(runs):
            if index and between is not None:
                between()
            _assess(client, engine, built, owner)
        if after is not None:
            after(client, owner, built, option_id)
    return built, option_id


def _assessments(engine: Engine, option_id: uuid.UUID) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(option_assessment)
                .where(option_assessment.c.option_id == option_id)
                .order_by(option_assessment.c.generation)
            )
        )


def _documents(engine: Engine, task_id: uuid.UUID) -> dict[str, uuid.UUID]:
    """The task's documents by title."""
    with engine.connect() as conn:
        return {
            row.title: row.task_source_snapshot_id
            for row in conn.execute(
                select(
                    task_source_snapshot.c.task_source_snapshot_id,
                    source_snapshot.c.metadata["title"].astext.label("title"),
                )
                .join(
                    source_snapshot,
                    source_snapshot.c.source_snapshot_id
                    == task_source_snapshot.c.source_snapshot_id,
                )
                .where(task_source_snapshot.c.task_id == task_id)
            )
        }


def _papers(engine: Engine, assessment_id: uuid.UUID) -> dict[str, Any]:
    with engine.connect() as conn:
        return {
            row.kind: row
            for row in conn.execute(
                select(scoping_paper).where(
                    scoping_paper.c.option_assessment_id == assessment_id
                )
            )
        }


def _user_message(messages: list[Any]) -> str:
    return str(messages[-1]["content"])


@pytest.fixture(scope="module")
def walked(
    engine: Engine, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[tuple[_Built, uuid.UUID, _Analysts]]:
    """One assessment on the plain stub analysts, for the tests that only read it.

    No test that uses it writes: a test that needs another input or changes a
    row runs its own assessment.
    """
    backend = _Analysts()
    built, option_id = _run(engine, tmp_path_factory.mktemp("walked"), backend)
    yield built, option_id, backend
    await_walks_ended(engine, [built.task_id])
    delete_committed_tasks(engine, [built.task_id])


# --- the search plan ---------------------------------------------------------------


@pytest.mark.slow
def test_the_stored_search_plan_has_six_lanes_and_a_mechanism_and_acquire_runs_its_queries(
    engine: Engine, walked: tuple[_Built, uuid.UUID, _Analysts]
) -> None:
    built, option_id, _ = walked

    (row,) = _assessments(engine, option_id)
    assert [lane["lane"] for lane in row.search_plan["lanes"]] == list(LANES)
    assert row.search_plan["mechanism"] == "A stub mechanism."
    with engine.connect() as conn:
        run = {
            entry["payload"]["query"]
            for entry in events.read(conn, built.task_id, event_types=["search.executed"])
            if entry["payload"]["evidence_scope_id"] == str(row.evidence_scope_id)
        }
    assert run == {f"stub {lane}" for lane in LANES}
    assert row.basis["searches_planned"] == 6
    assert row.basis["searches_run"] == 6


def test_each_lane_runs_at_most_its_limit_of_searches_and_the_rest_are_counted() -> None:
    def lane(name: str, count: int) -> dict[str, Any]:
        return {
            "lane": name,
            "searches": [
                {"search": {"source": "openalex", "query": f"{name} {index}"}, "why": "x"}
                for index in range(count)
            ],
        }

    plan = {"lanes": [lane(LANES[0], OPTION_LANE_SEARCH_LIMIT + 3), lane(LANES[1], 2)]}

    groups, cut = planned_groups(plan)

    assert cut == 3
    assert [query["query"] for query in groups[0]["queries"]] == [
        f"{LANES[0]} {index}" for index in range(OPTION_LANE_SEARCH_LIMIT)
    ]
    assert len(groups[1]["queries"]) == 2


def test_each_kept_document_keeps_the_lane_that_found_it(
    engine: Engine, walked: tuple[_Built, uuid.UUID, _Analysts]
) -> None:
    built, option_id, _ = walked

    (row,) = _assessments(engine, option_id)
    documents = _documents(engine, built.task_id)
    stored = row.basis["documents"]
    assert stored[str(documents["A review of effects"])]["lane"] == "effects"
    assert stored[str(documents["A scheme with no abstract"])]["lane"] == "schemes"
    assert stored[str(documents["A review of effects"])]["about"] == "option"
    assert stored[str(documents["A review of effects"])]["worth"] == 3


@pytest.mark.slow
def test_an_option_in_place_in_part_sends_what_exists_and_what_would_be_new(
    engine: Engine, tmp_path: Path
) -> None:
    def in_part(built: _Built, option_id: uuid.UUID) -> None:
        with engine.begin() as conn:
            conn.execute(
                option.update()
                .where(option.c.option_id == option_id)
                .values(
                    status="in_place_in_part",
                    status_basis={
                        "where": "Wales",
                        "date": "2022",
                        "phrase": "a guarantee for under-19s in Wales",
                        "home_government": "The UK Government",
                        "measures": [],
                    },
                    status_also_in=["Scotland"],
                    would_be_new="It would cover everyone under 25.",
                )
            )

    backend = _Analysts()
    _run(engine, tmp_path, backend, before=in_part)

    plan_input = next(
        _user_message(messages)
        for step, messages in backend.structured_calls
        if step == "option_search_plan"
    )
    (status_brief,) = backend.briefs["status"]
    for sent in (plan_input, status_brief):
        assert "It is in place here in part" in sent
        assert "What exists: a guarantee for under-19s in Wales." in sent
        assert "What would be new: It would cover everyone under 25." in sent


@pytest.mark.slow
def test_a_users_correction_of_a_baseline_measure_reaches_the_analysts(
    engine: Engine, tmp_path: Path
) -> None:
    def baseline(built: _Built, option_id: uuid.UUID) -> None:
        with engine.begin() as conn:
            seed_baseline(
                conn,
                task_id=built.task_id,
                scope_id=built.scope_id,
                run_id=built.run_id,
                measures=[
                    {
                        "name": "Kickstart, as the user corrected it",
                        "changed_from": {"name": "Kickstart"},
                    }
                ],
            )

    backend = _Analysts()
    _run(engine, tmp_path, backend, before=baseline)

    for kind in OPTION_FIRST_PAPERS:
        (brief,) = backend.briefs[kind]
        assert "Kickstart, as the user corrected it" in brief
        assert '"changed_by_user": true' in brief


# --- the screen and the reads -------------------------------------------------------


def test_a_document_with_no_full_text_is_held_and_marked_abstract_only(
    engine: Engine, walked: tuple[_Built, uuid.UUID, _Analysts]
) -> None:
    built, option_id, _ = walked

    (row,) = _assessments(engine, option_id)
    held = _documents(engine, built.task_id)["A scheme with no abstract"]
    assert row.basis["documents"][str(held)]["keep"] is True
    assert row.basis["documents"][str(held)]["text"] == "abstract only"
    assert (row.basis["documents_found"], row.basis["held"]) == (3, 2)
    assert (row.basis["read_in_full"], row.basis["abstract_only"]) == (0, 2)


def test_a_screened_out_document_gets_no_first_read(
    engine: Engine, walked: tuple[_Built, uuid.UUID, _Analysts]
) -> None:
    built, option_id, _ = walked

    (row,) = _assessments(engine, option_id)
    documents = _documents(engine, built.task_id)
    with engine.connect() as conn:
        read = set(
            conn.execute(
                select(document_read.c.task_source_snapshot_id)
                .where(document_read.c.task_id == built.task_id)
                .where(document_read.c.purpose == "first_read")
            ).scalars()
        )
    assert row.basis["documents"][str(documents["Dropped paper"])]["keep"] is False
    assert documents["Dropped paper"] not in read
    assert {documents["A review of effects"], documents["A scheme with no abstract"]} <= read


@pytest.mark.slow
def test_a_failed_screen_batch_keeps_its_documents(
    engine: Engine, tmp_path: Path
) -> None:
    def broken(messages: list[EasyInputMessageParam]) -> BaseModel:
        raise RuntimeError("the screen call failed")

    built, option_id = _run(
        engine, tmp_path, _Analysts(answers={"option_screen": broken})
    )

    (row,) = _assessments(engine, option_id)
    assert row.state == "assessed"
    decisions = row.basis["documents"].values()
    assert len(decisions) == 3
    assert all(item["keep"] is True and item["screened"] is False for item in decisions)
    assert row.basis["held"] == 3


def _baseline_documents(
    engine: Engine, seeded: dict[str, uuid.UUID] | None = None
) -> Callable[[_Built, uuid.UUID], None]:
    """Seed a baseline whose screen kept three documents: two held in full, one not.

    ``seeded`` receives each document's row by title.
    """

    def before(built: _Built, option_id: uuid.UUID) -> None:
        with engine.begin() as conn:
            seed_baseline(
                conn, task_id=built.task_id, scope_id=built.scope_id, run_id=built.run_id
            )
            scope_id = conn.execute(
                select(capability_run.c.evidence_scope_id)
                .join(runs, runs.c.capability_run_id == capability_run.c.capability_run_id)
                .where(runs.c.run_id == built.run_id)
            ).scalar_one()
            for title, in_full in (
                ("Baseline paper kept", True),
                ("Dropped baseline paper", True),
                ("Baseline paper with an abstract only", False),
            ):
                _, tss_id = seed_source(
                    conn,
                    built.task_id,
                    {"title": title, "abstract": "An abstract.", "backend": "openalex"},
                )
                seed_screening_result(conn, built.task_id, built.run_id, scope_id, tss_id)
                if seeded is not None:
                    seeded[title] = tss_id
                if in_full:
                    seed_ingested_full_text(conn, tss_id=tss_id, chunks=["Full text."])
                    conn.execute(
                        document_read.insert().values(
                            document_read_id=uuid.uuid4(),
                            task_id=built.task_id,
                            task_source_snapshot_id=tss_id,
                            purpose="first_read",
                            step="first_read",
                            prompt_version="first_read_v1",
                            line_policy="lines_v1",
                            content={"notes": []},
                            created_at=datetime.now(UTC),
                        )
                    )

    return before


def _screen_drops_dropped(messages: list[EasyInputMessageParam]) -> BaseModel:
    """Keep every document whose title does not start with "Dropped"."""
    documents = _data_after(messages, "the lane\nthat found it):")
    return OptionScreenWire.model_validate(
        {
            "decisions": [
                {
                    "id": item["id"],
                    "keep": not str(item["title"]).startswith("Dropped"),
                    "about": "option",
                    "worth": 3,
                    "why": "Stub.",
                }
                for item in documents
            ]
        }
    )


def _option_screen_rows(engine: Engine, scope_id: uuid.UUID) -> dict[uuid.UUID, str]:
    with engine.connect() as conn:
        return {
            row.task_source_snapshot_id: row.status
            for row in conn.execute(
                select(
                    source_screening_result.c.task_source_snapshot_id,
                    source_screening_result.c.status,
                )
                .where(source_screening_result.c.evidence_scope_id == scope_id)
                .where(source_screening_result.c.screen_stage == 1)
            )
        }


@pytest.mark.slow
def test_a_baseline_document_held_in_full_that_the_screen_keeps_is_held_by_the_option(
    engine: Engine, tmp_path: Path
) -> None:
    built, option_id = _run(
        engine,
        tmp_path,
        _Analysts(answers={"option_screen": _screen_drops_dropped}),
        before=_baseline_documents(engine),
    )

    (row,) = _assessments(engine, option_id)
    documents = _documents(engine, built.task_id)
    kept = documents["Baseline paper kept"]
    dropped = documents["Dropped baseline paper"]
    abstract_only = documents["Baseline paper with an abstract only"]
    screen_rows = _option_screen_rows(engine, row.evidence_scope_id)
    with engine.connect() as conn:
        held = held_documents(conn, task_id=built.task_id, scope_id=row.evidence_scope_id)
        first_reads = conn.execute(
            select(func.count())
            .select_from(document_read)
            .where(document_read.c.task_source_snapshot_id == kept)
            .where(document_read.c.purpose == "first_read")
        ).scalar_one()

    assert screen_rows[kept] == "relevant"
    assert kept in held
    assert row.basis["documents"][str(kept)]["from_baseline"] is True
    assert first_reads == 1
    assert screen_rows[dropped] == "not_relevant"
    assert dropped not in held
    assert abstract_only not in screen_rows
    assert str(abstract_only) not in row.basis["documents"]
    assert row.basis["documents_found"] == 3
    assert row.basis["held_from_baseline"] == 1


@pytest.mark.slow
def test_a_failed_carried_batch_is_dropped_while_a_failed_own_batch_is_kept(
    engine: Engine, tmp_path: Path
) -> None:
    def broken(messages: list[EasyInputMessageParam]) -> BaseModel:
        raise RuntimeError("the screen call failed")

    built, option_id = _run(
        engine,
        tmp_path,
        _Analysts(answers={"option_screen": broken}),
        before=_baseline_documents(engine),
    )

    (row,) = _assessments(engine, option_id)
    documents = _documents(engine, built.task_id)
    with engine.connect() as conn:
        held = set(held_documents(conn, task_id=built.task_id, scope_id=row.evidence_scope_id))
    assert documents["A review of effects"] in held
    assert documents["Dropped paper"] in held
    assert documents["Baseline paper kept"] not in held
    assert documents["Dropped baseline paper"] not in held
    assert row.basis["held"] == 3
    assert row.basis["held_from_baseline"] == 0


@pytest.mark.slow
def test_an_option_screen_call_runs_while_every_first_read_slot_is_taken(
    engine: Engine, tmp_path: Path
) -> None:
    screened = threading.Event()

    def screen(messages: list[EasyInputMessageParam]) -> BaseModel:
        screened.set()
        return _screen(messages)

    walk = threading.Thread(
        target=_run,
        args=(engine, tmp_path, _Analysts(answers={"option_screen": screen})),
    )
    read_slots = limits.slots("read")
    with contextlib.ExitStack() as every_slot:
        for _ in range(FIRST_READ_WIDTH):
            every_slot.enter_context(read_slots.slot(None))
        walk.start()
        assert screened.wait(timeout=120)
    walk.join(timeout=300)
    assert not walk.is_alive()


# --- the ledger and the map ---------------------------------------------------------


def test_the_scheme_ledger_is_stored_without_handles_no_document_has(
    engine: Engine, walked: tuple[_Built, uuid.UUID, _Analysts]
) -> None:
    _built, option_id, _ = walked

    (row,) = _assessments(engine, option_id)
    (scheme,) = row.scheme_ledger["schemes"]
    assert len(scheme["documents"]) == 2
    assert "DFFFFFFFF" not in scheme["documents"]
    assert row.scheme_ledger["dropped_handles"] == 1


def test_the_map_is_stored_without_handles_no_document_has(
    engine: Engine, walked: tuple[_Built, uuid.UUID, _Analysts]
) -> None:
    _built, option_id, _ = walked

    (row,) = _assessments(engine, option_id)
    (question,) = row.map["questions"]
    assert len(question["themes"][0]["documents"]) == 2
    assert row.map["core"] == []
    assert row.map["dropped_handles"] == 1


# --- the papers ---------------------------------------------------------------------


def test_the_here_and_impact_papers_share_the_status_papers_answer_format() -> None:
    status = type_to_text_format_param(option_paper_wire("status"))

    for kind in ("here", "impact"):
        assert type_to_text_format_param(option_paper_wire(kind)) == status
    assert "rows" not in OPTION_PAPER_QUESTIONS["here"]


_BRIEF_INPUTS: dict[str, str] = {
    "question": "What reduces rough sleeping?",
    "where": "England",
    "today": "2026-11-30",
    "option": "Housing First.",
    "mechanism": "Homes first.",
    "status": "Not yet checked.",
    "baseline": "No baseline sections.",
    "counts": "1 documents held.",
    "ledger_json": "{}",
    "map_json": "{}",
}


def _first_turn_body(
    monkeypatch: pytest.MonkeyPatch, kind: OptionPaperKind, other_papers: str = ""
) -> dict[str, Any]:
    """The request body of one option paper's first turn, as sent to the provider."""
    sent: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=structured_response(_paper_fields(kind)).to_dict())

    monkeypatch.setattr(
        "policy_atlas.core.openai_client.OpenAI",
        lambda **kwargs: openai.OpenAI(
            **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(handle))
        ),
    )
    brief = build_option_analyst_brief(kind=kind, other_papers=other_papers, **_BRIEF_INPUTS)
    OpenAIReadsBackend(api_key="throwaway").analyst_turn(
        step="option_analyst",
        opening=build_analyst_messages(brief=brief),
        transcript=[],
        wire=option_paper_wire(kind),
        final_message=None,
        prompt_version="v1",
    )
    (body,) = sent
    return body


def _user_parts(body: dict[str, Any]) -> list[dict[str, Any]]:
    (user,) = [item for item in body["input"] if item.get("role") == "user"]
    parts: list[dict[str, Any]] = user["content"]
    return parts


def _before_user(body: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = body["input"]
    return items[: next(i for i, item in enumerate(items) if item.get("role") == "user")]


def test_two_papers_of_one_format_send_the_same_start_up_to_its_breakpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status = _first_turn_body(monkeypatch, "status")
    views = _first_turn_body(monkeypatch, "views")

    shared = _user_parts(status)[0]
    assert "prompt_cache_breakpoint" in shared
    assert _user_parts(views)[0] == shared
    assert _before_user(status) == _before_user(views)
    assert (status["text"], status["tools"]) == (views["text"], views["tools"])
    assert _user_parts(status)[-1] != _user_parts(views)[-1]
    assert "prompt_cache_breakpoint" not in _user_parts(status)[-1]


@pytest.mark.parametrize("kind", ["here", "impact"])
def test_the_last_papers_put_a_second_breakpoint_after_the_colleagues_papers(
    monkeypatch: pytest.MonkeyPatch, kind: OptionPaperKind
) -> None:
    status = _first_turn_body(monkeypatch, "status")
    last = _first_turn_body(monkeypatch, kind, other_papers="QUESTION: Q?\n\nThe status paper.")

    shared, colleagues, own = _user_parts(last)
    assert shared == _user_parts(status)[0]
    assert "The status paper." in colleagues["text"]
    assert "prompt_cache_breakpoint" in colleagues
    assert own["text"].lstrip().startswith("YOUR QUESTION: ")
    assert "prompt_cache_breakpoint" not in own


class _Staggered(_Analysts):
    """Analysts that log each paper's first call; the ``status`` leader's first turn
    returns only once ``happened`` has started."""

    def __init__(self, failing: str | None = None) -> None:
        super().__init__(failing=failing)
        self.log: list[tuple[str, float]] = []
        self.happened_started = threading.Event()

    def analyst_turn(self, **kwargs: Any) -> Any:
        brief = _brief_text(kwargs["opening"])
        kind = next(
            k for k, q in OPTION_PAPER_QUESTIONS.items() if f"YOUR QUESTION: {q}" in brief
        )
        if not kwargs["transcript"]:
            with self._lock:
                self.log.append((f"{kind} starts", time.monotonic()))
            if kind == "happened":
                self.happened_started.set()
            if kind == "status" and self.failing != "status":
                assert self.happened_started.wait(timeout=20)
                with self._lock:
                    self.log.append(("status returns", time.monotonic()))
        return super().analyst_turn(**kwargs)


@pytest.mark.slow
def test_followers_start_after_the_leaders_first_turn_and_happened_starts_at_once(
    engine: Engine, tmp_path: Path
) -> None:
    backend = _Staggered()
    _run(engine, tmp_path, backend)

    order = [event for event, _ in backend.log]
    returned = order.index("status returns")
    assert order.index("happened starts") < returned
    assert order.index("views starts") > returned
    assert order.index("takes starts") > returned


@pytest.mark.slow
def test_a_leader_that_fails_still_frees_its_followers(
    engine: Engine, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("policy_atlas.options_scoping.reads.analyst.FOLLOWER_WAIT_S", 300.0)
    backend = _Staggered(failing="status")
    _built, option_id = _run(engine, tmp_path, backend)

    at: dict[str, float] = {}
    for event, when in backend.log:
        at.setdefault(event, when)  # the first attempt of each
    assert at["views starts"] - at["status starts"] < 60
    assert at["takes starts"] - at["status starts"] < 60
    (row,) = _assessments(engine, option_id)
    assert {"views", "takes"} <= set(_papers(engine, row.option_assessment_id))


def _map_with_every_document_core(messages: list[EasyInputMessageParam]) -> BaseModel:
    mapped = _map(messages).model_dump()
    catalogue = _data_after(messages, "notes cover):")
    mapped["core"] = [{"id": entry["id"], "why": "Stub."} for entry in catalogue]
    return OptionMapWire.model_validate(mapped)


@pytest.mark.slow
def test_the_shared_part_holds_the_notes_of_each_core_document_as_the_tool_returns_them(
    engine: Engine, tmp_path: Path
) -> None:
    backend = _Analysts(answers={"option_map": _map_with_every_document_core})
    _built, option_id = _run(engine, tmp_path, backend)

    (row,) = _assessments(engine, option_id)
    core = [entry["id"] for entry in row.map["core"]]
    assert core
    with engine.connect() as conn:
        tools = DocumentTools(
            db=conn,
            task_id=row.task_id,
            held=frozenset(_documents(engine, row.task_id).values()),
            purpose="analyst",
            step="option_analyst",
            prompt_version="v1",
        )
        expected = [
            json.dumps(tools.document_notes(handle), ensure_ascii=False, sort_keys=True)
            for handle in core
        ]
    shared = {opening[-1]["content"][0]["text"] for _, opening, _ in backend.analyst_calls}
    (text,) = shared  # one shared part for all six papers
    assert "Notes of the core documents" in text
    for notes in expected:
        assert f"\n{notes}\n" in text


def test_six_papers_are_stored_and_the_last_two_read_the_first_four(
    engine: Engine, walked: tuple[_Built, uuid.UUID, _Analysts]
) -> None:
    _built, option_id, backend = walked

    (row,) = _assessments(engine, option_id)
    papers = _papers(engine, row.option_assessment_id)
    assert sorted(papers) == sorted(OPTION_PAPER_QUESTIONS)
    assert papers["views"].content == "The views paper."
    for kind in ("here", "impact"):
        (brief,) = backend.briefs[kind]
        for first in OPTION_FIRST_PAPERS:
            assert f"The {first} paper." in brief


def test_the_happened_papers_chain_is_in_its_meta(
    engine: Engine, walked: tuple[_Built, uuid.UUID, _Analysts]
) -> None:
    _built, option_id, _ = walked

    (row,) = _assessments(engine, option_id)
    meta = _papers(engine, row.option_assessment_id)["happened"].meta
    assert [box["ref"] for box in meta["boxes"]] == ["b1", "b2"]
    assert [link["ref"] for link in meta["links"]] == ["s1"]
    assert (meta["leap"], meta["leap_why"]) == ("s1", "Nothing measured it.")
    assert meta["tool_calls"] == 0


class _CountingSearch(_PerQuery):
    """The per-query search backend, counting its searches."""

    def __init__(self) -> None:
        self.calls = 0

    def search(self, query: str, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls += 1
        return super().search(query, **kwargs)


@pytest.fixture(scope="module")
def rerun_after_a_failed_analyst(
    engine: Engine, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[tuple[uuid.UUID, _Analysts, _CountingSearch, dict[str, int]]]:
    """An assessment whose ``views`` analyst fails, then its rerun with every analyst well.

    Yields the option, the stub, the search backend and the counts taken
    between the two runs.
    """
    backend = _Analysts(failing="views")
    search = _CountingSearch()
    counted: dict[str, int] = {}

    def heal() -> None:
        backend.failing = None
        backend.briefs.clear()
        counted["structured"] = len(backend.structured_calls)
        counted["first_reads"] = len(backend.calls)
        counted["searches"] = search.calls

    built, option_id = _run(
        engine, tmp_path_factory.mktemp("rerun"), backend, runs=2, between=heal, search=search
    )
    yield option_id, backend, search, counted
    await_walks_ended(engine, [built.task_id])
    delete_committed_tasks(engine, [built.task_id])


_Rerun = tuple[uuid.UUID, _Analysts, _CountingSearch, dict[str, int]]


@pytest.mark.slow
def test_a_failed_analyst_keeps_the_others_papers_and_a_rerun_makes_only_its_paper(
    engine: Engine, rerun_after_a_failed_analyst: _Rerun
) -> None:
    option_id, backend, _search, counted = rerun_after_a_failed_analyst

    first, second = _assessments(engine, option_id)
    assert first.state == "failed"
    assert sorted(_papers(engine, first.option_assessment_id)) == [
        "happened", "status", "takes"
    ]
    assert second.state == "assessed"
    assert sorted(_papers(engine, second.option_assessment_id)) == ["here", "impact", "views"]
    assert sorted(backend.briefs) == ["here", "impact", "views"]
    # The steps the first run finished make no call again; the later steps run once.
    assert {step for step, _ in backend.structured_calls[counted["structured"]:]}.isdisjoint(
        {"option_search_plan", "option_screen", "scheme_ledger", "option_map"}
    )
    assert len(backend.calls) == counted["first_reads"]


def test_a_rerun_of_a_failed_option_makes_no_search_and_keeps_its_documents(
    engine: Engine, rerun_after_a_failed_analyst: _Rerun
) -> None:
    option_id, _backend, search, counted = rerun_after_a_failed_analyst

    first, second = _assessments(engine, option_id)
    assert counted["searches"] > 0
    assert search.calls == counted["searches"]
    assert second.state == "assessed"
    assert (second.basis["documents_found"], second.basis["held"]) == (
        first.basis["documents_found"], first.basis["held"]
    )
    assert second.basis["searches_run"] == first.basis["searches_run"]


def test_an_option_assessment_writes_no_embedding(
    engine: Engine, walked: tuple[_Built, uuid.UUID, _Analysts]
) -> None:
    built, _option_id, _ = walked

    with engine.connect() as conn:
        vectors = conn.execute(
            select(func.count())
            .select_from(
                chunk_embedding.join(chunk, chunk.c.chunk_id == chunk_embedding.c.chunk_id)
            )
            .where(
                chunk.c.source_snapshot_id.in_(
                    select(task_source_snapshot.c.source_snapshot_id).where(
                        task_source_snapshot.c.task_id == built.task_id
                    )
                )
            )
        ).scalar_one()
    assert len(_documents(engine, built.task_id)) >= 3
    assert vectors == 0


# --- the claims step ----------------------------------------------------------------


def test_the_placement_call_asks_for_the_documents_own_words_and_keeps_the_support_words() -> (
    None
):
    messages = build_option_placement_messages(option="o", step="s", documents_json="[]")
    system = str(messages[0]["content"])
    fields = Placement.model_json_schema()["properties"]

    assert "The quote is the document's own words" in system
    assert "never from a note's summary" in system
    assert "the document's own words" in fields["quote"]["description"]
    for word in ("strong:", "weak:", "mixed:", "refutes:", "not_about:"):
        assert word in fields["support"]["description"]
