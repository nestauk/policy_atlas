"""The assessment run's option walks: start them, wait for them, record how each ended.

An assessment run is one parent walk (intent record purpose ``assessment``,
its context listing the run's ``option_assessment`` rows). Just before its
``assess_options`` step, the runner calls :func:`run_option_assessments`:

- one child walk for each row still ``queued``, on the process-wide
  :func:`~policy_atlas.runtime.walk_pool.assess_pool` (never the walk
  executor, where the waiting parent sits, nor the option-search pool). Each
  child runs under its own intent record (purpose ``assessment``, context
  naming its row), so its steps find their option and row there;
- one wait for all of them, outside any transaction, publishing the built
  tick ("n of M options done"). Each child may run ``assess_walk_limit_s``
  from when a pool worker starts it (time queued for the shared pool does not
  count); a child over it is marked ``interrupted`` and its row ``failed``
  with that reason at once. The whole wait stops at ``assess_wait_ceiling_s``;
  a child still running then ends the same way, and one that never started
  is failed as not started.

A child's own end (:func:`end_assessment_walk`, from the runner's finish)
marks its row ``failed`` with a plain reason when the walk did not leave it
``assessed``; the others go on. The fan-out and the wait reuse the option
search's barriers (:mod:`policy_atlas.runtime.option_search`), under their own
stage.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core import limits
from policy_atlas.core.schema import evidence_scope, option, option_assessment
from policy_atlas.options_scoping.assess.inputs import option_text
from policy_atlas.options_scoping.assess.store import (
    OPTION_ASSESSMENT_KEY,
    UNFINISHED_STATES,
    fail_unfinished,
    listed_assessment_ids,
)
from policy_atlas.runtime import fencing
from policy_atlas.runtime.capability_registry import OPTIONS_SCOPING
from policy_atlas.runtime.option_search import (
    OPTION_ASSESSMENTS_STAGE,
    ChildSearchRequest,
    JoinOutcome,
    _fan_out,
    dispatched_children,
    join_option_searches,
    unattended_plan,
)
from policy_atlas.runtime.scoping_plan import ASSESSMENT_PURPOSE, scoping_scope_context
from policy_atlas.runtime.walk_pool import assess_pool

if TYPE_CHECKING:
    from policy_atlas.runtime.runner import RunnerBackends, RunStepOutcome

log = structlog.get_logger()


def _fail_rows_of_walks(
    engine: Engine, *, task_id: uuid.UUID, walk_ids: Sequence[uuid.UUID], reason: str
) -> None:
    """Fail the unfinished assessment rows the given option walks were running."""

    def fail_rows() -> None:
        with engine.begin() as conn:
            fail_unfinished(
            conn,
            task_id=task_id,
                ids=list(
                    conn.execute(
                        select(option_assessment.c.option_assessment_id)
                        .where(option_assessment.c.task_id == task_id)
                        .where(option_assessment.c.capability_run_id.in_(list(walk_ids)))
                    ).scalars()
                ),
                reason=reason,
            )

    fencing.retry_write(fail_rows, name="assessment.rows_failed")


def _walk_request(row: Any, *, plan: Any, plan_row: Mapping[str, Any]) -> ChildSearchRequest:
    """One option's walk: its own intent record, naming its assessment row."""
    return ChildSearchRequest(
        intent=option_text(row),
        context=scoping_scope_context(
            {
                "capability": OPTIONS_SCOPING,
                "option_id": str(row.option_id),
                OPTION_ASSESSMENT_KEY: str(row.option_assessment_id),
            }
        ),
        plan=plan,
        plan_id=uuid.UUID(str(plan_row["plan_id"])),
        pool=assess_pool,
        purpose=ASSESSMENT_PURPOSE,
        unattended=True,
    )


