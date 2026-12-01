"""The ``first_read`` step as the chains run it: the built read, with the option's state.

A baseline walk's first read runs as built. An option walk's first read moves
the assessment to ``reading`` first and covers at most
:data:`~policy_atlas.options_scoping.assess.limits.OPTION_DOCUMENT_LIMIT`
documents.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.engine import Connection

from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.options_scoping.assess.limits import OPTION_DOCUMENT_LIMIT
from policy_atlas.options_scoping.assess.store import (
    OPTION_ASSESSMENT_KEY,
    assessment_for_step,
    move_state,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.first_read import first_read_scope
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend


def chain_first_read_scope(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Run the built first read; for an option walk, as ``reading`` and to its limit.

    Args:
        conn: The step's connection.
        task_id: The task.
        run_id: This component run.
        context: The walk's intent record.
        backend: The reads model seam.
        connect: Opens one short committed transaction (the state move).

    Returns:
        The built step's counts.
    """
    if OPTION_ASSESSMENT_KEY not in context.context:
        return first_read_scope(
            conn, task_id=task_id, run_id=run_id, context=context, backend=backend
        )
    row = assessment_for_step(conn, task_id=task_id, context=context)
    move_state(
        connect, task_id=task_id, option_assessment_id=row.option_assessment_id, state="reading"
    )
    return first_read_scope(
        conn,
        task_id=task_id,
        run_id=run_id,
        context=context,
        backend=backend,
        limit=OPTION_DOCUMENT_LIMIT,
    )
