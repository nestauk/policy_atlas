"""The ``first_read`` step as the chains run it: the built read, with the option's state.

A baseline walk's first read runs as built. An option walk's first read moves
the assessment to ``reading`` first, reads with the option and its mechanism as
its focus, covers at most
:data:`~policy_atlas.options_scoping.assess.limits.OPTION_DOCUMENT_LIMIT`
documents (best screen result first), and then counts the assessment's basis
again from the stored rows.
"""

from __future__ import annotations

import uuid
from typing import Any

import structlog
from sqlalchemy.engine import Connection

from policy_atlas.core.embeddings import ConnectFactory, scope_embeds
from policy_atlas.options_scoping.assess.inputs import (
    option_row,
    refresh_basis_counts,
    search_plan_parts,
)
from policy_atlas.options_scoping.assess.limits import OPTION_DOCUMENT_LIMIT
from policy_atlas.options_scoping.assess.store import (
    OPTION_ASSESSMENT_KEY,
    assessment_for_step,
    move_state,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.first_read import (
    CURRENT_SITUATION,
    LandedFirstReader,
    first_read_scope,
    start_landed_reader,
)
from policy_atlas.options_scoping.reads.limits import BASELINE_READ_LIMIT
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()


def option_focus(name: str, description: str, mechanism: str) -> str:
    """What an option walk's first read is for, as the first-read prompt's focus.

    Args:
        name: The option's name.
        description: The option's description.
        mechanism: Its mechanism sentence, from the search plan.

    Returns:
        The focus text.
    """
    return f"The assessment of one policy option: {name}. {description} Its mechanism: {mechanism}"


def _option_read(conn: Connection, *, task_id: uuid.UUID, context: ScopeContext) -> tuple[Any, str]:
    """An option walk's assessment row and its first-read focus."""
    row = assessment_for_step(conn, task_id=task_id, context=context)
    option = option_row(conn, task_id=task_id, option_id=row.option_id)
    mechanism, _ = search_plan_parts(row.search_plan)
    return row, option_focus(option.name, option.description, mechanism)


def landed_reader(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> LandedFirstReader | None:
    """Start the first read for a walk's full-text stage, as documents land.

    The walk's ``first_read`` step reads with the same limit and focus.

    Args:
        conn: The full-text stage's connection.
        task_id: The task.
        run_id: The full-text stage's run.
        context: The walk's intent record.
        backend: The reads model seam.
        connect: Opens one short committed transaction.

    Returns:
        The started reader, or ``None`` for a scope that embeds (Evidence
        search) or when the reader cannot start (the step then reads all).
    """
    if scope_embeds(context.context):
        return None
    try:
        limit, focus = BASELINE_READ_LIMIT, CURRENT_SITUATION
        if OPTION_ASSESSMENT_KEY in context.context:
            _, focus = _option_read(conn, task_id=task_id, context=context)
            limit = OPTION_DOCUMENT_LIMIT
        return start_landed_reader(
            conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id,
            backend=backend, connect=connect, limit=limit, focus=focus,
        )
    except Exception:  # noqa: BLE001 - the first_read step reads every document instead
        log.warning("first_read.landed_reader_not_started", exc_info=True)
        return None


@short_transactions
def chain_first_read_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Run the built first read; for an option walk, as ``reading`` and to its limit.

    Args:
        target: The step's database access (or one open connection).
        task_id: The task.
        run_id: This component run.
        context: The walk's intent record.
        backend: The reads model seam.
        connect: Opens one short committed transaction (the state move, and
            each read with its card).

    Returns:
        The built step's counts.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    if OPTION_ASSESSMENT_KEY not in context.context:
        return first_read_scope(
            io, task_id=task_id, run_id=run_id, context=context, backend=backend, connect=connect
        )
    with io.read() as conn:
        row, focus = _option_read(conn, task_id=task_id, context=context)
    move_state(
        connect, task_id=task_id, option_assessment_id=row.option_assessment_id, state="reading"
    )
    summary = first_read_scope(
        io,
        task_id=task_id,
        run_id=run_id,
        context=context,
        backend=backend,
        limit=OPTION_DOCUMENT_LIMIT,
        focus=focus,
        connect=connect,
    )
    def refresh(conn: Connection) -> None:
        refresh_basis_counts(
            conn,
            task_id=task_id,
            option_assessment_id=row.option_assessment_id,
            scope_id=context.scope_id,
        )

    # The basis counts commit with the step's end.
    io.at_end(refresh)
    return summary
