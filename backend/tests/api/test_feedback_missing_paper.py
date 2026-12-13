"""In-app feedback routes for element B: ``missing_paper`` and ``screening_override``.

One integration test per kind posts a record, then asserts the Postgres rows
and the Langfuse score call on a fake client. A missing paper's lookup runs as
a stored job on a one-thread pool, so a test waits for it by running one more
task on that pool. The resolver's own branches are in ``test_missing_paper.py``.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine

from policy_atlas.api import missing_paper
from policy_atlas.api.deps import get_job_executor, get_langfuse_client, get_paper_lookup
from policy_atlas.api.routers import sse
from policy_atlas.core import events, otel
from policy_atlas.core.schema import missing_paper_resolution, model_job
from tests.api.resource_support import api_client, create_task
from tests.api.test_feedback import URL, _row
from tests.api.test_missing_paper import WORK, FakeLookup
from tests.feedback_support import (
    FakeLangfuse,
    remove_tasks_and_feedback,  # noqa: F401 — autouse
    seed_component_run,
)
from tests.helpers import seed_screening_result, seed_source, seed_walk

SCREENED_OUT_DOI = "10.1000/screened-out"
#: As the acquire step writes it: an OpenAlex document always has a record id.
SCREENED_OUT_DOCUMENT = {
    "backend": "openalex",
    "backend_record_id": "https://openalex.org/W900",
    "doi": SCREENED_OUT_DOI,
}
QUESTION = "What works for school attendance?"
Headers = dict[str, str]


@contextmanager
def missing_paper_client(
    tmp_path: Path, lookup: Any
) -> Iterator[tuple[TestClient, Headers, Headers, FakeLangfuse]]:
    """Yield a client with element B on, a fake Langfuse and a fake OpenAlex lookup.

    The lookup jobs run on a pool of one thread, kept as ``app.state.test_jobs``
    for :func:`_settle`.
    """
    langfuse = FakeLangfuse()
    jobs = ThreadPoolExecutor(max_workers=1)
    try:
        with api_client(
            tmp_path,
            overrides={
                get_langfuse_client: lambda: langfuse,
                get_paper_lookup: lambda: lookup,
                get_job_executor: lambda: jobs,
            },
            feedback_elements=frozenset({"missing_paper"}),
        ) as (client, owner, other):
            client.app.state.test_jobs = jobs  # type: ignore[attr-defined]
            yield client, owner, other, langfuse
    finally:
        jobs.shutdown(wait=True)


def _settle(client: TestClient) -> None:
    """Wait until every lookup job started so far has ended."""
    client.app.state.test_jobs.submit(lambda: None).result(timeout=30)  # type: ignore[attr-defined]


def _reported(client: TestClient, headers: Headers, body: dict[str, Any]) -> dict[str, Any]:
    """Report a missing paper, wait for its lookup, and read the record again."""
    response = client.post(URL, headers=headers, json=body)
    assert response.status_code == 201, response.text
    _settle(client)
    record = client.get(f"{URL}/{response.json()['feedback_event_id']}", headers=headers)
    assert record.status_code == 200, record.text
    found: dict[str, Any] = record.json()
    return found


def _seed_run(engine: Engine, task_id: str) -> dict[str, str]:
    """Give a task one run whose title-and-abstract screen removed one document."""
    task_uuid = uuid.UUID(task_id)
    with engine.begin() as conn:
        walk = seed_walk(conn, task_uuid, capability="evidence_search")
        screen_run = seed_component_run(
            conn, task_uuid, walk.walk_id, "screen_abstract", trace_id="trace-screen", age_minutes=9
        )
        synthesise_run = seed_component_run(
            conn, task_uuid, walk.walk_id, "synthesise", trace_id=otel.run_trace_id(walk.walk_id),
            age_minutes=3,
        )
        # A later step of another component in the same trace: the score stays on synthesise.
        seed_component_run(
            conn, task_uuid, walk.walk_id, "appraise", trace_id=otel.run_trace_id(walk.walk_id),
            age_minutes=1,
        )
        _, source_id = seed_source(
            conn, task_uuid, {"title": "A screened-out paper", **SCREENED_OUT_DOCUMENT}
        )
        seed_screening_result(
            conn, task_uuid, screen_run, walk.scope_id, source_id, "not_relevant", screen_stage=1
        )
        _, kept_id = seed_source(conn, task_uuid, {"title": "A kept paper"})
        seed_screening_result(conn, task_uuid, screen_run, walk.scope_id, kept_id, "relevant")
        _, retracted_id = seed_source(conn, task_uuid, {"title": "A retracted paper"})
        seed_screening_result(
            conn, task_uuid, screen_run, walk.scope_id, retracted_id, "excluded_retracted"
        )
    return {
        "task_id": task_id,
        "run_id": str(walk.walk_id),
        "source_id": str(source_id),
        "kept_id": str(kept_id),
        "retracted_id": str(retracted_id),
        "trace_id": otel.run_trace_id(walk.walk_id),
        "observation_id": otel.step_span_id(synthesise_run),
    }


def _report(seeded: dict[str, str], raw_input: str, **overrides: Any) -> dict[str, Any]:
    """Build a missing-paper body."""
    return {
        "kind": "missing_paper",
        "surface": "sources_tab",
        "task_id": seeded["task_id"],
        "raw_input": raw_input,
        **overrides,
    }


def _resolution(engine: Engine, feedback_event_id: str) -> Any:
    """Read the resolution row of one missing-paper record."""
    with engine.connect() as conn:
        return conn.execute(
            select(missing_paper_resolution).where(
                missing_paper_resolution.c.feedback_event_id == uuid.UUID(feedback_event_id)
            )
        ).mappings().one()


def test_a_missing_paper_is_stored_resolved_and_mirrored(tmp_path: Path, engine: Engine) -> None:
    """Kind ``missing_paper``: the event, its resolution row and the score with the stage."""
    with missing_paper_client(tmp_path, FakeLookup([])) as (client, owner, _other, langfuse):
        seeded = _seed_run(engine, create_task(client, owner, question=QUESTION))
        body = _report(seeded, f"https://doi.org/{SCREENED_OUT_DOI}", why="The main UK trial.")

        record = _reported(client, owner, body)

        event_id = record["feedback_event_id"]
        row = _row(engine, event_id)
        assert (row["surface"], row["kind"]) == ("sources_tab", "missing_paper")
        assert (row["target_type"], row["target_id"]) == ("run", seeded["run_id"])
        assert row["trace_id"] == seeded["trace_id"]
        assert row["payload"] == {
            "raw_input": f"https://doi.org/{SCREENED_OUT_DOI}",
            "why": "The main UK trial.",
            "query_text": QUESTION,
        }
        resolution = _resolution(engine, event_id)
        assert resolution["failure_stage"] == "screened_out_s1"
        assert resolution["resolved_id"] == seeded["source_id"]
        assert resolution["resolver_confidence"] == 1.0
        assert resolution["resolved_at"] is not None
        assert record["resolution"]["failure_stage"] == "screened_out_s1"
        assert record["resolution"]["resolved_id"] == seeded["source_id"]
        score = langfuse.scores[0]
        assert (score["name"], score["value"], score["score_id"]) == (
            "missing_paper",
            "screened_out_s1",
            event_id,
        )
        assert score["trace_id"] == seeded["trace_id"]
        assert score["observation_id"] == seeded["observation_id"]
        assert score["comment"] == "The main UK trial."
        assert score["metadata"]["failure_stage"] == "screened_out_s1"


def test_a_paper_outside_the_task_and_an_unmatched_input(tmp_path: Path, engine: Engine) -> None:
    """Not retrieved keeps the paper's own id; an unmatched input is for a person to review."""
    with missing_paper_client(tmp_path, FakeLookup([WORK])) as (client, owner, _other, _langfuse):
        seeded = _seed_run(engine, create_task(client, owner))

        outside = _reported(client, owner, _report(seeded, "10.1000/breakfast.1"))
        unmatched = _reported(client, owner, _report(seeded, "that breakfast report"))

        assert outside["resolution"] == {
            "failure_stage": "not_retrieved",
            "resolved_id": "https://openalex.org/W100",
            "resolver_confidence": 1.0,
            "resolved_at": outside["resolution"]["resolved_at"],
        }
        assert unmatched["resolution"]["failure_stage"] == "unresolved"
        assert unmatched["resolution"]["resolved_id"] is None


