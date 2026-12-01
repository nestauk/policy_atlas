"""The ``scoping_report`` step: the report over the assessed options (a stub for now).

What the real step will do: after every option walk has ended, one call on the
top model writes the report from the page and papers of every shortlisted
option with a finished assessment at its current design version and the whole
stored baseline, through the one writer pattern. It stores a ``scoping_report``
row (what it covers, the scope line, the comparison table, the artefact and its
sections). With fewer than two such options it writes none.

Until it is built, the step writes nothing.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.engine import Connection

from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend


def scoping_report_scope(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
) -> dict[str, Any]:
    """Write nothing: the report is not built yet.

    Args:
        conn: The step's connection.
        task_id: The task.
        run_id: This component run.
        context: The assessment run's intent record.
        backend: The reads model seam.

    Returns:
        ``{"written": 0, "reason": "not_built"}``.
    """
    del conn, task_id, run_id, context, backend
    return {"written": 0, "reason": "not_built"}
