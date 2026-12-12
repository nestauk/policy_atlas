"""Bring a running system's data into the run queue at the first deploy.

Run as ``python -m policy_atlas.ops.takeover``.

What it does, in plain words. The release before this one kept some work in
memory or as events; this release keeps it as rows that workers take. Run it
once, after the migration and before the new release starts: ``deploy.sh``
runs it in the first deploy's path only. Its last write is the one row of
``deploy_state``: the record that it ran. Until that row exists, every deploy
takes the first-deploy path again, so a take-over cut off part-way is run
again from the start; that is safe while no new process has started. Once
workers are live, a run would end every running run as ``interrupted``, so
never run it by hand then. It needs only ``DATABASE_URL``, and prints the
count of each step as one JSON line (``takeover.done``).

The steps, in order:

1. A walk a check-in answer moved from ``paused`` to ``running`` that made no
   progress since (nothing about the walk was written after its claim) goes
   back to ``queued``, as the old start-up pass would have run it again.
2. Every other ``running`` walk, parent or child, ends ``interrupted`` with
   its ``run.interrupted`` event, as every deploy of the old release did.
3. A paused walk whose check-in answer nobody picked up goes to ``queued``.
4. Theory of change checks kept as events and not yet taken: each task's
   become one ``queued`` check (merged by the usual rule), or wait in the
   active run's payload if the task has one.
5. A walk the migration ended ``interrupted`` (a task had two active walks)
   gets the ``run.interrupted`` event it lacks; in the same transaction, the
   ``deploy_state`` row is written (if it is not there yet).

Paused walks stay paused; assessment intents not yet opened, and chat and
Task Agent turns still pending, are left as they are. A row this command
queues gets its ``queue_payload`` from stored facts: the person is the
task's owner, the plan is the row's ``plan_id``, and the watch agent is on.
"""

from __future__ import annotations

import argparse
import uuid
from collections.abc import Sequence
from typing import Any

import structlog
from sqlalchemy import text, update
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core.logging import configure_logging
from policy_atlas.ops.deploy_stop import engine_from_environment
from policy_atlas.runtime.worker import QUEUE_PAYLOAD_VERSION

log = structlog.get_logger()

#: Step 1: running parentless walks whose last event is the claim of a
#: check-in answer, with nothing written about the walk after it.
NO_PROGRESS_SINCE_CLAIM = text(
    """
    SELECT cr.capability_run_id, cr.task_id, cr.plan_id, t.owner_user_id,
           claimed.payload ->> 'requested_event_id' AS requested_event_id,
           claimed.payload ->> 'decision_event_id' AS decision_event_id
    FROM capability_run cr
    JOIN task t ON t.task_id = cr.task_id
    JOIN LATERAL (
        SELECT e.sequence, e.payload FROM event_log e
        WHERE e.task_id = cr.task_id AND e.event_type = 'continuation.claimed'
          AND e.payload ->> 'capability_run_id' = cr.capability_run_id::text
        ORDER BY e.sequence DESC LIMIT 1
    ) claimed ON true
    WHERE cr.status = 'running' AND cr.parent_capability_run_id IS NULL
      AND NOT EXISTS (
        SELECT 1 FROM event_log p
        WHERE p.task_id = cr.task_id AND p.sequence > claimed.sequence
          AND (
            p.payload ->> 'capability_run_id' = cr.capability_run_id::text
            OR p.run_id IN (
              SELECT r.run_id FROM runs r WHERE r.capability_run_id = cr.capability_run_id
            )
          )
      )
    """
)

#: Step 3: paused walks with a check-in answer that no claim points at.
UNCLAIMED_ANSWERS = text(
    """
    SELECT DISTINCT ON (cr.capability_run_id)
           cr.capability_run_id, cr.task_id, cr.plan_id, t.owner_user_id,
           r.event_id::text AS requested_event_id,
           r.payload ->> 'decision_event_id' AS decision_event_id
    FROM event_log r
    JOIN capability_run cr ON cr.task_id = r.task_id
     AND cr.capability_run_id = (r.payload ->> 'capability_run_id')::uuid
    JOIN task t ON t.task_id = cr.task_id
    WHERE r.event_type = 'continuation.requested' AND cr.status = 'paused'
      AND NOT EXISTS (
        SELECT 1 FROM event_log c
        WHERE c.task_id = r.task_id AND c.event_type = 'continuation.claimed'
          AND c.payload ->> 'requested_event_id' = r.event_id::text
      )
    ORDER BY cr.capability_run_id, r.sequence DESC
    """
)

#: Step 4: Theory of change checks queued as events that no dequeue names. An
#: event with ``held_in`` was written by this release, whose checks wait in a
#: run's payload: it is history, never taken over.
UNTAKEN_CHECKS = text(
    """
    SELECT q.task_id, q.sequence, q.payload
    FROM event_log q
    WHERE q.event_type = 'toc.check_queued'
      AND NOT q.payload ? 'held_in'
      AND NOT EXISTS (
        SELECT 1 FROM event_log d, jsonb_array_elements_text(d.payload -> 'sequences') s(seq)
        WHERE d.task_id = q.task_id AND d.event_type = 'toc.check_dequeued'
          AND s.seq::bigint = q.sequence
      )
    ORDER BY q.task_id, q.sequence
    """
)

