"""The ``page_write`` step of an option's assessment (a stub for now).

What the real step will do: Writes the option's page from the six papers, the scheme
ledger and the chain, through the one writer pattern, and stores it as an artefact with
blocks (``option_assessment.artefact_id``), with its sections, headline, ratings and
basis on the row.

Until it is built, the step moves the assessment to ``writing`` and returns a zero count.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.engine import Connection

from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.options_scoping.assess.store import assessment_for_step, move_state
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend


def page_write_scope(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Move the option's assessment to ``writing``; the real step is not built yet.

    Args:
        conn: The step's connection; its writes commit with the step.
        task_id: The task.
        run_id: This component run.
        context: The option walk's intent record; it names the assessment row.
        backend: The reads model seam.
        connect: Opens one short committed transaction (the state move).

    Returns:
        ``section_count`` and ``reason: not_built``.
    """
    del run_id, backend
    row = assessment_for_step(conn, task_id=task_id, context=context)
    move_state(
        connect,
        task_id=task_id,
        option_assessment_id=row.option_assessment_id,
        state="writing",
    )
    return {"section_count": 0, "reason": "not_built"}
