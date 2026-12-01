"""The ``option_screen`` step of an option's assessment (a stub for now).

What the real step will do: Screens each document the option's search found against the
option, with the option's own screen prompt, and stores one screening row for each, so
``classify``, ``appraise`` and ``first_read`` read the documents that passed.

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


def option_screen_scope(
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
        ``relevant`` and ``reason: not_built``.
    """
    del run_id, backend
    assessment_for_step(conn, task_id=task_id, context=context)
    del connect
    return {"relevant": 0, "reason": "not_built"}
