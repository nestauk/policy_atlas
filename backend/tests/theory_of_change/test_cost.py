"""The walk's cost line (task 054, C30): every step that calls a model is priced."""

from __future__ import annotations

from sqlalchemy import bindparam, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine

from policy_atlas.core.schema import event_log, runs
from policy_atlas.theory_of_change.cost import usd, walk_cost
from tests.theory_of_change.conftest import FinishedWalk

STEPS = ("toc_select", "toc_search_new", "toc_figures")


def test_the_pick_and_figures_steps_have_a_known_model(
    engine: Engine, stub_walk: FinishedWalk
) -> None:
    task_id = stub_walk.task_id
    usage = {"prompt": 1000, "cached": 0, "completion": 100, "total": 1100}
    completed = (
        (event_log.c.task_id == task_id)
        & (event_log.c.event_type == "component.completed")
        & (event_log.c.payload["component"].astext.in_(STEPS))
    )
    # The walk is shared: the tokens given here are rolled back.
    with engine.connect() as conn, conn.begin() as transaction:
        # The stub reports no tokens; give these steps some, as live calls would.
        conn.execute(
            update(event_log)
            .where(completed)
            .values(
                payload=event_log.c.payload.op("||")(
                    bindparam("usage", {"usage_totals": usage}, type_=JSONB)
                )
            )
        )
        walk = conn.execute(
            select(runs.c.capability_run_id)
            .join(event_log, event_log.c.run_id == runs.c.run_id)
            .where(completed)
            .limit(1)
        ).scalar_one()
        cost = walk_cost(conn, task_id=task_id, walk_id=walk)
        transaction.rollback()
    assert set(cost["steps"]) == set(STEPS)
    assert all(step["model"] != "unknown" for step in cost["steps"].values())
    assert cost["unpriced"] == [] and cost["usd"] > 0


def test_the_bedrock_route_names_the_same_models_with_a_prefix() -> None:
    usage = {"prompt": 1_000_000, "cached": 0, "completion": 0}
    assert usd("global.openai.gpt-6-luna", usage) == usd("gpt-6-luna", usage) == 0.10
    assert usd("unknown-model", usage) is None
