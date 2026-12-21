"""The "change the plan" answer at the baseline gate ends the walk as every run end does."""

from __future__ import annotations

import uuid

from sqlalchemy.engine import Engine

from policy_atlas.api.continuation import answer_check_in
from policy_atlas.core.liveness import tick_hub
from tests.api.test_baseline_gate_checkin import _option, _park_at_gate
from tests.runtime.test_runner import _cleanup


def test_change_plan_ends_the_walks_live_progress(engine: Engine) -> None:
    task_id: uuid.UUID | None = None
    try:
        task_id, walk_id, check_in_id, _plan_id = _park_at_gate(engine)
        tick_hub.begin_run(task_id, walk_id)
        tick_hub.take_changes()
        answer_check_in(
            engine,
            task_id=task_id,
            check_in_id=check_in_id,
            response=_option("change_plan"),
            actor="owner-1",
        )
        _states, ended = tick_hub.take_changes()
        assert walk_id in ended
    finally:
        if task_id is not None:
            tick_hub.end_run(task_id, walk_id)
        _cleanup(engine, task_id)
