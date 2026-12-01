"""The reads of one option's assessment and of the report over the assessed options.

An assessment's state, basis, chain, page and tables; the report's scope
line, comparison and sections, and whether it is out of date. The page and the
report are read in the shape ``GET /tasks/{task_id}/artefact`` returns, by the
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
    ReportComparisonRowOut,
    ReportCoverOut,
    ReportOptionOut,
    ScopingReportOut,
    TaskReportOut,
)
from policy_atlas.api.read_models.repository import artefact_from_spec
from policy_atlas.core.schema import option, source_snapshot, task_source_snapshot
from policy_atlas.options_scoping.assess.claims import placement_judgement
from policy_atlas.options_scoping.assess.report import (
    REPORT_MINIMUM,
    latest_report,
    out_of_date,
    report_scope,
)
from policy_atlas.options_scoping.assess.report_prompt import CURRENT_POLICY_ROW
from policy_atlas.theory_of_change.check.grade import DocAppraisal, weight

#: What the page's artefact read reports itself as.
OPTION_PAGE_TEMPLATE = "option_page"

#: What the report's artefact read reports itself as.
SCOPING_REPORT_TEMPLATE = "scoping_report"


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


def _weight(placement: dict[str, Any]) -> float:
    """A stored placement's weight, by Theory of change's rule over its stored appraisal."""
    return weight(DocAppraisal(**placement["appraisal"]), placement_judgement(placement))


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
                        {**p, "title": titles.get(p["document_id"]), "weight": _weight(p)}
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


def task_report_out(conn: Connection, *, task_id: uuid.UUID) -> TaskReportOut:
    """Read the task's latest report, or why it has none, as the report route returns it.

    Out of date is read here against the shortlist as it stands, never stored.
    With fewer than two assessed shortlisted options there is no report, even
    when one is stored.

    Args:
        conn: Open connection.
        task_id: The task.

    Returns:
        The report with its page in the artefact shape, or ``report: None``
        with the reason; and how many shortlisted options are still to assess.
    """
    scope = report_scope(conn, task_id)
    # Fewer than two assessed options means no report, a stored one included.
    if not scope.covered:
        return TaskReportOut(reason="none_assessed", to_assess=scope.to_assess)
    if len(scope.covered) < REPORT_MINIMUM:
        place = scope.covered[0][0]
        return TaskReportOut(
            reason="one_assessed",
            option=ReportOptionOut(option_id=place.option_id, name=place.name),
            to_assess=scope.to_assess,
        )
    row = latest_report(conn, task_id)
    if row is None:
        return TaskReportOut(reason="not_written", to_assess=scope.to_assess)
    covers = row.covers or []
    comparison = row.comparison or []
    ids = {uuid.UUID(str(item["option_id"])) for item in covers} | {
        uuid.UUID(item["option"]) for item in comparison if item["option"] != CURRENT_POLICY_ROW
    }
    names = {
        found.option_id: found.name
        for found in conn.execute(
            select(option.c.option_id, option.c.name)
            .where(option.c.task_id == task_id)
            .where(option.c.option_id.in_(list(ids)))
        )
    }
    sections = row.sections or []
    page = None
    if row.artefact_id is not None:
        page = artefact_from_spec(
            conn,
            task_id,
            {
                "artefact_id": row.artefact_id,
                "evidence_scope_id": None,
                "blocks": sections,
                "counts": {"template": SCOPING_REPORT_TEMPLATE},
                "characterisation_run_id": None,
                "grouping_run_id": None,
            },
        )
    rows = []
    for item in comparison:
        cells = {key: value for key, value in item.items() if key not in ("option", "next_step")}
        if item["option"] == CURRENT_POLICY_ROW:
            rows.append(ReportComparisonRowOut(current_policy=True, **cells))
        else:
            option_id = uuid.UUID(item["option"])
            rows.append(
                ReportComparisonRowOut(
                    option_id=option_id,
                    current_policy=False,
                    name=names.get(option_id),
                    next_step=item.get("next_step"),
                    **cells,
                )
            )
    return TaskReportOut(
        report=ScopingReportOut(
            report_id=row.scoping_report_id,
            generation=row.generation,
            created_at=row.created_at,
            scope_line=row.scope_line,
            covers=[
                ReportCoverOut(
                    option_id=uuid.UUID(str(item["option_id"])),
                    name=names.get(uuid.UUID(str(item["option_id"]))) or "",
                    design_version=int(item["design_version"]),
                )
                for item in covers
            ],
            out_of_date=out_of_date(covers, scope.shortlist),
            comparison=rows,
            page=page,
            sections=[PageSectionOut.model_validate(section) for section in sections],
        ),
        to_assess=scope.to_assess,
    )