def run_option_assessments(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    parent_id: uuid.UUID,
    evidence_scope_id: uuid.UUID,
    plan_row: Mapping[str, Any],
    backends: RunnerBackends,
    session_id: uuid.UUID | None,
    on_end: Callable[[Connection], None] | None = None,
) -> JoinOutcome:
    """Start an option walk for each queued row of the run, wait for all, record the ends.

    Idempotent: a fan-out that already ran (its stage event is stored) is not
    run again; its children are waited for. The rows the wait leaves
    unfinished end in the transaction that records the wait's end.

    Args:
        engine: Database engine.
        task_id: The task.
        parent_id: The assessment run's walk.
        evidence_scope_id: Its intent record, which lists the rows.
        plan_row: The plan version (``plan_id``, ``version``, ``payload``).
        backends: The runner backend bundle, passed to every child.
        session_id: The walk's tracing session.
        on_end: Called inside that same transaction (the parent stores its state there).

    Returns:
        The wait's counts.
    """
    with engine.connect() as conn:
        context = conn.execute(
            select(evidence_scope.c.context)
            .where(evidence_scope.c.evidence_scope_id == evidence_scope_id)
            .where(evidence_scope.c.task_id == task_id)
        ).scalar_one()
        ids = listed_assessment_ids(context)
        children = dispatched_children(
            conn, task_id=task_id, parent_id=parent_id, stage=OPTION_ASSESSMENTS_STAGE
        )
        queued = list(
            conn.execute(
                select(
                    option_assessment.c.option_assessment_id,
                    option.c.option_id,
                    option.c.name,
                    option.c.description,
                    option.c.design,
                )
                .select_from(
                    option_assessment.join(
                        option,
                        (option.c.option_id == option_assessment.c.option_id)
                        & (option.c.task_id == option_assessment.c.task_id),
                    )
                )
                .where(option_assessment.c.task_id == task_id)
                .where(option_assessment.c.option_assessment_id.in_(ids))
                .where(option_assessment.c.state == "queued")
            )
        )
    if children is None:
        order = {row_id: index for index, row_id in enumerate(ids)}
        queued.sort(key=lambda row: order[row.option_assessment_id])
        plan = unattended_plan(plan_row["payload"])

        children = _fan_out(
            engine,
            task_id=task_id,
            parent_id=parent_id,
            plan_row=plan_row,
            session_id=session_id,
            stage=OPTION_ASSESSMENTS_STAGE,
            requests=[_walk_request(row, plan=plan, plan_row=plan_row) for row in queued],
            backends=backends,
            log_event="assessment.fan_out",
        )
    now_limits = limits.current()
    left: list[Any] = []

    def end_rows(conn: Connection, _outcome: JoinOutcome) -> None:
        # A walk the wait's ceiling cut off, or one that never opened, leaves
        # its row on its way: it ends here. A child's own end, or its own time
        # limit, has already failed the rest.
        # Replaced, not added to: the transaction may run again.
        left[:] = list(
            conn.execute(
                select(
                    option_assessment.c.option_assessment_id,
                    option_assessment.c.capability_run_id,
                )
                .where(option_assessment.c.task_id == task_id)
                .where(option_assessment.c.option_assessment_id.in_(ids))
                .where(option_assessment.c.state.in_(UNFINISHED_STATES))
            )
        )
        fail_unfinished(
            conn,
            task_id=task_id,
            ids=[row.option_assessment_id for row in left if row.capability_run_id is not None],
            reason=(
                "Stopped: this option was still being assessed after "
                f"{round(now_limits.assess_wait_ceiling_s / 3600)} hours, the most the run waits."
            ),
        )
        fail_unfinished(
            conn,
            task_id=task_id,
            ids=[row.option_assessment_id for row in left if row.capability_run_id is None],
            reason="This option's assessment did not start.",
        )
        if on_end is not None:
            on_end(conn)

    joined = join_option_searches(
        engine,
        task_id=task_id,
        parent_id=parent_id,
        child_ids=children,
        stage=OPTION_ASSESSMENTS_STAGE,
        timeout=now_limits.assess_wait_ceiling_s,
        walk_timeout=now_limits.assess_walk_limit_s,
        on_walks_cut=lambda walks: _fail_rows_of_walks(
            engine,
            task_id=task_id,
            walk_ids=walks,
            reason=(
                "Stopped: this option was still being assessed "
                f"{round(now_limits.assess_walk_limit_s / 60)} minutes after it started, "
                "the most one option may take."
            ),
        ),
        on_end=end_rows,
    )
    log.info(
        "assessment.joined",
        task_id=str(task_id),
        capability_run_id=str(parent_id),
        options=len(ids),
        walks=joined.total,
        failed_at_wait=len(left),
    )
    return joined


def attach_walk(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    evidence_scope_id: uuid.UUID,
    scope_context: Mapping[str, Any],
) -> None:
    """Record an option walk and its intent record on its assessment row, as the walk opens.

    Called in the transaction that writes the walk's row, so the row's
    ``capability_run_id`` is set exactly when the walk exists. Does nothing
    for any other walk.

    Args:
        conn: The walk-opening transaction.
        task_id: The task.
        capability_run_id: The walk just opened.
        evidence_scope_id: Its intent record.
        scope_context: That record's context.
    """
    raw = scope_context.get(OPTION_ASSESSMENT_KEY)
    if raw is None:
        return
    conn.execute(
        option_assessment.update()
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_assessment_id == uuid.UUID(str(raw)))
        .values(capability_run_id=capability_run_id, evidence_scope_id=evidence_scope_id)
    )


def end_assessment_walk(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    scope_context: Mapping[str, Any],
    status: str,
    outcomes: Sequence[RunStepOutcome],
) -> None:
    """Fail the rows an assessment walk leaves unfinished, with a plain reason.

    An option walk fails its own row; the parent fails every row it listed
    that is still on its way (it ended before the wait, or raised). A row
    already ``assessed`` or ``failed`` is left as it is.

    Args:
        conn: The walk-finishing transaction.
        task_id: The task.
        scope_context: The walk's intent-record context.
        status: The walk's end status.
        outcomes: The walk's step outcomes, in order.
    """
    own = scope_context.get(OPTION_ASSESSMENT_KEY)
    if own is None:
        fail_unfinished(
            conn,
            task_id=task_id,
            ids=listed_assessment_ids(scope_context),
            reason="The assessment run ended before this option was assessed.",
        )
        return
    failed = next((step for step in reversed(outcomes) if step.status == "failed"), None)
    if failed is not None:
        reason = f"The {failed.component.replace('_', ' ')} step failed: {failed.reason}"
    elif status in ("succeeded", "degraded"):
        reason = "The option's walk ended before its page was written."
    else:
        reason = "The option's walk was stopped before it finished."
    fail_unfinished(conn, task_id=task_id, ids=[uuid.UUID(str(own))], reason=reason)
