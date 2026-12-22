"""Critical review: claims located in the text, quotes checked in code, verdicts by the ToC rule."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete
from sqlalchemy.engine import Engine

from policy_atlas.api.dev_issuer import init
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import labs_object
from policy_atlas.evidence_search.sourcing.search_live import OpenAlexLiveBackend
from policy_atlas.labs import store
from policy_atlas.labs.labs_prompt import (
    ClaimCheck,
    ExtractedClaim,
    ExtractedClaims,
    PassageJudgement,
)
from policy_atlas.labs.operations import run_operation
from policy_atlas.labs.review import ops as review_ops
from tests.api.org_support import make_task, seeded, unregistered_user
from tests.helpers import FakeResponsesClient, structured_response

TEXT = (
    "Class sizes fell in 2020.\nTutoring  raised\n reading scores by two months."
    " It is the best plan in a generation."
)
ABSTRACT = "Small-group tutoring raised reading scores by two months in primary schools."


def _work(n: int) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/W{n}",
        "display_name": f"Tutoring study {n}",
        "doi": f"https://doi.org/10.1/{n}",
        "publication_year": 2021,
        "abstract_inverted_index": {word: [i] for i, word in enumerate(ABSTRACT.split())},
    }


def _answer(request: dict[str, Any]) -> Any:
    if "ExtractedClaims" in json.dumps(request["text"]):
        return structured_response(
            ExtractedClaims(
                claims=[
                    ExtractedClaim(
                        claim="Tutoring raised reading scores by two months.",
                        quote="Tutoring raised reading scores by two months.",
                        kind="what_works",
                        importance="central",
                    ),
                    ExtractedClaim(
                        claim="It is the best plan in a generation.",
                        quote="It is the best plan in a generation.",
                        kind="opinion",
                        importance="supporting",
                    ),
                    ExtractedClaim(
                        claim="Homework doubles attainment.",
                        quote="Homework doubles attainment.",
                        kind="causal",
                        importance="supporting",
                    ),
                ]
            )
        )
    return structured_response(
        ClaimCheck(
            negated=False,
            judged_claim="The claim.",
            judgements=[
                PassageJudgement(
                    passage_id="p1",
                    support="strong",
                    relevance=3,
                    study_type="trial",
                    quote="raised reading scores by two months",
                    note="Same effect in primary schools.",
                ),
                PassageJudgement(
                    passage_id="p2",
                    support="refutes",
                    relevance=3,
                    study_type="review",
                    quote="tutoring had no effect on reading",
                    note="Invented.",
                ),
            ],
            summary="One trial finds a two-month gain.",
        )
    )


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        "http://dev-issuer.local",
        "labs-test",
        None,
        init(tmp_path / "issuer"),
        "http://app.example.test",
        os.environ["DATABASE_URL"],
        labs_enabled=True,
    )


@pytest.fixture
def review(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[dict[str, Any]]:
    """Run ``review.start`` on a task with no sources, so passages come from OpenAlex."""
    monkeypatch.setattr(
        review_ops, "resolve_openai_client", lambda *a, **k: FakeResponsesClient(_answer)
    )
    monkeypatch.setattr(
        review_ops,
        "_openalex",
        lambda: OpenAlexLiveBackend(
            "key", fetch=lambda url, params: {"results": [_work(1), _work(2)]}
        ),
    )
    settings = _settings(tmp_path)
    owner = unregistered_user()
    with seeded(engine) as conn:
        task_id: uuid.UUID = make_task(conn, owner_user_id=owner)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            started = run_operation(
                engine=engine,
                executor=executor,
                settings=settings,
                task_id=task_id,
                user_id=owner,
                agent=None,
                name="review.start",
                args={"text": TEXT},
            )
        with engine.connect() as conn:
            row = store.get(conn, task_id, started["object"]["id"])
        yield {**row, "owner": owner, "settings": settings}
    finally:
        with engine.begin() as conn:
            conn.execute(delete(labs_object).where(labs_object.c.task_id == task_id))


def _claims(review: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["claim"]: c for c in review["payload"]["claims"]}


def test_claim_offsets_point_at_its_quote_despite_spacing(review: dict[str, Any]) -> None:
    assert review["status"] == "done"
    claim = _claims(review)["Tutoring raised reading scores by two months."]
    assert TEXT[claim["start"] : claim["end"]] == "Tutoring  raised\n reading scores by two months."


def test_claim_whose_quote_is_not_in_the_text_is_dropped(review: dict[str, Any]) -> None:
    assert "Homework doubles attainment." not in _claims(review)


def test_an_opinion_is_kept_but_not_checked(review: dict[str, Any]) -> None:
    opinion = _claims(review)["It is the best plan in a generation."]
    assert (opinion["checked"], opinion["verdict"], opinion["judgements"]) == (False, None, [])


def test_an_invented_quote_is_not_about_and_cannot_move_the_verdict(
    review: dict[str, Any],
) -> None:
    claim = _claims(review)["Tutoring raised reading scores by two months."]
    by_passage = {j["passage_id"]: j for j in claim["judgements"]}
    assert (by_passage["p1"]["support"], by_passage["p1"]["quote_verified"]) == ("strong", True)
    assert (by_passage["p2"]["support"], by_passage["p2"]["quote_verified"]) == ("not_about", False)
    # A trial's abstract takes quality 3; at relevance 3 it weighs 1, enough for "supported".
    assert (by_passage["p1"]["weight"], by_passage["p2"]["weight"]) == (1.0, 0.0)
    assert claim["verdict"] == "supported"


def test_two_strong_relevant_abstracts_make_a_claim_lean_towards_support() -> None:
    judgements = [
        {"passage_id": f"p{n}", "source": {}, "support": "strong", "relevance": 3}
        for n in (1, 2)
    ]
    assert review_ops.weigh(judgements, {})["verdict"] == "leaning_supports"


def test_checking_one_more_sentence_adds_it_in_reading_order(
    engine: Engine, review: dict[str, Any]
) -> None:
    start = TEXT.index("Class sizes")
    with ThreadPoolExecutor(max_workers=1) as executor:
        run_operation(
            engine=engine,
            executor=executor,
            settings=review["settings"],
            task_id=review["task_id"],
            user_id=review["owner"],
            agent=None,
            name="review.check_sentence",
            args={"id": review["id"], "start": start, "end": start + 25},
        )
    with engine.connect() as conn:
        claims = store.get(conn, review["task_id"], review["id"])["payload"]["claims"]
    assert (claims[0]["claim"], claims[0]["kind"]) == ("Class sizes fell in 2020.", "added")
    assert claims[0]["verdict"] == "supported"
    assert claims[0]["summary"] == "One trial finds a two-month gain."


def test_the_run_tells_the_person_what_it_is_doing_in_the_progress_chat(
    engine: Engine, review: dict[str, Any]
) -> None:
    with engine.connect() as conn:
        [chat] = [c for c in store.list_objects(conn, review["task_id"], "chat")
                  if c["payload"].get("updates")]
        messages = store.list_objects(conn, review["task_id"], "message", parent_id=chat["id"])
    texts = [m["payload"]["text"] for m in reversed(messages)]
    assert texts[0].startswith("Reading the text")
    assert texts[1].startswith("Found 1 claims to check and 1 opinions")
    assert texts[-1].startswith("Done: 1 claims checked")


def test_a_policy_document_from_overton_is_read_as_its_labelled_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Overton:
        def search(self, query: str, *, max_results: int) -> list[dict[str, Any]]:
            return [
                {
                    "title": "Postnatal care",
                    "published_on": "2021-04-20",
                    "document_url": "https://example.org/postnatal",
                    "llm_document_description": "The guideline reviews 83 studies.",
                    "source": {"title": "NICE"},
                },
                {"title": "No summary", "document_url": "https://example.org/none"},
            ]

    monkeypatch.setattr(review_ops, "_overton", lambda: Overton())
    paper = {"text": "An abstract.", "source": {"title": "A trial", "origin": "openalex"}}
    monkeypatch.setattr(review_ops, "_openalex_search", lambda claim, limit=8: [paper, paper])

    found = review_ops.live_search("Support helps mothers breastfeed for longer.")

    assert [item["source"]["origin"] for item in found] == ["openalex", "openalex", "overton"]
    policy = found[-1]
    assert policy["text"] == (
        "Overton's summary of this policy document: The guideline reviews 83 studies."
    )
    assert (policy["source"]["title"], policy["source"]["year"]) == ("Postnatal care", 2021)

