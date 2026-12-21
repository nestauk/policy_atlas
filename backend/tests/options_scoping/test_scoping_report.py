"""The report over the assessed options: what it covers, what it stores, its read and rewrite.

Each test assesses shortlisted options of a built longlist task through the
start route with the stub reads backend (no search backend), then reads the
stored ``scoping_report`` row, the writer's messages or the report routes.
Tests that only read the same assessment share it (the module fixtures); a
test that changes a row or needs its own input runs its own.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from openai.types.responses import EasyInputMessageParam
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from policy_atlas.api.deps import get_runner_backends
from policy_atlas.core.schema import (
    annotation,
    capability_run,
    option,
    option_assessment,
    scoping_report,
    synthesis_result,
)
from policy_atlas.evidence_search.synthesis.grounding_judge import StubGroundingJudgeBackend
from policy_atlas.options_scoping.assess.report import scope_line
from policy_atlas.options_scoping.assess.report_prompt import (
    CURRENT_POLICY_ROW,
    ScopingReportWire,
)
from policy_atlas.options_scoping.reads.reads_backend import StubReadsBackend, stub_scoping_report
from policy_atlas.runtime import harness
from policy_atlas.runtime.runner import COMPONENT_RETRY_CAP, RunnerBackends
from tests.api.org_support import Principal, tenancy_client
from tests.api.resource_support import (  # noqa: F401 — autouse teardown
    await_walks_ended,
    delete_committed_tasks,
    end_walks,
    remove_committed_tasks_after_walks,
)
from tests.api.test_longlist_routes import _Built, _org_build
from tests.helpers import seed_baseline
from tests.options_scoping.test_assessment_walks import (
    _assess,
    _failing_for,
    _run_on_worker,
    _shortlist,
    _wait_for_walk,
)
from tests.options_scoping.test_option_page import _FLAGGED_BLOCK, store_sentence

#: The three options in shortlist order: every place is the reader's own, so by name.
_THREE = ("Guarantee package", "Mentoring", "Youth guarantee")
#: A comparison row's cells.
_CELLS = {
    "potential_impact",
    "strength_of_evidence",
    "cost",
    "deliverability_and_timescale",
    "main_risk",
}


def _client(tmp_path: Path, reads: StubReadsBackend, **kwargs: Any) -> Any:
    def backends() -> RunnerBackends:
        return RunnerBackends(search_backends=[], reads=reads, **kwargs)

    overrides: dict[Callable[..., object], Callable[..., object]] = {
        get_runner_backends: backends,
    }
    return tenancy_client(tmp_path, overrides=overrides)


def _reports(engine: Engine, task_id: uuid.UUID) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(scoping_report)
                .where(scoping_report.c.task_id == task_id)
                .order_by(scoping_report.c.generation)
            )
        )


def _report_messages(reads: StubReadsBackend) -> list[str]:
    return [str(m[-1]["content"]) for step, m in reads.structured_calls if step == "scoping_report"]


def _read(client: Any, built: _Built, owner: Principal) -> dict[str, Any]:
    response = client.get(f"/api/v1/tasks/{built.task_id}/report", headers=owner.headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _rewrite(client: Any, built: _Built, owner: Principal) -> Any:
    return client.post(f"/api/v1/tasks/{built.task_id}/report/rewrite", headers=owner.headers)


def _set(engine: Engine, option_id: uuid.UUID, **values: Any) -> None:
    with engine.begin() as conn:
        conn.execute(option.update().where(option.c.option_id == option_id).values(**values))


@dataclass
class _Shared:
    """One finished assessment shared by the tests that only read it."""

    built: _Built
    reads: StubReadsBackend
    ids: list[uuid.UUID]
    seen: dict[str, Any] = field(default_factory=dict)


def _shared(
    engine: Engine,
    tmp_path: Path,
    names: tuple[str, ...],
    then: Callable[[Any, _Built, Principal, _Shared], None] | None = None,
    before: Callable[[_Built], None] | None = None,
) -> _Shared:
    """Assess ``names`` on a built task and call ``then`` while the client is open."""
    reads = StubReadsBackend()
    with _client(tmp_path, reads) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        if before is not None:
            before(built)
        shared = _Shared(built, reads, _shortlist(engine, built, *names))
        shared.seen["run"] = _assess(client, engine, built, owner)
        if then is not None:
            then(client, built, owner, shared)
    return shared


def _remove(engine: Engine, shared: _Shared) -> None:
    await_walks_ended(engine, [shared.built.task_id])
    delete_committed_tasks(engine, [shared.built.task_id])


@pytest.fixture(scope="module")
def three_assessed(engine: Engine, tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Shared]:
    """Three options assessed and the report read."""

    def read(client: Any, built: _Built, owner: Principal, shared: _Shared) -> None:
        shared.seen["body"] = _read(client, built, owner)

    shared = _shared(engine, tmp_path_factory.mktemp("three"), _THREE, read)
    yield shared
    _remove(engine, shared)


@pytest.fixture(scope="module")
def rewritten(engine: Engine, tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Shared]:
    """Two options assessed, a flagged sentence stored on one page, then the report rewritten.

    ``seen`` holds the stub's call counts before the rewrite and the rewrite's
    walk and status.
    """

    def rewrite(client: Any, built: _Built, owner: Principal, shared: _Shared) -> None:
        reads = shared.reads
        shared.seen["before"] = (
            len(reads.structured_calls), len(reads.calls), len(reads.analyst_calls)
        )
        with engine.begin() as conn:
            sections = conn.execute(
                select(option_assessment.c.sections)
                .where(option_assessment.c.option_id == shared.ids[1])
                .where(option_assessment.c.artefact_id.is_not(None))
            ).scalar_one()
            store_sentence(conn, uuid.UUID(sections[0]["block_id"]), _FLAGGED, flagged=True)
        started = _rewrite(client, built, owner)
        assert started.status_code == 202, started.text
        walk_id = uuid.UUID(started.json()["capability_run_id"])
        shared.seen["stored"] = _stored_run(engine, walk_id)
        _run_on_worker(client, built.task_id)
        shared.seen["walk_id"] = walk_id
        shared.seen["status"] = _wait_for_walk(engine, walk_id)

    shared = _shared(
        engine, tmp_path_factory.mktemp("rewritten"), ("Guarantee package", "Mentoring"), rewrite
    )
    yield shared
    _remove(engine, shared)


_FLAGGED = "Mentoring halved youth unemployment by 2025."
_LONG_TEXT = " ".join(f"Sentence {index} of the baseline." for index in range(6000))


@pytest.fixture(scope="module")
def on_a_baseline(engine: Engine, tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Shared]:
    """Two options assessed on a task with a long baseline; ``seen`` holds the artefact read."""

    def baseline(built: _Built) -> None:
        with engine.begin() as conn:
            seed_baseline(
                conn,
                task_id=built.task_id,
                scope_id=built.scope_id,
                run_id=built.run_id,
                sections=(("The problem now", _LONG_TEXT, "A short summary."),),
                measures=({"name": "A youth hub"},),
            )

    def read(client: Any, built: _Built, owner: Principal, shared: _Shared) -> None:
        with engine.connect() as conn:
            shared.seen["baseline_artefact"] = conn.execute(
                select(synthesis_result.c.artefact_id)
                .where(synthesis_result.c.task_id == built.task_id)
            ).scalar_one()
        shared.seen["read"] = client.get(
            f"/api/v1/tasks/{built.task_id}/artefact", headers=owner.headers
        )

    shared = _shared(
        engine,
        tmp_path_factory.mktemp("baseline"),
        ("Guarantee package", "Mentoring"),
        read,
        before=baseline,
    )
    yield shared
    _remove(engine, shared)


@pytest.fixture(scope="module")
def one_of_three_failed(
    engine: Engine, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[_Shared]:
    """Three options assessed, the map failing for "Mentoring", and the report read."""

    def read(client: Any, built: _Built, owner: Principal, shared: _Shared) -> None:
        shared.seen["body"] = _read(client, built, owner)

    with pytest.MonkeyPatch.context() as patch:

        def before(built: _Built) -> None:
            patch.setitem(
                harness._SCOPING_STEPS,
                "option_map",
                (_failing_for(engine, built.options["Mentoring"]), "reads_backend"),
            )

        shared = _shared(
            engine, tmp_path_factory.mktemp("failed"), _THREE, read, before=before
        )
    yield shared
    _remove(engine, shared)


# --- what the report covers and stores ---------------------------------------------


@pytest.mark.slow
def test_the_report_covers_the_assessed_options_with_current_policy_first_then_shortlist_order(
    engine: Engine, three_assessed: _Shared
) -> None:
    built, ids, body = three_assessed.built, three_assessed.ids, three_assessed.seen["body"]
    assert three_assessed.seen["run"]["status"] == "succeeded"

    (report,) = _reports(engine, built.task_id)
    assert report.generation == 1
    assert [item["option_id"] for item in report.covers] == [str(i) for i in ids]
    assert [row["option"] for row in report.comparison] == [
        CURRENT_POLICY_ROW,
        *(str(i) for i in ids),
    ]
    assert body["reason"] is None and body["to_assess"] == 0
    read = body["report"]
    assert read["out_of_date"] is False
    assert [(row["current_policy"], row["name"]) for row in read["comparison"]] == [
        (True, None),
        *((False, name) for name in _THREE),
    ]
    assert [cover["name"] for cover in read["covers"]] == list(_THREE)
    assert read["page"]["template"] == "scoping_report"
    assert len(read["page"]["sections"]) == len(read["sections"]) == 11


def test_the_stored_report_has_no_order_rank_or_score_and_its_rows_only_the_cells(
    engine: Engine, three_assessed: _Shared
) -> None:
    (report,) = _reports(engine, three_assessed.built.task_id)
    stored = report._asdict()
    words = ("rank", "order", "score", "merit", "total", "preferred")
    keys = {key for key in stored} | {key for row in report.comparison for key in row}
    assert not any(word in key for key in keys for word in words)
    first, *options = report.comparison
    assert set(first) == {"option", *_CELLS}
    assert all(set(row) == {"option", *_CELLS, "next_step"} for row in options)


@pytest.mark.parametrize(
    ("covered", "where", "failed", "line"),
    [
        (3, "England", 0, "Compares 3 options with current policy in England."),
        (
            2,
            "",
            1,
            "Compares 2 options with current policy. "
            "1 shortlisted option could not be assessed.",
        ),
        (
            4,
            "Wales",
            2,
            "Compares 4 options with current policy in Wales. "
            "2 shortlisted options could not be assessed.",
        ),
    ],
)
def test_the_scope_line_states_the_options_compared_and_those_that_could_not_be_assessed(
    covered: int, where: str, failed: int, line: str
) -> None:
    assert scope_line(covered=covered, where=where, failed=failed) == line


@pytest.mark.parametrize(
    ("title", "from_question"),
    [
        pytest.param("  Cutting youth\x00 unemployment  ", False, id="writer-title"),
        pytest.param(" \x00 ", True, id="blank-falls-back-to-question"),
    ],
)
@pytest.mark.slow
def test_the_report_title_is_the_writers_title_or_else_the_plan_question(
    engine: Engine,
    tmp_path: Path,
    title: str,
    from_question: bool,
) -> None:
    def titled(messages: list[EasyInputMessageParam]) -> BaseModel:
        reply = stub_scoping_report(messages)
        assert isinstance(reply, ScopingReportWire)
        return reply.model_copy(update={"title": title})

    reads = StubReadsBackend(answers={"scoping_report": titled})
    with _client(tmp_path, reads) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, *_THREE)
        _assess(client, engine, built, owner)
        body = _read(client, built, owner)

    (message,) = _report_messages(reads)
    question = message.split("\n", 1)[0].removeprefix("POLICY QUESTION (data): ")
    expected = question if from_question else "Cutting youth unemployment"
    assert body["report"]["page"]["title"] == expected


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param(lambda ids: [*ids, CURRENT_POLICY_ROW], id="current-policy-not-first"),
        pytest.param(lambda ids: [CURRENT_POLICY_ROW, *ids[:-1]], id="an-option-missing"),
    ],
)
@pytest.mark.slow
def test_an_answer_whose_comparison_rows_are_wrong_is_refused(
    engine: Engine,
    tmp_path: Path,
    rows: Callable[[list[str]], list[str]],
) -> None:
    def wrong(messages: list[EasyInputMessageParam]) -> BaseModel:
        right = stub_scoping_report(messages)
        assert isinstance(right, ScopingReportWire)
        ids = [row.option for row in right.comparison[1:]]
        return stub_scoping_report(messages, rows=rows(ids))

    reads = StubReadsBackend(answers={"scoping_report": wrong})
    with _client(tmp_path, reads) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, *_THREE)
        run = _assess(client, engine, built, owner)
        body = _read(client, built, owner)

    assert run["status"] == "degraded"
    assert _reports(engine, built.task_id) == []
    # One more attempt within each attempt of the step.
    assert len(_report_messages(reads)) == 2 * (COMPONENT_RETRY_CAP + 1)
    assert (body["report"], body["reason"]) == (None, "not_written")


@pytest.mark.slow
def test_with_one_assessed_option_there_is_no_report_and_the_read_names_that_option(
    engine: Engine, tmp_path: Path
) -> None:
    reads = StubReadsBackend()
    with _client(tmp_path, reads) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        (guarantee,) = _shortlist(engine, built, "Youth guarantee")
        _assess(client, engine, built, owner)
        body = _read(client, built, owner)

    assert _reports(engine, built.task_id) == []
    assert _report_messages(reads) == []
    assert body == {
        "report": None,
        "reason": "one_assessed",
        "option": {"option_id": str(guarantee), "name": "Youth guarantee"},
        "to_assess": 0,
    }


@pytest.mark.slow
def test_a_stored_report_is_not_shown_once_fewer_than_two_shortlisted_options_are_assessed(
    engine: Engine, tmp_path: Path
) -> None:
    reads = StubReadsBackend()
    with _client(tmp_path, reads) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        package, _, _ = _shortlist(engine, built, *_THREE)
        assert _assess(client, engine, built, owner)["status"] == "succeeded"
        _shortlist(engine, built, "Guarantee package")
        body = _read(client, built, owner)

    assert len(_reports(engine, built.task_id)) == 1
    assert body == {
        "report": None,
        "reason": "one_assessed",
        "option": {"option_id": str(package), "name": "Guarantee package"},
        "to_assess": 0,
    }


@pytest.mark.slow
def test_a_failed_option_is_sent_as_not_assessed_and_has_no_comparison_row(
    engine: Engine, one_of_three_failed: _Shared
) -> None:
    built = one_of_three_failed.built
    package, _mentoring, guarantee = one_of_three_failed.ids

    (message,) = _report_messages(one_of_three_failed.reads)
    assert 'SHORTLISTED OPTIONS THAT COULD NOT BE ASSESSED (data): ["Mentoring"]' in message
    assert 'name="Mentoring"' not in message
    (report,) = _reports(engine, built.task_id)
    assert [row["option"] for row in report.comparison] == [
        CURRENT_POLICY_ROW,
        str(package),
        str(guarantee),
    ]


# --- out of date and rewrite ---------------------------------------------------------


def test_a_failed_shortlisted_option_leaves_the_report_up_to_date_and_counts_as_to_assess(
    one_of_three_failed: _Shared,
) -> None:
    body = one_of_three_failed.seen["body"]

    assert len(body["report"]["covers"]) == 2
    assert body["report"]["out_of_date"] is False
    assert body["to_assess"] == 1


@pytest.mark.slow
def test_the_report_is_out_of_date_once_an_option_is_assessed_after_it(
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_report(*_: Any, **__: Any) -> dict[str, Any]:
        raise RuntimeError("the report could not be written")

    reads = StubReadsBackend()
    with _client(tmp_path, reads) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Guarantee package", "Mentoring")
        _assess(client, engine, built, owner)
        _shortlist(engine, built, *_THREE)
        before = _read(client, built, owner)
        monkeypatch.setitem(harness._SCOPING_STEPS, "scoping_report", (no_report, "reads_backend"))
        _assess(client, engine, built, owner)
        after = _read(client, built, owner)

    assert (before["report"]["out_of_date"], before["to_assess"]) == (False, 1)
    assert len(_reports(engine, built.task_id)) == 1
    assert (after["report"]["out_of_date"], after["to_assess"]) == (True, 0)


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"shortlist_state": None}, id="a-covered-option-taken-off"),
        pytest.param({"design_version": 2}, id="a-covered-option-design-changed"),
    ],
)
@pytest.mark.slow
def test_the_report_is_out_of_date_when_a_covered_option_leaves_or_changes(
    engine: Engine, tmp_path: Path, change: dict[str, Any]
) -> None:
    reads = StubReadsBackend()
    with _client(tmp_path, reads) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        package, _, _ = _shortlist(engine, built, *_THREE)
        _assess(client, engine, built, owner)
        assert _read(client, built, owner)["report"]["out_of_date"] is False
        _set(engine, package, **change)
        body = _read(client, built, owner)

    assert body["report"]["out_of_date"] is True


@pytest.mark.slow
def test_a_rewrite_is_refused_while_a_shortlisted_option_is_not_assessed(
    engine: Engine, tmp_path: Path
) -> None:
    reads = StubReadsBackend()
    with _client(tmp_path, reads) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Guarantee package")
        too_few = _rewrite(client, built, owner)
        _shortlist(engine, built, "Guarantee package", "Mentoring")
        _assess(client, engine, built, owner)
        _set(engine, built.options["Youth guarantee"], shortlist_state="added_by_you")

        refused = _rewrite(client, built, owner)

    assert too_few.status_code == 409, too_few.text
    assert too_few.json()["error"]["code"] == "nothing_to_rewrite"
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "options_not_assessed"
    assert len(_reports(engine, built.task_id)) == 1


def _stored_run(engine: Engine, walk_id: uuid.UUID) -> tuple[str, str]:
    with engine.connect() as conn:
        row = conn.execute(
            select(capability_run.c.status, capability_run.c.start_surface).where(
                capability_run.c.capability_run_id == walk_id
            )
        ).one()
    return str(row.status), str(row.start_surface)


@pytest.mark.slow
def test_a_rewrite_stores_a_queued_run_started_from_the_report(rewritten: _Shared) -> None:
    assert rewritten.seen["stored"] == ("queued", "report")


def test_a_rewrite_writes_a_new_generation_with_no_search_screen_read_analyst_or_page_call(
    engine: Engine, rewritten: _Shared
) -> None:
    built, reads, (package, mentoring) = rewritten.built, rewritten.reads, rewritten.ids
    structured, first_reads, analysts = rewritten.seen["before"]
    walk_id = rewritten.seen["walk_id"]

    assert rewritten.seen["status"] == "succeeded"
    assert [step for step, _ in reads.structured_calls[structured:]] == ["scoping_report"]
    assert (len(reads.calls), len(reads.analyst_calls)) == (first_reads, analysts)
    with engine.connect() as conn:
        children = conn.execute(
            select(func.count()).where(capability_run.c.parent_capability_run_id == walk_id)
        ).scalar_one()
    assert children == 0
    first, second = _reports(engine, built.task_id)
    assert (first.generation, second.generation) == (1, 2)
    assert second.capability_run_id == walk_id
    assert [item["option_id"] for item in second.covers] == [str(package), str(mentoring)]
    assert second.artefact_id != first.artefact_id


def test_a_flagged_page_sentence_reaches_the_report_writer_as_one_not_to_restate(
    rewritten: _Shared,
) -> None:
    first, second = _report_messages(rewritten.reads)
    assert first.split(_FLAGGED_BLOCK, 1)[1].rstrip().endswith(":\nnone")
    assert f"- {_FLAGGED}" in second.split(_FLAGGED_BLOCK, 1)[1]


# --- the baseline ---------------------------------------------------------------------


@pytest.mark.slow
def test_the_report_writes_no_synthesis_result_and_the_artefact_read_stays_the_baseline(
    engine: Engine, on_a_baseline: _Shared
) -> None:
    built, read = on_a_baseline.built, on_a_baseline.seen["read"]
    baseline_artefact = on_a_baseline.seen["baseline_artefact"]

    assert len(_reports(engine, built.task_id)) == 1
    with engine.connect() as conn:
        results = conn.execute(
            select(func.count()).select_from(synthesis_result)
            .where(synthesis_result.c.task_id == built.task_id)
        ).scalar_one()
    assert results == 1
    assert read.status_code == 200, read.text
    assert read.json()["artefact_id"] == str(baseline_artefact)


def test_the_whole_baseline_text_reaches_the_writer_uncut(on_a_baseline: _Shared) -> None:
    (message,) = _report_messages(on_a_baseline.reads)
    assert len(_LONG_TEXT) > 100_000
    assert _LONG_TEXT in message
    assert "Youth unemployment is high." in message
    assert '"name": "A youth hub"' in message


class _RecordingJudge(StubGroundingJudgeBackend):
    def __init__(self) -> None:
        super().__init__()
        self.claims: list[str] = []

    def judge_block(self, envelope: dict[str, Any]) -> Any:
        self.claims.extend(claim["text"] for claim in envelope["claims"])
        return super().judge_block(envelope)


@pytest.mark.slow
def test_an_own_sentence_that_states_a_fact_gets_no_flag(
    engine: Engine, tmp_path: Path
) -> None:
    fact = "Youth unemployment rose by 99 percent last year."

    def report(messages: list[EasyInputMessageParam]) -> BaseModel:
        wire = stub_scoping_report(messages)
        assert isinstance(wire, ScopingReportWire)
        wire.sections[1].paragraphs[0].sentences[0].text = fact
        return wire

    judge = _RecordingJudge()
    reads = StubReadsBackend(answers={"scoping_report": report})
    with _client(tmp_path, reads, grounding_judge=judge) as (
        client,
        (owner, colleague, _),
    ):
        built = _org_build(engine, owner, colleague, linked=False)
        _shortlist(engine, built, "Guarantee package", "Mentoring")
        _assess(client, engine, built, owner)

    (stored,) = _reports(engine, built.task_id)
    with engine.connect() as conn:
        payloads = list(
            conn.execute(
                select(annotation.c.annotation_type, annotation.c.payload).where(
                    annotation.c.block_id.in_(
                        [uuid.UUID(section["block_id"]) for section in stored.sections]
                    )
                )
            )
        )
    assert fact not in judge.claims
    assert payloads and all(kind == "reasoning" for kind, _ in payloads)
    assert not any(payload.get("flagged") for _, payload in payloads)
