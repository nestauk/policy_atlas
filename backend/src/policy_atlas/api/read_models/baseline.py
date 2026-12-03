"""The read model of ``GET /tasks/{id}/baseline``: the stored measures, drivers and powers."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Table, func, select
from sqlalchemy.engine import Connection

from policy_atlas.api.contract.baseline import (
    BaselineBasisOut,
    BaselineDriverOut,
    BaselineMeasureOut,
    BaselineOut,
    BaselinePowerOut,
    BaselineSearchGroupOut,
    MeasureEventIO,
)
from policy_atlas.api.contract.read_models import AssessmentSearchOut, ThemeSourceOut
from policy_atlas.api.read_models.repository import (
    _theme_sources_for_task_source_snapshots,
    _uuid_members,
)
from policy_atlas.core.schema import (
    baseline_driver,
    baseline_measure,
    baseline_power,
    capability_run,
    document_read,
    evidence_scope,
)
from policy_atlas.evidence_search.sourcing.search_loop import SEARCH_PLAN_KEY
from policy_atlas.options_scoping.baseline.measures import check_in_open
from policy_atlas.options_scoping.baseline.short_form import stored_baseline
from policy_atlas.options_scoping.reads.first_read import chosen_documents
from policy_atlas.options_scoping.reads.limits import BASELINE_READ_LIMIT


def baseline_out(conn: Connection, task_id: uuid.UUID) -> BaselineOut | None:
    """Read the task's latest baseline's measures, drivers, powers and search plan.

    Args:
        conn: Open connection. Read-only.
        task_id: The scoping task.

    Returns:
        The baseline's rows, or ``None`` (the route's 404) when the task has none.
    """
    baseline = stored_baseline(conn, task_id)
    if baseline is None:
        return None

    def rows(table: Table, *order: Any) -> list[Any]:
        return list(
            conn.execute(
                select(table)
                .where(table.c.task_id == task_id)
                .where(table.c.capability_run_id == baseline.walk_id)
                .order_by(*order)
            )
        )

    measures = rows(
        baseline_measure, baseline_measure.c.created_at, baseline_measure.c.baseline_measure_id
    )
    drivers = rows(baseline_driver, baseline_driver.c.position)
    powers = rows(baseline_power, baseline_power.c.position)
    every = {
        source
        for row in (*measures, *drivers, *powers)
        for source in _uuid_members(row.sources)
    }
    titles = _theme_sources_for_task_source_snapshots(conn, task_id, every)

    def sources(values: Any) -> list[ThemeSourceOut]:
        return [titles[source] for source in _uuid_members(values) if source in titles]

    # The first reads of the documents this baseline's scope chose: a retry walk
    # skips documents already read, so their reads keep an earlier walk's id.
    scope_id, scope_context = conn.execute(
        select(capability_run.c.evidence_scope_id, evidence_scope.c.context)
        .outerjoin(
            evidence_scope,
            evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id,
        )
        .where(capability_run.c.capability_run_id == baseline.walk_id)
    ).one()
    plan = (scope_context or {}).get(SEARCH_PLAN_KEY)
    chosen = chosen_documents(
        conn, task_id=task_id, scope_id=scope_id, limit=BASELINE_READ_LIMIT
    )
    latest = (
        select(document_read.c.content)
        .where(document_read.c.task_id == task_id)
        .where(document_read.c.purpose == "first_read")
        .where(document_read.c.task_source_snapshot_id.in_(chosen))
        .distinct(document_read.c.task_source_snapshot_id)
        .order_by(document_read.c.task_source_snapshot_id, document_read.c.created_at.desc())
        .subquery()
    )
    full = latest.c.content["text_kind"].astext == "full text"
    read, in_full = conn.execute(
        select(func.count(), func.count().filter(full)).select_from(latest)
    ).one()

    return BaselineOut(
        correctable=check_in_open(conn, task_id) is not None,
        basis=BaselineBasisOut(
            documents_read=read, in_full=in_full, abstract_only=read - in_full
        ),
        measures=[
            BaselineMeasureOut(
                measure_id=m.baseline_measure_id,
                name=m.name,
                what_it_does=m.what_it_does,
                responsible_body=m.responsible_body,
                applies_in=m.applies_in,
                tier=m.tier,
                state=m.state,
                events=[MeasureEventIO.model_validate(e) for e in m.events or []],
                newest_support=m.newest_support,
                sources=sources(m.sources),
                origin=m.origin,
                removed=m.removed,
                changed_from=m.changed_from,
            )
            for m in measures
        ],
        drivers=[
            BaselineDriverOut(
                driver_id=d.baseline_driver_id,
                name=d.name,
                evidence=d.evidence,
                size=d.size,
                measure_ids=_uuid_members(d.measures),
                sources=sources(d.sources),
            )
            for d in drivers
        ],
        powers=[
            BaselinePowerOut(
                power_id=p.baseline_power_id,
                level=p.level,
                body=p.body,
                powers=p.powers,
                sources=sources(p.sources),
            )
            for p in powers
        ],
        search_plan=[
            BaselineSearchGroupOut(
                covers=str(group.get("covers", "")),
                need=str(group.get("need", "")),
                searches=[
                    AssessmentSearchOut(source=str(q.get("source")), query=str(q.get("query")))
                    for q in group.get("queries", [])
                ],
            )
            for group in plan.get("groups", [])
        ]
        if isinstance(plan, dict)
        else None,
    )
