"""Critical review: claims located in the text, and stance quotes checked in code."""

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
    PassageStance,
)
from policy_atlas.labs.operations import run_operation
from policy_atlas.labs.review import ops as review_ops
from tests.api.org_support import make_task, seeded, unregistered_user
from tests.helpers import FakeResponsesClient, structured_response

TEXT = "Class sizes fell in 2020.\nTutoring  raised\n reading scores by two months."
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
            stances=[
                PassageStance(
                    passage_id="p1",
                    stance="supports",
                    quote="raised reading scores by two months",
                    note="Same effect in primary schools.",
                ),
                PassageStance(
                    passage_id="p2",
                    stance="contradicts",
                    quote="tutoring had no effect on reading",
                    note="Invented.",
                ),
            ]
        )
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
    settings = Settings(
        "http://dev-issuer.local",
        "labs-test",
        None,
        init(tmp_path / "issuer"),
        "http://app.example.test",
        os.environ["DATABASE_URL"],
        labs_enabled=True,
    )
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
            yield store.get(conn, task_id, started["object"]["id"])
    finally:
        with engine.begin() as conn:
            conn.execute(delete(labs_object).where(labs_object.c.task_id == task_id))


def test_claim_offsets_point_at_its_quote_despite_spacing(review: dict[str, Any]) -> None:
    assert review["status"] == "done"
    [claim] = review["payload"]["claims"]
    assert TEXT[claim["start"] : claim["end"]] == "Tutoring  raised\n reading scores by two months."


def test_claim_whose_quote_is_not_in_the_text_is_dropped(review: dict[str, Any]) -> None:
    claims = [c["claim"] for c in review["payload"]["claims"]]
    assert "Homework doubles attainment." not in claims


def test_stance_with_an_invented_quote_becomes_unclear(review: dict[str, Any]) -> None:
    [claim] = review["payload"]["claims"]
    by_passage = {s["passage_id"]: s for s in claim["stances"]}
    assert (by_passage["p1"]["stance"], by_passage["p1"]["quote_verified"]) == ("supports", True)
    assert (by_passage["p2"]["stance"], by_passage["p2"]["quote_verified"]) == ("unclear", False)
    assert claim["tally"] == {"supports": 1, "contradicts": 0, "unclear": 1}