def test_the_same_paper_is_one_record_in_a_run_and_separate_across_runs(
    tmp_path: Path, engine: Engine
) -> None:
    """Dedupe only within a run: a second report of the same input returns the first."""
    with missing_paper_client(tmp_path, FakeLookup([])) as (client, owner, _other, langfuse):
        first_run = _seed_run(engine, create_task(client, owner))
        other_run = _seed_run(engine, create_task(client, owner))

        first = _reported(client, owner, _report(first_run, SCREENED_OUT_DOI))
        again = client.post(URL, headers=owner, json=_report(first_run, f" {SCREENED_OUT_DOI} "))
        elsewhere = _reported(client, owner, _report(other_run, SCREENED_OUT_DOI))

        # The first report is resolved, so the repeat starts no lookup.
        assert again.json()["feedback_event_id"] == first["feedback_event_id"]
        assert again.json()["job_id"] is None
        assert elsewhere["feedback_event_id"] != first["feedback_event_id"]
        assert len(langfuse.scores) == 2


def test_a_report_answers_before_the_lookup_and_its_end_names_the_record(
    tmp_path: Path, engine: Engine
) -> None:
    """The answer is pending with the job; ``feedback.paper_resolved`` follows, ids only."""
    release = threading.Event()

    class HeldLookup(FakeLookup):
        def lookup_dois(self, dois: list[str]) -> list[dict[str, Any]]:
            assert release.wait(timeout=30)
            return super().lookup_dois(dois)

    with missing_paper_client(tmp_path, HeldLookup([])) as (client, owner, other, langfuse):
        seeded = _seed_run(engine, create_task(client, owner))

        response = client.post(URL, headers=owner, json=_report(seeded, SCREENED_OUT_DOI))

        assert response.status_code == 201, response.text
        event_id = response.json()["feedback_event_id"]
        job_id = response.json()["job_id"]
        assert job_id is not None
        assert response.json()["resolution"]["failure_stage"] is None
        assert langfuse.scores == []
        release.set()
        _settle(client)
        with engine.connect() as conn:
            rows = events.read(conn, uuid.UUID(seeded["task_id"]))
            frames = sse._map_rows(
                conn, task_id=uuid.UUID(seeded["task_id"]), rows=rows, through=None
            )
        (frame,) = [frame for frame in frames if frame["type"].startswith("feedback.")]
        assert frame["type"] == "feedback.paper_resolved"
        assert (frame["job_id"], frame["feedback_event_id"]) == (job_id, event_id)
        assert "resolution" not in frame and "failure_stage" not in frame
        # The answer is the reporter's to read.
        assert client.get(f"{URL}/{event_id}", headers=other).status_code == 404
        mine = client.get(f"{URL}/{event_id}", headers=owner).json()
        assert mine["resolution"]["failure_stage"] == "screened_out_s1"
        assert langfuse.scores[0]["value"] == "screened_out_s1"


