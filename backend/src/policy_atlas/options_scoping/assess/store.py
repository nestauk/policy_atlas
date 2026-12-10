"""The assessment rows: how a step finds its row, moves its state and reads what is stored.

An option's own walk runs under an intent record whose context names its
assessment row (:data:`OPTION_ASSESSMENT_KEY`); every step of that walk finds
the row with :func:`assessment_for_step`. The parent walk's intent record
lists the rows it assesses (:data:`OPTION_ASSESSMENT_IDS_KEY`).

A rerun makes a new row (the next generation) and copies nothing forward.
Each step starts with :func:`stored_for_option`, which reads what every
generation of the same option and design version already stored, and makes
only what is missing.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.engine import Connection, Row

from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.schema import option, option_assessment, scoping_paper, task_plan
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.shortlist.shortlist_note import PLACE_STATES

#: The option walk's intent-record context key: its ``option_assessment_id``.
OPTION_ASSESSMENT_KEY = "option_assessment_id"

#: The parent walk's intent-record context key: the assessment rows it runs.
OPTION_ASSESSMENT_IDS_KEY = "option_assessment_ids"

#: The parent walk's intent-record context key: ``True`` on a walk that only
#: writes the report again, over the options already assessed.
REPORT_ONLY_KEY = "report_only"

#: The states of an assessment still on its way.
UNFINISHED_STATES: tuple[str, ...] = ("queued", "searching", "reading", "analysing", "writing")


def listed_assessment_ids(context: Mapping[str, Any]) -> list[uuid.UUID]:
    """Return the assessment rows a parent walk's intent-record context lists.

    Args:
        context: The parent walk's intent-record context.

    Returns:
        The ids under :data:`OPTION_ASSESSMENT_IDS_KEY`, in order.
    """
    return [uuid.UUID(str(value)) for value in context.get(OPTION_ASSESSMENT_IDS_KEY, [])]


def assessment_for_step(conn: Connection, *, task_id: uuid.UUID, context: ScopeContext) -> Row[Any]:
    """Return the assessment row an option walk's step works on.

    Args:
        conn: The step's connection.
        task_id: The task.
        context: The option walk's intent record.

    Returns:
        The ``option_assessment`` row the intent record names.

    Raises:
        ValueError: If the intent record names no assessment of this task.
    """
    raw = context.context.get(OPTION_ASSESSMENT_KEY)
    row = None
    if raw is not None:
        row = conn.execute(
            select(option_assessment)
            .where(option_assessment.c.task_id == task_id)
            .where(option_assessment.c.option_assessment_id == uuid.UUID(str(raw)))
        ).one_or_none()
    if row is None:
        raise ValueError("this walk's intent record names no assessment of the task")
    return row


def set_state(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    option_assessment_id: uuid.UUID,
    state: str,
    failure_reason: str | None = None,
) -> None:
    """Write an assessment's state on an open connection.

    Only a row still on its way moves: a row already ``assessed`` or
    ``failed`` (an option walk the parent's wait cut off, still finishing) is
    left as it is.

    Args:
        conn: Open connection; the write joins its transaction.
        task_id: The task.
        option_assessment_id: The row.
        state: One of the stored states.
        failure_reason: The plain-words reason, with ``failed``.
    """
    conn.execute(
        option_assessment.update()
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_assessment_id == option_assessment_id)
        .where(option_assessment.c.state.in_(UNFINISHED_STATES))
        .values(state=state, failure_reason=failure_reason, updated_at=datetime.now(UTC))
    )


def set_assessment(
    conn: Connection, *, task_id: uuid.UUID, option_assessment_id: uuid.UUID, **values: Any
) -> None:
    """Write columns of one assessment row on an open connection.

    Args:
        conn: Open connection; the write joins its transaction.
        task_id: The task.
        option_assessment_id: The row.
        **values: The columns and their values.
    """
    conn.execute(
        option_assessment.update()
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_assessment_id == option_assessment_id)
        .values(**values)
    )


def move_state(
    connect: ConnectFactory, *, task_id: uuid.UUID, option_assessment_id: uuid.UUID, state: str
) -> None:
    """Write an assessment's state in a transaction of its own, so it shows at once.

    A step moves the state as it starts, before its own work commits, so the
    read route shows what the option is doing while it does it.

    Args:
        connect: Opens one short committed transaction.
        task_id: The task.
        option_assessment_id: The row.
        state: One of the stored states.
    """
    with connect() as conn:
        set_state(conn, task_id=task_id, option_assessment_id=option_assessment_id, state=state)


#: Why a row is failed when the run assessing it stopped without ending it.
STOPPED_RUN_REASON = "The run that was assessing this option stopped before it finished."


def fail_unfinished(
    conn: Connection, *, task_id: uuid.UUID, ids: Iterable[uuid.UUID] | None, reason: str
) -> list[uuid.UUID]:
    """Mark every assessment still on its way ``failed``, with a reason.

    Args:
        conn: Open connection; the write joins its transaction.
        task_id: The task.
        ids: The rows to look at; ``None`` for every row of the task.
        reason: The plain-words reason stored on each.

    Returns:
        The rows this call failed.
    """
    statement = (
        option_assessment.update()
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.state.in_(UNFINISHED_STATES))
    )
    if ids is not None:
        statement = statement.where(option_assessment.c.option_assessment_id.in_(list(ids)))
    return list(
        conn.execute(
            statement.values(
                state="failed", failure_reason=reason, updated_at=datetime.now(UTC)
            ).returning(option_assessment.c.option_assessment_id)
        ).scalars()
    )


@dataclass(frozen=True)
class StoredForOption:
    """What earlier generations of one option at one design version stored.

    Each field is the newest stored value across every generation, or ``None``.

    Attributes:
        search_plan: The search plan.
        scheme_ledger: The scheme ledger.
        map: The thematic map.
        chain: The chain and its placements.
        artefact_id: The written page.
        papers: The newest ``scoping_paper`` row of each kind.
        documents: The screen's decision on each document (``basis.documents``),
            keyed by ``task_source_snapshot_id``, the newest of each.
    """

    search_plan: Any | None = None
    scheme_ledger: Any | None = None
    map: Any | None = None
    chain: Any | None = None
    artefact_id: uuid.UUID | None = None
    papers: dict[str, Row[Any]] = field(default_factory=dict)
    documents: dict[str, Any] = field(default_factory=dict)


def stored_for_option(
    conn: Connection, *, task_id: uuid.UUID, option_id: uuid.UUID, design_version: int
) -> StoredForOption:
    """Read what any generation of an option's assessment already stored.

    The seam every option step starts from: a rerun finds the earlier search
    plan, screen decisions, scheme ledger, map, papers, chain and page, and
    makes only what is missing. The documents and their first reads are the
    task's own rows and need no lookup here.

    Args:
        conn: Open connection.
        task_id: The task.
        option_id: The option.
        design_version: The design version assessed.

    Returns:
        The newest stored value of each kind.
    """
    rows = list(
        conn.execute(
            select(option_assessment)
            .where(option_assessment.c.task_id == task_id)
            .where(option_assessment.c.option_id == option_id)
            .where(option_assessment.c.design_version == design_version)
            .order_by(option_assessment.c.generation)
        )
    )

    def newest(column: str) -> Any | None:
        return next(
            (getattr(row, column) for row in reversed(rows) if getattr(row, column) is not None),
            None,
        )

    ids = [row.option_assessment_id for row in rows]
    papers: dict[str, Row[Any]] = {}
    if ids:
        for paper in conn.execute(
            select(scoping_paper)
            .where(scoping_paper.c.task_id == task_id)
            .where(scoping_paper.c.option_assessment_id.in_(ids))
            .order_by(scoping_paper.c.created_at)
        ):
            papers[paper.kind] = paper  # the newest of each kind wins
    documents: dict[str, Any] = {}
    for row in rows:
        documents.update((row.basis or {}).get("documents", {}))
    return StoredForOption(
        search_plan=newest("search_plan"),
        scheme_ledger=newest("scheme_ledger"),
        map=newest("map"),
        chain=newest("chain"),
        artefact_id=newest("artefact_id"),
        papers=papers,
        documents=documents,
    )


def shortlisted_options(conn: Connection, task_id: uuid.UUID) -> list[Any]:
    """Return the options that hold a place on the shortlist, in its order.

    The order the shortlist's places are listed in: the reader's own places,
    then Policy Atlas's picks, each by name.

    Args:
        conn: Open connection.
        task_id: The task.

    Returns:
        ``option_id``, ``name`` and ``design_version`` of each.
    """
    return list(
        conn.execute(
            select(option.c.option_id, option.c.name, option.c.design_version)
            .where(option.c.task_id == task_id)
            .where(option.c.merged_into_option_id.is_(None))
            .where(option.c.shortlist_state.in_(PLACE_STATES))
            .order_by(option.c.shortlist_state, option.c.name, option.c.option_id)
        )
    )


def shortlist_awaits_review(conn: Connection, task_id: uuid.UUID) -> bool:
    """Whether the shortlist waits for its owner, in one statement.

    True when an option holds a place on the shortlist, no assessment row
    exists, and the current plan is not unattended (an unattended plan moves
    on to its assessment by itself). The caller has already checked the
    task's kind, its longlist, its active walk and how its latest walk ended.

    Args:
        conn: Open connection.
        task_id: The task.

    Returns:
        Whether the shortlist waits for its owner.
    """
    holds_place = exists().where(
        option.c.task_id == task_id,
        option.c.merged_into_option_id.is_(None),
        option.c.shortlist_state.in_(PLACE_STATES),
    )
    assessed = exists().where(option_assessment.c.task_id == task_id)
    steering_mode = (
        select(task_plan.c.payload["steering_mode"].astext)
        .where(task_plan.c.task_id == task_id)
        .where(task_plan.c.status == "approved")
        .order_by(task_plan.c.version.desc())
        .limit(1)
        .scalar_subquery()
    )
    return bool(
        conn.execute(
            select(holds_place & ~assessed & steering_mode.is_distinct_from("unattended"))
        ).scalar()
    )


def latest_assessments(
    conn: Connection, *, task_id: uuid.UUID, design_versions: Mapping[uuid.UUID, int]
) -> dict[uuid.UUID, Row[Any]]:
    """Return each option's latest assessment: of its current design version, else of any.

    Args:
        conn: Open connection.
        task_id: The task.
        design_versions: Option id → its current design version.

    Returns:
        Option id → its latest ``option_assessment`` row; options with none
        are left out.
    """
    if not design_versions:
        return {}
    latest: dict[uuid.UUID, Row[Any]] = {}
    for row in conn.execute(
        select(option_assessment)
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_id.in_(list(design_versions)))
        .order_by(option_assessment.c.design_version, option_assessment.c.generation)
    ):
        held = latest.get(row.option_id)
        current = design_versions[row.option_id]
        # A later row wins unless it leaves the current design version for another.
        if held is None or row.design_version == current or held.design_version != current:
            latest[row.option_id] = row
    return latest
