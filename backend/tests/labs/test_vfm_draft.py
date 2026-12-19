"""Value model drafted from a theory of change: checked sources, and out of date after an edit."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.engine import Engine

from policy_atlas.api.dev_issuer import init
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import (
    source_snapshot,
    task_source_snapshot,
    toc_box,
    toc_figure,
    toc_link,
)
from policy_atlas.labs import store
from policy_atlas.labs.labs_prompt import DraftParameter, DraftParameters
from policy_atlas.labs.operations import run_operation
from policy_atlas.labs.vfm import draft
from tests.api.org_support import make_org, make_task, ops_enrol, seeded, unregistered_user
from tests.helpers import delete_task_data

QUOTE = "Children in the programme gained 0.18 SD (95% CI 0.08 to 0.28) in vocabulary."


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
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
def toc_task(engine: Engine) -> Iterator[tuple[uuid.UUID, str, dict[str, uuid.UUID]]]:
    """A committed theory: funding -> sessions -> vocabulary -> life chances, one figure."""
    owner = unregistered_user()
    now = datetime.now(UTC)
    ids = {name: uuid.uuid4() for name in ("funding", "sessions", "vocab", "life", "doc", "tss")}
    with seeded(engine) as conn:
        org_id = make_org(conn)
        ops_enrol(conn, user_id=owner, org_id=org_id)
        task_id = make_task(conn, owner_user_id=owner, org_id=org_id, capability="theory_of_change")
        for code, name, layer in (
            ("A1", "funding", "input"),
            ("P1", "sessions", "output"),
            ("S1", "vocab", "outcome_short"),
            ("I1", "life", "impact"),
        ):
            conn.execute(
                toc_box.insert().values(
                    box_id=ids[name],
                    task_id=task_id,
                    layer=layer,
                    code=code,
                    text=name,
                    result_criteria=[],
                    origin="drafted",
                    created_at=now,
                    updated_at=now,
                )
            )
        links = [("funding", "sessions"), ("sessions", "vocab"), ("vocab", "life")]
        for n, (a, b) in enumerate(links, start=1):
            ids[f"{a}-{b}"] = uuid.uuid4()
            conn.execute(
                toc_link.insert().values(
                    link_id=ids[f"{a}-{b}"],
                    task_id=task_id,
                    source_box_id=ids[a],
                    target_box_id=ids[b],
                    code=f"#{n}",
                    if_text=a,
                    for_text="children",
                    then_text=b,
                    because_text="it works",
                    origin="drafted",
                    created_at=now,
                    updated_at=now,
                )
            )
        conn.execute(
            source_snapshot.insert().values(
                source_snapshot_id=ids["doc"],
                content_hash=uuid.uuid4().hex,
                text_basis="abstract_only",
                source_locator="test",
                metadata={"title": "A language trial", "doi": "10.1234/trial"},
                created_at=now,
            )
        )
        conn.execute(
            task_source_snapshot.insert().values(
                task_source_snapshot_id=ids["tss"],
                task_id=task_id,
                source_snapshot_id=ids["doc"],
                origin="uploaded",
                ingested_at=now,
            )
        )
        conn.execute(
            toc_figure.insert().values(
                figure_id=uuid.uuid4(),
                task_id=task_id,
                link_id=ids["sessions-vocab"],
                task_source_snapshot_id=ids["tss"],
                item_hash="h",
                box="link",
                measure="vocabulary gain",
                value_text="0.18",
                value=0.18,
                ci_lower=0.08,
                ci_upper=0.28,
                unit="SD",
                effect_size_type="standardised",
                quote=QUOTE,
                created_at=now,
            )
        )
    yield task_id, owner, ids
    with engine.begin() as conn:
        # The migration downgrade guards refuse while ToC rows exist, so leave none behind.
        delete_task_data(conn, task_id)


def _call(
    engine: Engine, settings: Settings, task_id: uuid.UUID, owner: str, name: str
) -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=1) as executor:  # waits for the run on exit
        return run_operation(
            engine=engine,
            executor=executor,
            settings=settings,
            task_id=task_id,
            user_id=owner,
            agent=None,
            name=name,
            args={},
        )


def _answer(theory: draft.Theory) -> DraftParameters:
    """The model's reply: effect from the real figure, take-up from a figure that is not there."""
    [figure] = theory.figures
    return DraftParameters(
        parameters=[
            DraftParameter(
                id="effect",
                value=0.18,
                low=0.08,
                high=0.28,
                evidence="sourced",
                figure_ids=[figure],
                reason="The trial's vocabulary gain.",
            ),
            DraftParameter(
                id="take_up",
                value=1.4,
                low=0.5,
                high=0.9,
                evidence="sourced",
                figure_ids=["F99"],
                reason="A take-up figure.",
            ),
        ]
    )


def _drafted(engine: Engine, settings: Settings, task_id: uuid.UUID, owner: str) -> dict[str, Any]:
    run = _call(engine, settings, task_id, owner, "vfm.draft_from_toc")["run"]
    with engine.connect() as conn:
        finished = store.get(conn, task_id, run["id"])
        assert finished["status"] == "succeeded", finished["payload"]
        return store.get(conn, task_id, finished["payload"]["result"]["value_model_id"])


def test_a_draft_keeps_the_figure_quote_and_turns_an_invented_figure_into_an_assumption(
    engine: Engine,
    settings: Settings,
    toc_task: tuple[uuid.UUID, str, dict[str, uuid.UUID]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id, owner, ids = toc_task
    monkeypatch.setattr(draft, "ask_model", _answer)

    params = {
        p["id"]: p for p in _drafted(engine, settings, task_id, owner)["payload"]["parameters"]
    }

    effect = params["effect"]
    assert effect["evidence"] == "sourced"
    assert effect["source"]["quote"] == QUOTE
    assert (effect["source"]["title"], effect["source"]["doi"]) == (
        "A language trial",
        "10.1234/trial",
    )
    assert effect["toc"] == {"link": str(ids["sessions-vocab"])}
    take_up = params["take_up"]
    assert take_up["evidence"] == "assumed" and take_up["source"] is None
    assert take_up["low"] <= take_up["value"] == 1.0  # a share is clamped to 0..1


def test_an_edit_to_the_theory_makes_the_drafted_model_out_of_date(
    engine: Engine,
    settings: Settings,
    toc_task: tuple[uuid.UUID, str, dict[str, uuid.UUID]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id, owner, ids = toc_task
    monkeypatch.setattr(draft, "ask_model", _answer)
    model = _drafted(engine, settings, task_id, owner)
    assert _call(engine, settings, task_id, owner, "vfm.check_stale")["models"] == [
        {"id": model["id"], "stale": False, "drafted_from": model["depends_on"][0]["revision"]}
    ]

    with engine.begin() as conn:
        conn.execute(
            update(toc_box)
            .where(toc_box.c.box_id == ids["vocab"])
            .values(text="spoken language", revision=toc_box.c.revision + 1)
        )
    [checked] = _call(engine, settings, task_id, owner, "vfm.check_stale")["models"]

    assert checked["stale"] is True
    with engine.connect() as conn:  # the check reports only; it writes nothing
        assert store.get(conn, task_id, model["id"])["stale"] is False
