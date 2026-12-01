"""The ``option_search_plan`` step of an option's assessment (a stub for now).

What the real step will do: one call reads the option's design, the plan, the
longlist's status and the baseline's short form, and plans searches in six
lanes. The plan is stored on ``option_assessment.search_plan`` and on the
option walk's intent record (``search_plan``), where ``acquire`` runs it as
written (its directive carries ``planned_queries: true``).

Until it is built, the step moves the assessment to ``searching`` and stores a
marker plan with no query, so ``acquire`` searches nothing and the walk runs to
its end. It already proves the rerun seam: a plan stored by any generation of
the same option and design version is used again, not made again.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.schema import evidence_scope, option_assessment
from policy_atlas.evidence_search.sourcing.search_loop import SEARCH_PLAN_KEY
from policy_atlas.options_scoping.assess.store import (
    assessment_for_step,
    move_state,
    stored_for_option,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend

#: The marker plan the stub stores: no group, so no query.
STUB_SEARCH_PLAN: dict[str, Any] = {"prompt_version": "not_built", "groups": []}


def option_search_plan_scope(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Move the assessment to ``searching`` and store the option's search plan.

    A plan stored by an earlier generation is reused; otherwise the marker
    plan is made. Either way it is written on this row and on the walk's
    intent record.

    Args:
        conn: The step's connection; the plan commits with the step.
        task_id: The task.
        run_id: This component run.
        context: The option walk's intent record; it names the assessment row.
        backend: The reads model seam.
        connect: Opens one short committed transaction (the state move).

    Returns:
        ``queries`` (0), ``made`` (1 when this run made the plan, 0 when it
        reused one) and ``reason: not_built``.
    """
    del run_id, backend
    row = assessment_for_step(conn, task_id=task_id, context=context)
    move_state(
        connect, task_id=task_id, option_assessment_id=row.option_assessment_id, state="searching"
    )
    stored = stored_for_option(
        conn, task_id=task_id, option_id=row.option_id, design_version=row.design_version
    )
    plan = stored.search_plan if stored.search_plan is not None else STUB_SEARCH_PLAN
    conn.execute(
        option_assessment.update()
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_assessment_id == row.option_assessment_id)
        .values(search_plan=plan)
    )
    scope_context = conn.execute(
        select(evidence_scope.c.context)
        .where(evidence_scope.c.evidence_scope_id == context.scope_id)
        .where(evidence_scope.c.task_id == task_id)
    ).scalar_one()
    conn.execute(
        evidence_scope.update()
        .where(evidence_scope.c.evidence_scope_id == context.scope_id)
        .where(evidence_scope.c.task_id == task_id)
        .values(context={**scope_context, SEARCH_PLAN_KEY: plan})
    )
    return {"queries": 0, "made": int(stored.search_plan is None), "reason": "not_built"}
