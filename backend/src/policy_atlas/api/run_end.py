"""One function that ends a walk: its status, its end event and what every end brings with it.

Every way a run or a walk under it can end calls :func:`end_run` in the
transaction that ends it: the runner when a walk finishes, a cancel, a check-in
answer, a parent that cuts a child off, a lost worker, the resume limit and the
take-over command. The log line, the metric and the analytics event of a run's
end follow from its end event (``core.events``).

**Lock order.** Every writer takes the rows it needs in one order, so two of
them can only wait for each other, never deadlock: the task's row first (the
API's task lock, or :func:`~policy_atlas.api.lifecycle.touch_task`, which takes
the same row), then the walk's row, then the task's next event number. A
caller that ends a tree of walks takes the task lock before the first one. A
child's own step end takes its event number before its row (the other order);
when the two meet, Postgres breaks the deadlock, and the loser's write is tried
again (``fencing.fenced_write``).
"""

from __future__ import annotations

import functools
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.engine import Connection

from policy_atlas.api.lifecycle import touch_task
from policy_atlas.core import events
from policy_atlas.core.liveness import tick_hub
from policy_atlas.core.schema import capability_run, evidence_scope
from policy_atlas.options_scoping.assess.store import (
    OPTION_ASSESSMENT_KEY,
    STOPPED_RUN_REASON,
    fail_unfinished,
    listed_assessment_ids,
)
from policy_atlas.runtime import stops
from policy_atlas.runtime.conversation_lifecycle import close_task_agent_conversation
from policy_atlas.runtime.scoping_plan import ASSESSMENT_PURPOSE, TARGETED_PURPOSE
from policy_atlas.runtime.toc_plan import TOC_PURPOSE

#: The statuses of a walk that has not ended.
ACTIVE_STATUSES = ("queued", "running", "paused")


def end_run(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    walk_id: uuid.UUID,
    status: str,
    reason: str | None = None,
    event_run_id: uuid.UUID | None = None,
    payload: Mapping[str, Any] | None = None,
    stop: bool = False,
    assessment_reason: str | None = STOPPED_RUN_REASON,
    follow_on: Callable[[Connection], None] | None = None,
) -> bool:
    """End one walk in the caller's transaction, if it has not ended yet.

    The walk's row changes only while it is still active, so of two enders
    only the first ends it; the second changes nothing and gets ``False``.
    When the walk ends here, in this order:

    1. A walk the user started (it has no parent) touches its task first.
    2. The row takes ``status`` and the end time (and the stop flag with ``stop``).
    3. The end event: ``run.interrupted`` for ``interrupted``, else
       ``run.finished`` with the status.
    4. An assessment walk fails the assessments it leaves unfinished.
    5. A walk the user started that succeeded closes the task's Task Agent
       conversation; an option search and a Theory of change walk never do
       (the thread the user is watching stays open).
    6. ``follow_on``: what follows the walk, so it commits with the end.
    7. A walk the user started queues the Theory of change checks that waited
       behind it.
    8. Once the transaction commits, the live-progress hub forgets the run.

    Args:
        conn: A connection inside the caller's write transaction.
        task_id: The task.
        walk_id: The walk.
        status: ``succeeded``, ``degraded``, ``failed``, ``aborted`` or ``interrupted``.
        reason: Why the walk ended, on its end event, or ``None``.
        event_run_id: The step attempt the end event belongs to, or ``None``.
        payload: More fields for the end event (the run's cost line).
        stop: Also set the walk's stop flag, so a walk still on its way stops
            at its next check (its parent cut it off).
        assessment_reason: Why an assessment walk's unfinished assessments
            failed; ``None`` leaves them to the caller (a parent that cut the
            walk off gives its own reason).
        follow_on: Writes what follows the walk, in this transaction.

    Returns:
        Whether this call ended the walk.
    """
    walk = conn.execute(
        select(
            capability_run.c.parent_capability_run_id,
            evidence_scope.c.purpose,
            evidence_scope.c.context,
        )
        .select_from(
            capability_run.outerjoin(
                evidence_scope,
                (evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
                & (evidence_scope.c.task_id == capability_run.c.task_id),
            )
        )
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == walk_id)
    ).one_or_none()
    if walk is None:
        return False
    started_by_user = walk.parent_capability_run_id is None
    if started_by_user:
        touch_task(conn, task_id)
    ended_at = datetime.now(UTC)
    changed = conn.execute(
        update(capability_run)
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.capability_run_id == walk_id)
        .where(capability_run.c.status.in_(ACTIVE_STATUSES))
        .values(
            status=status,
            ended_at=ended_at,
            **({"stop_reason": stops.CANCEL} if stop else {}),
        )
    ).rowcount
    if not changed:
        return False
    body: dict[str, Any] = {"capability_run_id": str(walk_id)}
    if status != "interrupted":
        body["status"] = status
    if reason is not None:
        body["reason"] = reason
    events.append(
        conn,
        task_id=task_id,
        run_id=event_run_id,
        event_type="run.interrupted" if status == "interrupted" else "run.finished",
        payload={**body, **(payload or {})},
    )
    context = walk.context if isinstance(walk.context, Mapping) else {}
    if walk.purpose == ASSESSMENT_PURPOSE and assessment_reason is not None:
        own = context.get(OPTION_ASSESSMENT_KEY)
        ids = [uuid.UUID(str(own))] if own is not None else listed_assessment_ids(context)
        fail_unfinished(conn, task_id=task_id, ids=ids, reason=assessment_reason)
    if (
        status in ("succeeded", "degraded")
        and started_by_user
        and walk.purpose not in (TARGETED_PURPOSE, TOC_PURPOSE)
    ):
        close_task_agent_conversation(conn, task_id=task_id, closed_at=ended_at)
    if follow_on is not None:
        follow_on(conn)
    if started_by_user:
        # Imported here: it queues a run through the API's admission rules.
        from policy_atlas.api.toc_start import write_waiting_checks

        write_waiting_checks(conn, task_id=task_id, ended_run_id=walk_id)
    events.on_commit(conn, functools.partial(tick_hub.end_run, task_id, walk_id))
    return True
