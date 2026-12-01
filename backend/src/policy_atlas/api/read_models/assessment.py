"""The read of one option's assessment: its state, basis, chain, page and tables.

The page is read in the shape ``GET /tasks/{task_id}/artefact`` returns, by the
same function (:func:`~policy_atlas.api.read_models.repository.artefact_from_spec`),
from the section specs stored on the assessment row.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Connection, Row

from policy_atlas.api.contract.read_models import (
    AssessmentBasisOut,
    AssessmentLaneOut,
    AssessmentSearchOut,
    OptionAssessmentOut,
    OptionChainOut,
    PageSectionOut,
)
from policy_atlas.api.read_models.repository import artefact_from_spec
from policy_atlas.core.schema import source_snapshot, task_source_snapshot

#: What the page's artefact read reports itself as.
OPTION_PAGE_TEMPLATE = "option_page"


def _basis(row: Row[Any]) -> AssessmentBasisOut | None:
    if row.basis is None and row.search_plan is None:
        return None
    counts = {
        key: value
        for key, value in (row.basis or {}).items()
        if key in AssessmentBasisOut.model_fields and isinstance(value, int)
    }
    lanes = [
        AssessmentLaneOut(
            lane=str(lane.get("lane")),
            searches=[
                AssessmentSearchOut(
                    source=str(search.get("search", {}).get("source")),
                    query=str(search.get("search", {}).get("query")),
                    why=search.get("why"),
                )
                for search in lane.get("searches", [])
            ],
        )
        for lane in (row.search_plan or {}).get("lanes", [])
    ]
    return AssessmentBasisOut(**counts, lanes=lanes)


def _titles(conn: Connection, task_id: uuid.UUID, ids: set[str]) -> dict[str, str | None]:
    if not ids:
        return {}
    return {
        str(row.task_source_snapshot_id): (row.metadata or {}).get("title")
        for row in conn.execute(
            select(task_source_snapshot.c.task_source_snapshot_id, source_snapshot.c.metadata)
            .join(
                source_snapshot,
                source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
            )
            .where(task_source_snapshot.c.task_id == task_id)
            .where(task_source_snapshot.c.task_source_snapshot_id.in_([uuid.UUID(i) for i in ids]))
        )
    }


def _chain(conn: Connection, task_id: uuid.UUID, chain: Any) -> OptionChainOut | None:
    if not chain:
        return None
    links = chain.get("links", [])
    titles = _titles(
        conn, task_id, {p["document_id"] for link in links for p in link.get("placements", [])}
    )
    return OptionChainOut.model_validate(
        {
            "boxes": chain.get("boxes", []),
            "steps": [
                {
                    **link,
                    "critical": link["key"] == chain.get("critical_link"),
                    "placements": [
                        {**p, "title": titles.get(p["document_id"])}
                        for p in link.get("placements", [])
                    ],
                }
                for link in links
            ],
            "leap": chain.get("critical_link"),
            "leap_why": chain.get("leap_why"),
            "form_problems": chain.get("form_problems", []),
        }
    )


def option_assessment_out(
    conn: Connection, *, task_id: uuid.UUID, row: Row[Any], current: bool
) -> OptionAssessmentOut:
    """Read one assessment row as the assessment route returns it.

    Args:
        conn: Open connection.
        task_id: The task.
        row: The ``option_assessment`` row.
        current: Whether it is of the option's current design version.

    Returns:
        The assessment, with its page in the artefact shape once it is written.
    """
    sections = row.sections or []
    page = None
    if row.artefact_id is not None:
        page = artefact_from_spec(
            conn,
            task_id,
            {
                "artefact_id": row.artefact_id,
                "evidence_scope_id": row.evidence_scope_id,
                "blocks": sections,
                "counts": {"template": OPTION_PAGE_TEMPLATE},
                "characterisation_run_id": None,
                "grouping_run_id": None,
            },
        )
    tables = {section["key"]: section.get("table", []) for section in sections}
    return OptionAssessmentOut(
        option_assessment_id=row.option_assessment_id,
        option_id=row.option_id,
        state=row.state,
        failure_reason=row.failure_reason,
        generation=row.generation,
        design_version=row.design_version,
        current=current,
        headline=row.headline,
        ratings=row.ratings,
        basis=_basis(row),
        chain=_chain(conn, task_id, row.chain),
        preference_checks=row.preference_checks or [],
        artefact_id=row.artefact_id,
        page=page,
        sections=[PageSectionOut.model_validate(section) for section in sections],
        schemes=tables.get("tried", []),
        conditions=tables.get("here", []),
        takes=tables.get("takes", []),
    )
