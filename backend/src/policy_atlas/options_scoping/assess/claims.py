"""The ``option_claims`` step of an option's assessment (a stub for now).

What the real step will do: Builds the option's chain as Theory of change types from the
``happened`` paper, places each document against each claim, weighs each claim's balance
with ``link_verdict``, and stores the graph and placements on
``option_assessment.chain``.

Until it is built, the step checks that its walk names an assessment and returns a zero count.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.engine import Connection

from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.options_scoping.assess.store import assessment_for_step
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend


def option_claims_scope(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Check the walk names an assessment; the real step is not built yet.

    Args:
        conn: The step's connection; its writes commit with the step.
        task_id: The task.
        run_id: This component run.
        context: The option walk's intent record; it names the assessment row.
        backend: The reads model seam.
        connect: Opens one short committed transaction (the state move).

    Returns:
        ``claims`` and ``reason: not_built``.
    """
    del run_id, backend
    assessment_for_step(conn, task_id=task_id, context=context)
    del connect
    return {"claims": 0, "reason": "not_built"}
