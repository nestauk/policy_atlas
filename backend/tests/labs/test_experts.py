"""Expert map: authors grouped by name and institution, relevance tiers, prominence and dossiers."""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete
from sqlalchemy.engine import Engine

from policy_atlas.api.dev_issuer import init
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import labs_object, task_link
from policy_atlas.evidence_search.sourcing.search_live import OpenAlexLiveBackend
from policy_atlas.labs import store
from policy_atlas.labs.experts import ops as experts_ops
from policy_atlas.labs.labs_prompt import ExpertSummaries, ExpertSummary
from policy_atlas.labs.operations import run_operation
from tests.api.org_support import make_task, seeded, unregistered_user
from tests.helpers import FakeResponsesClient, seed_source, seed_walk, structured_response

YEAR = datetime.now(UTC).year


def _paper(doi: str, year: int, *authors: tuple[str, str | None]) -> dict[str, Any]:
    return {
        "backend": "openalex",
        "title": f"Paper {doi}",
        "year": year,
        "doi": doi,
        "provider_fields": {
            "fwci": 2.0,
            "authorships": [
                {
                    "author_name": name,
                    "institutions": [place] if place else [],
                    "countries": ["GB"] if place else [],
                }
                for name, place in authors
            ],
        },
    }


def _build(engine: Engine, tmp_path: Path) -> dict[str, Any]:
    owner = unregistered_user()
    with seeded(engine) as conn:
        task_id: uuid.UUID = make_task(conn, owner_user_id=owner)
        # The papers sit on a finished evidence search the map takes as context.
        search: uuid.UUID = make_task(conn, owner_user_id=owner)
        walk = seed_walk(conn, search, plan_payload={})
        conn.execute(
            task_link.insert().values(
                link_id=uuid.uuid4(),
                source_task_id=search,
                target_task_id=task_id,
                source_capability_run_id=walk.walk_id,
                created_by=owner,
                created_at=datetime.now(UTC),
            )
        )
        # Ada at UCL twice (once in capitals, once with no institution): one expert.
        seed_source(
            conn, search, _paper("10.1/a", YEAR - 1, ("Ada Lovelace", "UCL"), ("Carol Ng", "LSE"))
        )
        seed_source(
            conn,
            search,
            _paper("10.1/b", YEAR - 2, ("ADA LOVELACE", None), ("Bob Smith", "Oxford")),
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
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            started = run_operation(
                engine=engine,
                executor=executor,
                settings=settings,
                task_id=task_id,
                user_id=owner,
                agent=None,
                name="experts.build",
                args={},
            )
        with engine.connect() as conn:
            built: dict[str, Any] = store.get(conn, task_id, started["object"]["id"])
    finally:
        with engine.begin() as conn:
            conn.execute(delete(labs_object).where(labs_object.c.task_id == task_id))
            conn.execute(delete(task_link).where(task_link.c.target_task_id == task_id))
    return {e["name"]: e for e in built["payload"]["experts"]}


def test_authors_group_by_name_and_institution_into_relevance_tiers(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    experts = _build(engine, tmp_path)
    assert sorted(experts) == ["Ada Lovelace", "Bob Smith", "Carol Ng"]
    assert experts["Ada Lovelace"]["institution"] == "UCL"
    assert len(experts["Ada Lovelace"]["works"]) == 2
    # Unappraised sources weigh 0.8 each: two make core, one related.
    assert {n: e["tier"] for n, e in experts.items()} == {
        "Ada Lovelace": "core",
        "Bob Smith": "related",
        "Carol Ng": "related",
    }
    assert not any(e["prominent"] or e["profile"] for e in experts.values())


def _openalex(url: str, params: dict[str, str]) -> dict[str, Any]:
    if url.endswith("/works"):
        return {
            "results": [
                {"title": "A trial", "publication_year": 2020, "cited_by_count": 900, "doi": "x"}
            ]
        }
    if "/works/doi:" in url:
        return {}
    h_index = 45 if "Ada" in params["search"] else 12
    return {
        "results": [
            {
                "id": f"https://openalex.org/A{h_index}{len(params['search'])}",
                "display_name": params["search"],
                "orcid": None,
                "works_count": 100,
                "cited_by_count": 5000,
                "summary_stats": {"h_index": h_index},
                "counts_by_year": [],
                "last_known_institutions": [],
                "affiliations": [],
            }
        ]
    }


def test_looked_up_experts_get_prominence_key_works_and_a_summary(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENALEX_API_KEY", "key")
    monkeypatch.setattr(
        experts_ops, "_openalex", lambda: OpenAlexLiveBackend("key", fetch=_openalex)
    )
    summaries = ExpertSummaries(
        summaries=[ExpertSummary(researcher=n, summary=f"Summary {n}.") for n in (1, 2, 3)]
    )
    monkeypatch.setattr(
        experts_ops,
        "resolve_openai_client",
        lambda *a, **k: FakeResponsesClient(structured_response(summaries)),
    )
    experts = _build(engine, tmp_path)
    ada, bob = experts["Ada Lovelace"], experts["Bob Smith"]
    assert (ada["prominent"], ada["profile"]["h_index"]) == (True, 45)
    assert (bob["prominent"], bob["profile"]["h_index"]) == (False, 12)
    assert ada["profile"]["key_works"][0]["title"] == "A trial"
    assert ada["summary"] == "Summary 1."


def test_a_lookup_takes_the_author_on_the_experts_own_paper_not_a_namesake() -> None:
    def fetch(url: str, params: dict[str, str]) -> dict[str, Any]:
        if "/works/doi:10.1/x" in url:
            return {
                "authorships": [
                    {"author": {"id": "https://openalex.org/A7", "display_name": "Wei Wang"}},
                    {"author": {"id": "https://openalex.org/A8", "display_name": "Li Na"}},
                ]
            }
        if url.endswith("/authors/A7"):
            return {"id": "https://openalex.org/A7", "display_name": "Wei Wang"}
        # A search by name finds another person only.
        return {"results": [{"id": "https://openalex.org/A99", "display_name": "Wei Wong"}]}

    backend = OpenAlexLiveBackend("key", fetch=fetch)
    person: dict[str, Any] = {"name": "Wei Wang", "institution": None}
    found = experts_ops.look_up(backend, {**person, "works": [{"doi": "10.1/x"}]})
    assert found is not None and found["id"] == "https://openalex.org/A7"
    assert experts_ops.look_up(backend, {**person, "works": []}) is None


def test_core_needs_a_share_of_the_top_score_on_a_large_map() -> None:
    # Two sources make core on a small map; on a map whose top person has 16, they do not.
    assert experts_ops.tier(1.6, top=3.2) == "core"
    assert experts_ops.tier(2.0, top=16.0) == "peripheral"
    assert experts_ops.tier(4.0, top=16.0) == "related"
    assert experts_ops.tier(8.0, top=16.0) == "core"


def test_two_entries_the_lookup_finds_to_be_one_author_become_one() -> None:
    def entry(name: str, place: str, work: str, author: str) -> dict[str, Any]:
        return {
            "name": name,
            "institution": place,
            "works": [{"id": work}],
            "scores": {"relevance": 1.0},
            "profile": {"openalex_id": author},
            "tier": "related",
        }

    merged = experts_ops._one_per_author(
        [
            entry("Vicky Stergiopoulos", "St. Michael's Hospital", "w1", "A1"),
            entry("Vicky Stergiopoulos", "Centre for Addiction and Mental Health", "w2", "A1"),
            entry("Tim Aubry", "University of Ottawa", "w3", "A2"),
        ]
    )
    assert [(e["name"], len(e["works"]), e["scores"]["relevance"]) for e in merged] == [
        ("Vicky Stergiopoulos", 2, 2.0),
        ("Tim Aubry", 1, 1.0),
    ]


def test_organisations_are_the_publishers_of_the_policy_documents_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def record(publisher: str, title: str, published: str) -> dict[str, Any]:
        return {
            "title": title,
            "published_on": published,
            "document_url": f"https://example.org/{title.replace(' ', '-')}",
            "llm_document_description": "A machine-written description.",
            "source": {"title": publisher, "type": "government", "country": "UK"},
        }

    class Overton:
        def search(self, query: str, *, max_results: int) -> list[dict[str, Any]]:
            return [
                record("A think tank", "Early years report", "2021-03-01"),
                record("NICE", "Postnatal care", "2021-04-20"),
                record("NICE", "Maternal and child nutrition", "2014-11-01"),
                {"title": "No publisher", "source": {}},
            ]

    monkeypatch.setattr(experts_ops, "_overton", lambda: Overton())

    found = experts_ops.organisations("What improves breastfeeding rates?")

    assert [(o["name"], o["documents"]) for o in found] == [("NICE", 2), ("A think tank", 1)]
    assert found[0]["examples"][0] == {
        "title": "Postnatal care",
        "year": 2021,
        "url": "https://example.org/Postnatal-care",
    }
    assert "description" not in str(found)  # the machine-written text is never used
