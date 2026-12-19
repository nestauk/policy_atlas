"""Expert map: authors grouped by name and institution, and the overlooked flag."""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete
from sqlalchemy.engine import Engine

from policy_atlas.api.dev_issuer import init
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import labs_object
from policy_atlas.labs import store
from policy_atlas.labs.operations import run_operation
from tests.api.org_support import make_task, seeded, unregistered_user
from tests.helpers import seed_source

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


def test_authors_group_by_name_and_institution_and_uncited_ones_are_overlooked(
    engine: Engine, tmp_path: Path
) -> None:
    owner = unregistered_user()
    with seeded(engine) as conn:
        task_id: uuid.UUID = make_task(conn, owner_user_id=owner)
        # Ada at UCL twice (once spelled in capitals, once with no institution):
        # one expert, two recent works, cited by no policy document.
        seed_source(
            conn, task_id, _paper("10.1/a", YEAR - 1, ("Ada Lovelace", "UCL"), ("Carol Ng", "LSE"))
        )
        seed_source(
            conn,
            task_id,
            _paper("10.1/b", YEAR - 2, ("ADA LOVELACE", None), ("Bob Smith", "Oxford")),
        )
        # Bob: as relevant and recent, but a policy document cites his older paper.
        seed_source(conn, task_id, _paper("10.1/c", YEAR - 15, ("Bob Smith", "Oxford")))
        seed_source(
            conn,
            task_id,
            {
                "backend": "overton",
                "title": "Guidance",
                "year": YEAR,
                "provider_fields": {"cites": {"scholarly": [{"doi": "10.1/C"}], "people": []}},
            },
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
            built = store.get(conn, task_id, started["object"]["id"])
    finally:
        with engine.begin() as conn:
            conn.execute(delete(labs_object).where(labs_object.c.task_id == task_id))

    experts = {e["name"]: e for e in built["payload"]["experts"]}
    assert sorted(experts) == ["Ada Lovelace", "Bob Smith", "Carol Ng"]
    assert experts["Ada Lovelace"]["institution"] == "UCL"
    assert len(experts["Ada Lovelace"]["works"]) == 2
    assert experts["Bob Smith"]["scores"]["policy_visibility"] == 1
    assert [name for name, e in experts.items() if e["overlooked"]] == ["Ada Lovelace"]
