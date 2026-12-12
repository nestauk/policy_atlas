"""The ``assess_options`` step: the count of the run's options, once every option walk has ended.

The option walks themselves are started and waited for by the runner, just
before this step (:mod:`policy_atlas.runtime.assessment`): a step sees one
connection and its backend, never the engine or a pool. This step reads the
states the walks left on the run's assessment rows. Any option that failed
makes the run ``degraded``.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from policy_atlas.core.schema import option_assessment
from policy_atlas.options_scoping.assess.store import listed_assessment_ids
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.runtime.step_io import StepIO


def assess_options_scope(
    io: StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
) -> dict[str, Any]:
    """Count the run's options by how they ended.

    Args:
        io: The step's database access.
        task_id: The task.
        run_id: This component run.
        context: The assessment run's intent record; it lists the rows.

    Returns:
        ``options``, ``assessed`` and ``failed``; ``degrades_walk`` when any
        option failed.
    """
    ids = listed_assessment_ids(context.context)
    with io.read() as conn:
        states = list(
            conn.execute(
                select(option_assessment.c.state)
                .where(option_assessment.c.task_id == task_id)
                .where(option_assessment.c.option_assessment_id.in_(ids))
            ).scalars()
        )
    assessed = sum(1 for state in states if state == "assessed")
    summary: dict[str, Any] = {
        "options": len(ids),
        "assessed": assessed,
        "failed": len(ids) - assessed,
    }
    if assessed < len(ids):
        summary["degrades_walk"] = True
    return summary