def test_a_report_on_a_task_the_caller_cannot_read_is_a_404_and_starts_no_lookup(
    tmp_path: Path, engine: Engine
) -> None:
    """Only a reader of the task can report a paper on it; a refusal stores no job."""
    with missing_paper_client(tmp_path, FakeLookup([])) as (client, owner, other, _langfuse):
        seeded = _seed_run(engine, create_task(client, owner))

        refused = client.post(URL, headers=other, json=_report(seeded, SCREENED_OUT_DOI))

        assert refused.status_code == 404
        with engine.connect() as conn:
            jobs = conn.execute(
                select(model_job).where(model_job.c.task_id == uuid.UUID(seeded["task_id"]))
            ).all()
        assert jobs == []


def test_an_openalex_failure_is_tried_again_and_then_fails_the_lookup(
    tmp_path: Path, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lookup that raises is not "unresolved": the job fails, the record stays pending,
    and the same submit later is the retry."""

    class FlakyLookup(FakeLookup):
        failures_left = 0

        def lookup_title(self, title: str) -> list[dict[str, Any]]:
            if self.failures_left > 0:
                self.failures_left -= 1
                raise TimeoutError("OpenAlex is down")
            return super().lookup_title(title)

    monkeypatch.setattr(missing_paper, "LOOKUP_BACKOFF_S", 0)
    lookup = FlakyLookup([WORK])
    with missing_paper_client(tmp_path, lookup) as (client, owner, _other, langfuse):
        seeded = _seed_run(engine, create_task(client, owner))

        lookup.failures_left = missing_paper.LOOKUP_ATTEMPTS - 1
        recovered = _reported(client, owner, _report(seeded, WORK["display_name"]))
        assert recovered["resolution"]["failure_stage"] == "not_retrieved"

        lookup.failures_left = missing_paper.LOOKUP_ATTEMPTS
        down = client.post(URL, headers=owner, json=_report(seeded, "that breakfast report"))
        assert down.status_code == 201, down.text
        event_id = down.json()["feedback_event_id"]
        _settle(client)
        assert _resolution(engine, event_id)["resolved_at"] is None
        assert len(langfuse.scores) == 1
        with engine.connect() as conn:
            failed = [
                event["payload"]
                for event in events.read(conn, uuid.UUID(seeded["task_id"]))
                if event["event_type"] == "feedback.paper_failed"
            ]
        assert failed == [
            {
                "job_id": down.json()["job_id"],
                "feedback_event_id": event_id,
                "code": "lookup_failed",
                "message": missing_paper.LookupUnavailable.message,
            }
        ]

        again = client.post(URL, headers=owner, json=_report(seeded, "that breakfast report"))
        assert again.json()["feedback_event_id"] == event_id
        assert again.json()["job_id"] not in (None, down.json()["job_id"])
        _settle(client)
        assert _resolution(engine, event_id)["failure_stage"] == "unresolved"
        assert len(langfuse.scores) == 2


def test_a_screening_override_is_stored_and_mirrored(tmp_path: Path, engine: Engine) -> None:
    """Kind ``screening_override``: the stage comes from the server; the trace is the screen's."""
    with missing_paper_client(tmp_path, None) as (client, owner, _other, langfuse):
        seeded = _seed_run(engine, create_task(client, owner))
        body = {
            "kind": "screening_override",
            "surface": "screened_out_row",
            "task_id": seeded["task_id"],
            "source_id": seeded["source_id"],
        }

        response = client.post(URL, headers=owner, json=body)

        assert response.status_code == 201, response.text
        event_id = response.json()["feedback_event_id"]
        row = _row(engine, event_id)
        assert (row["surface"], row["kind"]) == ("screened_out_row", "screening_override")
        assert (row["target_type"], row["target_id"]) == ("document", seeded["source_id"])
        assert str(row["capability_run_id"]) == seeded["run_id"]
        assert row["trace_id"] == "trace-screen"
        assert row["payload"] == {"stage": "s1", "document": SCREENED_OUT_DOCUMENT}
        score = langfuse.scores[0]
        assert (score["name"], score["value"], score["trace_id"]) == (
            "screening_override",
            1.0,
            "trace-screen",
        )
        assert score["metadata"]["stage"] == "s1"

        # A toggle with no free text: the list shows it, and an undo retracts it.
        listing = client.get(
            URL, headers=owner, params={"task_id": seeded["task_id"], "kind": "screening_override"}
        )
        assert [record["target_id"] for record in listing.json()["data"]] == [seeded["source_id"]]
        assert client.delete(f"{URL}/{event_id}", headers=owner).status_code == 204
        assert _row(engine, event_id)["retracted_at"] is not None


def test_an_override_is_only_for_a_screened_out_document(tmp_path: Path, engine: Engine) -> None:
    """Only a "not relevant" judgement can be overridden.

    A document that screening kept, a retracted one (no judgement of the model)
    and one that is not in the task are refused.
    """
    with missing_paper_client(tmp_path, None) as (client, owner, _other, langfuse):
        seeded = _seed_run(engine, create_task(client, owner))
        body = {
            "kind": "screening_override",
            "surface": "screened_out_row",
            "task_id": seeded["task_id"],
        }

        kept = client.post(URL, headers=owner, json={**body, "source_id": seeded["kept_id"]})
        retracted = client.post(
            URL, headers=owner, json={**body, "source_id": seeded["retracted_id"]}
        )
        unknown = client.post(URL, headers=owner, json={**body, "source_id": str(uuid.uuid4())})

        assert kept.status_code == 422, kept.text
        assert retracted.status_code == 422, retracted.text
        assert unknown.status_code == 404
        assert langfuse.scores == []


def test_element_b_is_off_without_its_flag(tmp_path: Path, engine: Engine) -> None:
    """Both kinds of element B are behind the ``missing_paper`` flag."""
    langfuse = FakeLangfuse()
    with api_client(
        tmp_path,
        overrides={get_langfuse_client: lambda: langfuse},
        feedback_elements=frozenset({"citation_flag"}),
    ) as (client, owner, _other):
        seeded = _seed_run(engine, create_task(client, owner))
        override = {
            "kind": "screening_override",
            "surface": "screened_out_row",
            "task_id": seeded["task_id"],
            "source_id": seeded["source_id"],
        }

        assert client.post(URL, headers=owner, json=_report(seeded, "x")).status_code == 404
        assert client.post(URL, headers=owner, json=override).status_code == 404
