"""Checks asked for while a walk runs wait in that walk's payload, then run as one walk."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from policy_atlas.api.toc_start import (
    clear_queue,
    queue_check,
    queued_link_ids,
    write_waiting_checks,
)
from policy_atlas.core.schema import capability_run, evidence_scope
from tests.helpers import now, seed_toc_task, seed_walk


def test_queued_checks_of_one_mode_run_as_one_walk(
    engine: Engine, cleanup: list[uuid.UUID]
) -> None:
    """Checks wait in the active walk's payload; when it ends, one mode's checks run as one."""
    from policy_atlas.runtime.agent import persist_approved_plan
    from tests.theory_of_change.test_walks import toc_plan

    with engine.begin() as conn:
        seeded: dict[str, Any] = seed_toc_task(conn)
        task_id = seeded["task_id"]
        cleanup.append(task_id)
        persist_approved_plan(conn, task_id=task_id, plan=toc_plan())
        walk = seed_walk(conn, task_id, capability="theory_of_change", status="running")
        for links, mode in ((["a"], "find_more"), (["b"], "new_items"), (["c", "a"], "find_more")):
            queue_check(
                conn,
                task_id=task_id,
                walk_id=walk.walk_id,
                link_ids=links,
                mode=mode,
                studies=None,
                user_id="u",
            )
        assert queued_link_ids(conn, task_id) == ["a", "b", "c"]
        _end(conn, walk.walk_id)

    assert _take_queued_check(engine, task_id=task_id, ended_run_id=walk.walk_id)
    with engine.begin() as conn:
        queued = conn.execute(
            select(capability_run.c.capability_run_id, evidence_scope.c.context)
            .join(
                evidence_scope,
                evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id,
            )
            .where(capability_run.c.task_id == task_id)
            .where(capability_run.c.status == "queued")
        ).one()
        assert queued.context["links"] == ["a", "c"] and queued.context["mode"] == "find_more"
        assert queued_link_ids(conn, task_id) == ["b"]

        clear_queue(conn, task_id)
        assert queued_link_ids(conn, task_id) == []
        _end(conn, queued.capability_run_id)
    assert not _take_queued_check(engine, task_id=task_id, ended_run_id=queued.capability_run_id)


def _take_queued_check(engine: Engine, *, task_id: uuid.UUID, ended_run_id: uuid.UUID) -> bool:
    with engine.begin() as conn:
        return write_waiting_checks(conn, task_id=task_id, ended_run_id=ended_run_id)


def _end(conn: Any, walk_id: uuid.UUID) -> None:
    conn.execute(
        update(capability_run)
        .where(capability_run.c.capability_run_id == walk_id)
        .values(status="succeeded", ended_at=now())
    )
