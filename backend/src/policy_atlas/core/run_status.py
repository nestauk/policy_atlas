"""The statuses a run (a ``capability_run`` row, a "walk") can have, grouped once.

The table's check (``ck_capr_status`` in :mod:`policy_atlas.core.schema`) allows
exactly these values. A run is **active** while it waits or works, and has
**ended** otherwise; the two groups together are every status, and no status is
in both (a test checks this against the table's check). An ended run **has a
result** when it succeeded, fully or in part.
"""

from __future__ import annotations

from typing import Literal, get_args

#: A run's status.
RunStatus = Literal[
    "queued",
    "running",
    "paused",
    "succeeded",
    "degraded",
    "failed",
    "aborted",
    "interrupted",
]

#: The run waits for a worker, works, or waits for a person's answer.
ACTIVE: tuple[RunStatus, ...] = ("queued", "running", "paused")
#: The run is over; these are also the outcomes the ``RunsFinished`` metric counts.
ENDED: tuple[RunStatus, ...] = ("succeeded", "degraded", "failed", "aborted", "interrupted")
#: The run ended with a result (in full, or in part).
WITH_RESULT: tuple[RunStatus, ...] = ("succeeded", "degraded")
#: Every status.
ALL: tuple[RunStatus, ...] = get_args(RunStatus)


def sql_list(statuses: tuple[RunStatus, ...]) -> str:
    """The statuses as an SQL list for a written-out query, e.g. ``('queued', 'running')``.

    Args:
        statuses: One of the groups above.

    Returns:
        The parenthesised, quoted list.
    """
    return "(" + ", ".join(f"'{status}'" for status in statuses) + ")"
