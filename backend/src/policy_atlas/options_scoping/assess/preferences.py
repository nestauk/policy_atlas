"""The ``option_preferences`` step of an option's assessment (a stub for now).

What the real step will do: for each preference of the plan it records ``met``,
``not_met`` or ``unclear`` with its reason, from the page and the papers, and
stores them on ``option_assessment.preference_checks``. It is the option's last
step: the assessment is ``assessed`` when it ends.

Until it is built, the step marks the assessment ``assessed`` and checks nothing.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.engine import Connection

from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.options_scoping.assess.store import assessment_for_step, set_state
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend


def option_preferences_scope(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Mark the assessment ``assessed``, with the step's own commit.

    Args:
        conn: The step's connection; the state commits with the step.
        task_id: The task.
        run_id: This component run.
        context: The option walk's intent record; it names the assessment row.
        backend: The reads model seam.
        connect: Unused: the end state commits with the step, not before it.

    Returns:
        ``checked`` (0) and ``reason: not_built``.
    """
    del run_id, backend, connect
    row = assessment_for_step(conn, task_id=task_id, context=context)
    set_state(
        conn, task_id=task_id, option_assessment_id=row.option_assessment_id, state="assessed"
    )
    return {"checked": 0, "reason": "not_built"}
