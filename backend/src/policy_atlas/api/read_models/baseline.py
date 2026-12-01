"""The read model of ``GET /tasks/{id}/baseline``: the stored measures, drivers and powers."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import Table, func, select
from sqlalchemy.engine import Connection

from policy_atlas.api.contract.baseline import (
    BaselineBasisOut,
    BaselineDriverOut,
    BaselineMeasureOut,
    BaselineOut,
    BaselinePowerOut,
    MeasureEventIO,
)
from policy_atlas.api.contract.read_models import ThemeSourceOut
from policy_atlas.api.read_models.repository import _theme_sources_for_task_source_snapshots
from policy_atlas.core.schema import (
    baseline_driver,
    baseline_measure,
    baseline_power,
    document_read,
)
from policy_atlas.options_scoping.baseline.measures import check_in_open
from policy_atlas.options_scoping.baseline.short_form import stored_baseline


def _ids(values: Iterable[object]) -> list[uuid.UUID]:
    out: list[uuid.UUID] = []
    for value in values:
        try:
            out.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    return out


def baseline_out(conn: Connection, task_id: uuid.UUID) -> BaselineOut | None:
    """Read the task's latest baseline's measures, drivers and powers.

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
        for source in _ids(row.sources)
    }
    titles = _theme_sources_for_task_source_snapshots(conn, task_id, every)

    def sources(values: Iterable[object]) -> list[ThemeSourceOut]:
        return [titles[source] for source in _ids(values) if source in titles]

    full = document_read.c.content["text_kind"].astext == "full text"
    read, in_full = conn.execute(
        select(func.count(), func.count().filter(full))
        .where(document_read.c.task_id == task_id)
        .where(document_read.c.capability_run_id == baseline.walk_id)
        .where(document_read.c.purpose == "first_read")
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
                measure_ids=_ids(d.measures),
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
    )
