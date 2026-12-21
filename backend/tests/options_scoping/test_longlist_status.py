"""The longlist status: each option marked against the stored measures, never blocking."""

from __future__ import annotations

import json
from typing import Any

from openai.types.responses import EasyInputMessageParam
from pydantic import BaseModel
from sqlalchemy.engine import Connection

from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.reads_backend import StubReadsBackend
from policy_atlas.options_scoping.status.longlist_status_prompt import LonglistStatusWire
from policy_atlas.options_scoping.status.status import longlist_status_scope
from policy_atlas.runtime.step_io import StepIO
from tests.options_scoping.test_longlist import _Walk


def _status(**values: Any) -> dict[str, Any]:
    return {
        "home_government": "UK Government",
        "status": "none_found",
        "matched_measures": [],
        "where": None,
        "date": None,
        "phrase": None,
        "also_in_place_in": [],
        "would_be_new": "It would be new here.",
        **values,
    }


def _run(walk: _Walk, backend: StubReadsBackend) -> dict[str, Any]:
    run_id = walk.run()
    return longlist_status_scope(
        StepIO.over_connection(walk.conn, task_id=walk.task_id, run_id=run_id),
        task_id=walk.task_id,
        run_id=run_id,
        context=ScopeContext(scope_id=walk.scope_id, intent="longlist intent", context={}),
        backend=backend,
    )


def _options_sent(messages: list[EasyInputMessageParam]) -> list[dict[str, Any]]:
    text = str(messages[-1]["content"])
    return list(json.loads(text.split("THE LONGLIST (data; id, name, description):", 1)[1]))


def test_every_option_gets_a_status_and_an_in_place_one_keeps_its_measure_and_date(
    conn: Connection,
) -> None:
    walk = _Walk(conn)
    [guarantee, _] = walk.baseline(
        measures=[
            {"name": "Youth guarantee", "events": [{"date": "2024-04", "marks": "started"}]},
            {"name": "Kickstart"},
        ],
        powers=[{"level": "UK", "body": "DWP", "powers": "Employment support"}],
    )
    walk.option("A youth guarantee")
    walk.option("Wage subsidies")

    def answer(messages: list[EasyInputMessageParam]) -> BaseModel:
        first, second = _options_sent(messages)
        return LonglistStatusWire.model_validate(
            {
                "options": [
                    _status(
                        id=first["id"],
                        status="in_place",
                        matched_measures=["M001", "M999"],
                        where="England",
                        date="2024-04",
                        also_in_place_in=["Wales"],
                        would_be_new="A wider age group.",
                    ),
                    _status(id=second["id"], date="next spring"),
                    _status(id="O042"),
                ]
            }
        )

    backend = StubReadsBackend(answers={"longlist_status": answer})
    summary = _run(walk, backend)

    assert (summary["options"], summary["marked"], summary["dropped"]) == (2, 2, 1)
    options = walk.options()
    assert {row.status for row in options.values()} == {"in_place", "none_found"}
    in_place = options["A youth guarantee"]
    assert in_place.status == "in_place"
    assert in_place.status_also_in == ["Wales"]
    assert in_place.would_be_new == "A wider age group."
    assert in_place.status_basis == {
        "where": "England",
        "date": "2024-04",
        "phrase": None,
        "home_government": "UK Government",
        "measures": [str(guarantee)],
    }
    assert options["Wage subsidies"].status_basis["date"] is None
    [(step, messages)] = backend.structured_calls
    assert step == "longlist_status"
    assert "Employment support" in str(messages[-1]["content"])


def test_an_option_the_answer_omits_is_asked_once_more_then_stays_unmarked_and_counted(
    conn: Connection,
) -> None:
    walk = _Walk(conn)
    walk.baseline(measures=[{"name": "Youth guarantee"}])
    walk.option("A youth guarantee")
    walk.option("Wage subsidies")

    def only_the_first(messages: list[EasyInputMessageParam]) -> BaseModel:
        first = _options_sent(messages)[0]
        return LonglistStatusWire.model_validate({"options": [_status(id=first["id"])]})

    backend = StubReadsBackend(answers={"longlist_status": only_the_first})
    summary = _run(walk, backend)
    assert len(backend.structured_calls) == 2
    assert (summary["marked"], summary["unmarked"]) == (1, 1)
    assert walk.options()["Wage subsidies"].status is None

    def down(messages: list[EasyInputMessageParam]) -> BaseModel:
        raise RuntimeError("provider down")

    summary = _run(walk, StubReadsBackend(answers={"longlist_status": down}))
    assert (summary["options"], summary["marked"], summary["failed"]) == (1, 0, 1)
    assert walk.options()["Wage subsidies"].status is None