#: Step 5: walks ended ``interrupted`` in the last day with no terminal event
#: (the migration ends all but the newest of a task's active walks).
SILENT_INTERRUPTS = text(
    """
    SELECT cr.capability_run_id, cr.task_id FROM capability_run cr
    WHERE cr.status = 'interrupted' AND cr.parent_capability_run_id IS NULL
      AND cr.ended_at > now() - interval '1 day'
      AND NOT EXISTS (
        SELECT 1 FROM event_log e
        WHERE e.task_id = cr.task_id
          AND e.event_type IN ('run.interrupted', 'run.finished')
          AND e.payload ->> 'capability_run_id' = cr.capability_run_id::text
      )
    """
)


def _continue_payload(row: Any) -> dict[str, Any]:
    """The ``queue_payload`` of a walk that continues after a check-in answer."""
    return {
        "v": QUEUE_PAYLOAD_VERSION,
        "agent": True,
        "plan_id": str(row.plan_id),
        "continuation": {
            "requested_event_id": row.requested_event_id,
            "decision_event_id": row.decision_event_id,
            "by": row.owner_user_id,
        },
    }


def _queue_again(conn: Connection, row: Any, *, was: str) -> bool:
    from policy_atlas.core import events
    from policy_atlas.core.schema import capability_run

    changed = conn.execute(
        update(capability_run)
        .where(capability_run.c.capability_run_id == row.capability_run_id)
        .where(capability_run.c.status == was)
        .values(status="queued", queue_payload=_continue_payload(row), claimed_by=None)
    ).rowcount
    if changed:
        events.append(
            conn,
            task_id=row.task_id,
            run_id=None,
            event_type="run.queued",
            payload={"capability_run_id": str(row.capability_run_id), "status": "queued"},
        )
    return bool(changed)


def take_over(engine: Engine) -> dict[str, int]:
    """Run the steps, each in its own transaction.

    Args:
        engine: Database engine, on the migrated schema.

    Returns:
        The count of each step.
    """
    from policy_atlas.api.continuation import end_walk_tree
    from policy_atlas.api.locks import task_lock
    from policy_atlas.api.toc_start import queue_waiting_checks
    from policy_atlas.core import events

    counts = {
        "queued_without_progress": 0,
        "interrupted": 0,
        "queued_answers": 0,
        "checks_queued": 0,
        "checks_waiting": 0,
        "interrupt_events": 0,
    }
    with engine.begin() as conn:
        for row in conn.execute(NO_PROGRESS_SINCE_CLAIM).all():
            task_lock(conn, row.task_id)
            counts["queued_without_progress"] += _queue_again(conn, row, was="running")
    with engine.begin() as conn:
        roots = conn.execute(
            text(
                "SELECT capability_run_id, task_id FROM capability_run "
                "WHERE status = 'running' AND parent_capability_run_id IS NULL"
            )
        ).all()
        for root in roots:
            task_lock(conn, root.task_id)
            counts["interrupted"] += len(
                end_walk_tree(
                    conn, task_id=root.task_id, root_id=root.capability_run_id,
                    status="interrupted",
                )
            )
        # A child left running whose parent is not running ends on its own.
        for child in conn.execute(
            text("SELECT capability_run_id, task_id FROM capability_run WHERE status = 'running'")
        ).all():
            task_lock(conn, child.task_id)
            counts["interrupted"] += len(
                end_walk_tree(
                    conn, task_id=child.task_id, root_id=child.capability_run_id,
                    status="interrupted", children=False,
                )
            )
    with engine.begin() as conn:
        for row in conn.execute(UNCLAIMED_ANSWERS).all():
            task_lock(conn, row.task_id)
            counts["queued_answers"] += _queue_again(conn, row, was="paused")
    with engine.begin() as conn:
        by_task: dict[uuid.UUID, list[Any]] = {}
        for row in conn.execute(UNTAKEN_CHECKS).all():
            by_task.setdefault(row.task_id, []).append(row)
        for task_id, rows in by_task.items():
            owner = conn.execute(
                text("SELECT owner_user_id FROM task WHERE task_id = :t"), {"t": task_id}
            ).scalar_one()
            entries = [
                {
                    "links": list(row.payload.get("links") or []),
                    "mode": row.payload.get("mode") or "new_items",
                    "studies": dict(row.payload.get("studies") or {}),
                    "by": row.payload.get("by") or owner,
                }
                for row in rows
            ]
            # The taken checks are named as the release before named them, so a
            # second run of this command finds none.
            events.append(
                conn,
                task_id=task_id,
                run_id=None,
                event_type="toc.check_dequeued",
                payload={"sequences": [int(row.sequence) for row in rows], "reason": "takeover"},
            )
            if queue_waiting_checks(conn, task_id=task_id, entries=entries):
                counts["checks_queued"] += 1
            else:
                counts["checks_waiting"] += len(entries)
    with engine.begin() as conn:
        for row in conn.execute(SILENT_INTERRUPTS).all():
            events.append(
                conn,
                task_id=row.task_id,
                run_id=None,
                event_type="run.interrupted",
                payload={"capability_run_id": str(row.capability_run_id)},
            )
            counts["interrupt_events"] += 1
        # Last, with the last step's writes: the record that the take-over ran.
        conn.execute(text("INSERT INTO deploy_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING"))
    return counts


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command.

    Args:
        argv: Command-line arguments without the program name (none are taken).

    Returns:
        0 on success, 1 on any failure.
    """
    configure_logging()
    argparse.ArgumentParser(
        description="Take over the old shape's data at the first deploy."
    ).parse_args(argv)
    try:
        engine = engine_from_environment()
        try:
            counts = take_over(engine)
        finally:
            engine.dispose()
    except Exception as error:  # noqa: BLE001 - the command must return a failure status
        log.error("takeover.failed", error_class=type(error).__name__)
        return 1
    log.info("takeover.done", **counts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
