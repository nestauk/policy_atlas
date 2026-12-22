"""Cost-benefit model drafted from a theory of change: checked sources, stale after an edit."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, update
from sqlalchemy.engine import Engine

from policy_atlas.api.dev_issuer import init
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import (
    labs_object,
    source_snapshot,
    task_link,
    task_source_snapshot,
    toc_box,
    toc_figure,
    toc_link,
)
from policy_atlas.labs import store
from policy_atlas.labs.labs_prompt import (
    DraftParameter,
    DraftParameters,
    FoundFigure,
    FoundFigures,
    JudgedFigure,
    JudgedFigures,
    ParameterSearches,
    SearchPlan,
    SketchBox,
    SketchedTheory,
    SketchLink,
)
from policy_atlas.labs.operations import run_operation
from policy_atlas.labs.review import ops as review_ops
from policy_atlas.labs.vfm import draft
from tests.api.org_support import make_org, make_task, ops_enrol, seeded, unregistered_user
from tests.helpers import (
    FakeResponsesClient,
    delete_task_data,
    seed_walk,
    structured_response,
)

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
        # The value-for-money task takes the theory as context.
        walk = seed_walk(conn, task_id, capability="theory_of_change", plan_payload={})
        vfm_task = make_task(conn, owner_user_id=owner, org_id=org_id, capability="value_for_money")
        conn.execute(
            task_link.insert().values(
                link_id=uuid.uuid4(),
                source_task_id=task_id,
                target_task_id=vfm_task,
                source_capability_run_id=walk.walk_id,
                created_by=owner,
                created_at=now,
            )
        )
    yield vfm_task, owner, ids
    with engine.begin() as conn:
        # The migration downgrade guards refuse while ToC or Labs rows exist, so leave none.
        conn.execute(delete(labs_object).where(labs_object.c.task_id == vfm_task))
        conn.execute(delete(task_link).where(task_link.c.target_task_id == vfm_task))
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
        outcome_unit="a gain of one standard deviation in vocabulary for one child",
        parameters=[
            DraftParameter(
                id="effect",
                value=0.18,
                low=0.08,
                high=0.28,
                evidence="sourced",
                figure_ids=[figure],
                basis="direct",
                reason="The trial's vocabulary gain.",
            ),
            DraftParameter(
                id="take_up",
                value=1.4,
                low=0.5,
                high=0.9,
                evidence="sourced",
                figure_ids=["F99"],
                basis="direct",
                reason="A take-up figure.",
            ),
        ]
    )


def _drafted(engine: Engine, settings: Settings, task_id: uuid.UUID, owner: str) -> dict[str, Any]:
    run = _call(engine, settings, task_id, owner, "vfm.draft")["run"]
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
    monkeypatch.setattr(draft, "find_figures", lambda theory, search: {})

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


def _figure(parameter: str, number: float, quote: str) -> FoundFigure:
    return FoundFigure(
        parameter=parameter, number=number, low=None, high=None, unit="£", measure="A figure",
        population=None, place="England", year=None, fit="similar", quote=quote,
    )


def test_a_searched_figure_sources_a_number_only_when_its_quote_and_number_check_out(
    engine: Engine,
    settings: Settings,
    toc_task: tuple[uuid.UUID, str, dict[str, uuid.UUID]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id, owner, _ids = toc_task
    paper = {
        "text": "The programme cost £420 per child. Gains were still present two years later.",
        "source": {"title": "A cost study", "doi": "10.1234/cost", "url": None, "year": 2021},
    }
    monkeypatch.setattr(review_ops, "publication_search", lambda *_: lambda q: [paper])
    plan = SearchPlan(
        intervention="Language sessions", family="Early language support",
        delivery_family="Small-group sessions", outcome="Vocabulary",
        parameters=[ParameterSearches(id="cost_per_participant", queries=["cost per child"])],
    )
    read = FoundFigures(figures=[
        _figure("cost_per_participant", 420, "The programme cost £420 per child."),
        _figure("persistence", 5, "Gains lasted five years."),  # the quote is not in the text
        _figure("setup_cost", 9000, "The programme cost £420 per child."),  # nor the number
    ])

    def ask(step: str, name: str, system: str, user: str, fmt: Any, *rest: Any) -> Any:
        if fmt is SearchPlan:
            return plan
        if fmt is FoundFigures:
            return read
        return JudgedFigures(
            figures=[JudgedFigure(id="C1", match="proxy", design="economic", why="A wider cost.")]
        )

    monkeypatch.setattr(review_ops, "_ask", ask)

    def answer(theory: draft.Theory) -> DraftParameters:
        [found] = [fid for fid, f in theory.figures.items() if f.get("parameter")]
        return DraftParameters(
            outcome_unit="a child at the expected level",
            parameters=[
                DraftParameter(id="cost_per_participant", value=420, low=300, high=550,
                               evidence="sourced", figure_ids=[found], basis="direct",
                               reason="From the paper."),
            ],
        )

    monkeypatch.setattr(draft, "ask_model", answer)

    params = {
        p["id"]: p for p in _drafted(engine, settings, task_id, owner)["payload"]["parameters"]
    }

    cost = params["cost_per_participant"]
    assert cost["evidence"] == "sourced"
    assert (cost["source"]["title"], cost["source"]["quote"]) == (
        "A cost study",
        "The programme cost £420 per child.",
    )
    assert cost["strength"] == "weak"  # the judge called the figure a proxy


def test_a_number_read_in_overtons_summary_of_a_policy_document_is_weak(
    engine: Engine,
    settings: Settings,
    toc_task: tuple[uuid.UUID, str, dict[str, uuid.UUID]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id, owner, _ids = toc_task
    summary = {
        "figure_id": "S1", "link": None, "box": None, "measure": "Cost per child",
        "value_text": "420", "value": 420.0, "ci_lower": None, "ci_upper": None, "unit": "£",
        "effect_size_type": None, "population": None, "place": "England", "year": "2021",
        "quote": "The programme cost £420 per child.", "title": "A costing guide", "doi": None,
        "url": "https://example.org/guide", "origin": "overton",
        "parameter": "cost_per_participant", "fit": "same", "design": "economic",
        "match": "measures",
    }
    monkeypatch.setattr(draft, "find_figures", lambda theory, search: {"S1": summary})
    answer = DraftParameters(
        outcome_unit="a child at the expected level",
        parameters=[
            DraftParameter(id="cost_per_participant", value=420, low=300, high=550,
                           evidence="sourced", figure_ids=["S1"], basis="direct",
                           reason="From the guide."),
        ],
    )
    monkeypatch.setattr(draft, "ask_model", lambda theory: answer)

    params = {
        p["id"]: p for p in _drafted(engine, settings, task_id, owner)["payload"]["parameters"]
    }

    cost = params["cost_per_participant"]
    assert (cost["evidence"], cost["strength"]) == ("sourced", "weak")
    assert cost["source"]["origin"] == "overton"


def test_an_edit_to_the_theory_makes_the_drafted_model_out_of_date(
    engine: Engine,
    settings: Settings,
    toc_task: tuple[uuid.UUID, str, dict[str, uuid.UUID]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id, owner, ids = toc_task
    monkeypatch.setattr(draft, "ask_model", _answer)
    monkeypatch.setattr(draft, "find_figures", lambda theory, search: {})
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


def test_with_no_theory_in_its_context_a_draft_sketches_one_and_assumes_every_number(
    engine: Engine, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = unregistered_user()
    with seeded(engine) as conn:
        task_id = make_task(conn, owner_user_id=owner, capability="value_for_money")
    sketch = SketchedTheory(
        title="Tutoring",
        boxes=[
            SketchBox(key="B1", layer="input", text="Funding for tutors"),
            SketchBox(key="B2", layer="output", text="Pupils tutored"),
            SketchBox(key="B3", layer="outcome_short", text="Better reading"),
            SketchBox(key="B4", layer="outcome_long", text="Better grades at 16"),
            SketchBox(key="B5", layer="impact", text="Higher earnings"),
        ],
        links=[
            SketchLink(key="L1", source="B1", target="B2", text="schools hire tutors"),
            SketchLink(key="L2", source="B2", target="B3", text="sessions happen"),
            SketchLink(key="L3", source="B3", target="B4", text="skills last"),
            SketchLink(key="L4", source="B4", target="B5", text="grades pay off"),
            SketchLink(key="L5", source="B1", target="B5", text="skips layers"),
        ],
    )
    monkeypatch.setattr(
        draft,
        "resolve_openai_client",
        lambda *a, **k: FakeResponsesClient(structured_response(sketch)),
    )
    empty = DraftParameters(outcome_unit="a pupil reading well", parameters=[])
    monkeypatch.setattr(draft, "ask_model", lambda theory: empty)
    monkeypatch.setattr(draft, "find_figures", lambda theory, search: {})
    try:
        model = _drafted(engine, settings, task_id, owner)
    finally:
        with engine.begin() as conn:
            conn.execute(delete(labs_object).where(labs_object.c.task_id == task_id))

    assert {b["id"] for b in model["payload"]["toc"]["boxes"]} == {"B1", "B2", "B3", "B4", "B5"}
    assert "L5" not in {k["id"] for k in model["payload"]["toc"]["links"]}  # input to impact
    assert {p["evidence"] for p in model["payload"]["parameters"]} == {"assumed"}
    assert model["depends_on"] == []
