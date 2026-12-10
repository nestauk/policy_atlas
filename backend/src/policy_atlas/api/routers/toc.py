"""The theory-of-change read routes (task 054, S14; C17).

Three reads under ``/api/v1/tasks/{task_id}/toc``, public-readable like the
Result and Sources tabs (the read grade or the narrow public leg, through
``_readable``): the graph with one evidence verdict per link, link states and
the narrative report; every judged document and case study; and one judgement's quote
in its passage. Verdicts and states are computed on read (C36, C19). A
readable task that is not a theory of change is a 404 ``toc_not_found``; an
unreadable one keeps the generic ``not_found``.
"""

from __future__ import annotations

import base64
import binascii
import contextvars
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Annotated, Any, Literal, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine, Row

from policy_atlas.api import model_jobs
from policy_atlas.api.analytics import capture_event
from policy_atlas.api.app import ApiConflict, ApiNotFound, ApiUnprocessable
from policy_atlas.api.auth import AuthenticatedUser
from policy_atlas.api.contract.check_ins import JobAcceptedOut
from policy_atlas.api.contract.read_models import ChunkContextOut
from policy_atlas.api.contract.toc import (
    CheckStatus,
    TocBoxCreate,
    TocBoxEvidenceOut,
    TocBoxOut,
    TocBoxPatch,
    TocCaseStudyOut,
    TocCheckIn,
    TocCheckOut,
    TocCountOut,
    TocCreatedOut,
    TocDecideIn,
    TocDocumentOut,
    TocEvidenceOut,
    TocEvidencePatch,
    TocFigureOut,
    TocGradeRuleOut,
    TocGraphOut,
    TocHistoryEntryOut,
    TocLinkCreate,
    TocLinkEvidenceOut,
    TocLinkOut,
    TocLinkPatch,
    TocLinksIn,
    TocMoveIn,
    TocPathwayOut,
    TocPositionOut,
    TocProblemsOut,
    TocProposalDecideIn,
    TocProposalEditOut,
    TocProposalOut,
    TocReportFindingOut,
    TocReportOut,
    TocResultCriteriaOut,
    TocRevisionOut,
    TocStudyIn,
    TocTheoryVerdictOut,
    TocUndoOut,
    TocUploadAcceptedOut,
    TocUploadIn,
    TocUploadItemOut,
    TocWeightsOut,
)
from policy_atlas.api.correction_scores import (
    EVIDENCE_ACTION_SCORE,
    Correction,
    Corrections,
    undone_corrections,
)
from policy_atlas.api.deps import (
    get_conn,
    get_current_user,
    get_engine,
    get_executor,
    get_job_executor,
    get_optional_user,
    get_process_id,
    get_runner_backends,
    get_settings,
    get_upload_store,
)
from policy_atlas.api.rated_outputs import evidence_version
from policy_atlas.api.read_models.repository import (
    _authorships,
    _clamped_quote_window,
    _url,
    _venue,
)
from policy_atlas.api.routers.access import accessible_task, readable_or_public_task
from policy_atlas.api.routers.runs import start_toc_check
from policy_atlas.api.run_queue import cancel_run
from policy_atlas.api.settings import Settings
from policy_atlas.api.toc_start import post_agent_message, queued_link_ids
from policy_atlas.core import events, tracing, uploads
from policy_atlas.core.schema import (
    capability_run,
    event_log,
    evidence_scope,
    source_appraisal_result,
    source_classification_result,
    source_snapshot,
    task_source_snapshot,
    task_upload,
    toc_box,
    toc_figure,
    toc_item_evidence,
    toc_link,
    toc_pathway_link,
)
from policy_atlas.core.uploads import UploadStore
from policy_atlas.runtime.capability_registry import THEORY_OF_CHANGE
from policy_atlas.runtime.option_search import TOC_ITEM_SEARCHES_STAGE
from policy_atlas.runtime.runner import RunnerBackends
from policy_atlas.runtime.toc_plan import (
    TOC_CHECK_MODE_KEY,
    TOC_LINKS_KEY,
    TOC_PURPOSE,
    TOC_REVIEW_FIRST_KEY,
    TOC_WALK_CHECK,
    TOC_WALK_KEY,
)
from policy_atlas.theory_of_change import edits, importing, proposals, store
from policy_atlas.theory_of_change.backend import StubTocBackend, TocBackend
from policy_atlas.theory_of_change.check.grade import quality, rule_text, weight
from policy_atlas.theory_of_change.check.shared import (
    Document,
    appraisals_for,
    counted_judgements,
    link_verdict_of,
    pending_judgements,
    row_judgement,
)
from policy_atlas.theory_of_change.check.summarise import row_case_score, top_case_studies
from policy_atlas.theory_of_change.graph import assumption_type, item_hash, link_state
from policy_atlas.theory_of_change.review import (
    REVIEW_STARTED,
    edits_since_review,
    latest_report,
    report_stale,
    reviewing,
    run_review,
)
from policy_atlas.theory_of_change.store import has_graph

router = APIRouter(prefix="/api/v1/tasks/{task_id}/toc", tags=["theory-of-change"])
log = structlog.get_logger()


def _readable_toc(conn: Connection, task_id: uuid.UUID, user: AuthenticatedUser | None) -> bool:
    """Admit a reader; returns whether they came through the public leg (D5: no names then)."""
    access = readable_or_public_task(
        conn, task_id=task_id, user_id=None if user is None else user.user_id
    )
    if access.row["capability"] != THEORY_OF_CHANGE:
        raise ApiNotFound("toc_not_found", "this task is not a theory of change")
    return bool(access.via_public)


def _latest_walk(conn: Connection, task_id: uuid.UUID) -> Row[Any] | None:
    return conn.execute(
        select(
            capability_run.c.capability_run_id, capability_run.c.status, evidence_scope.c.context
        )
        .select_from(
            capability_run.join(
                evidence_scope,
                (evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
                & (evidence_scope.c.task_id == capability_run.c.task_id),
            )
        )
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.parent_capability_run_id.is_(None))
        .where(evidence_scope.c.purpose == TOC_PURPOSE)
        .order_by(capability_run.c.started_at.desc())
        .limit(1)
    ).one_or_none()


def check_status(walk: Row[Any] | None) -> CheckStatus:
    """The theory's check status from its latest walk."""
    if walk is None:
        return "none"
    kind = (walk.context or {}).get(TOC_WALK_KEY)
    if walk.status in ("queued", "running", "paused"):
        return "checking" if kind == TOC_WALK_CHECK else "drafting"
    if walk.status in ("succeeded", "degraded"):
        if kind == TOC_WALK_CHECK:
            return "checked"
        # A draft that landed is followed at once by its check, unless it
        # is an uploaded theory waiting for the user's review.
        return "drafted" if (walk.context or {}).get(TOC_REVIEW_FIRST_KEY) else "checking"
    if walk.status == "aborted" and kind == TOC_WALK_CHECK:
        return "stopped"  # the user's Stop
    return "failed"


def _report(conn: Connection, task_id: uuid.UUID) -> TocReportOut | None:
    """The latest check walk's narrative report (C38), from its step payload."""
    report = latest_report(conn, task_id)
    if report is None:
        return None
    out = report_out(report)
    out.stale = report_stale(conn, task_id)
    return out


def report_out(report: dict[str, Any]) -> TocReportOut:
    """The stored report; a verdict from before ``toc_verdict_v2`` is left out, not a 500."""
    try:
        TocTheoryVerdictOut.model_validate(report.get("verdict"))
    except ValidationError:
        report = {**report, "verdict": None}
    return TocReportOut.model_validate(report)


def _links_left_out(conn: Connection, task_id: uuid.UUID) -> int:
    payload = conn.execute(
        select(event_log.c.payload)
        .where(event_log.c.task_id == task_id)
        .where(event_log.c.event_type == "run.started")
        .where(event_log.c.payload["component"].astext == TOC_ITEM_SEARCHES_STAGE)
        .order_by(event_log.c.sequence.desc())
        .limit(1)
    ).scalar_one_or_none()
    return int(payload.get("links_left_out") or 0) if isinstance(payload, dict) else 0


def _steps(conn: Connection, task_id: uuid.UUID) -> dict[str, list[tuple[int, uuid.UUID]]]:
    out: dict[str, list[tuple[int, uuid.UUID]]] = {}
    for row in conn.execute(
        select(
            toc_pathway_link.c.pathway_id, toc_pathway_link.c.position, toc_pathway_link.c.link_id
        )
        .where(toc_pathway_link.c.task_id == task_id)
        .order_by(toc_pathway_link.c.pathway_id, toc_pathway_link.c.position)
    ):
        out.setdefault(str(row.pathway_id), []).append((row.position, row.link_id))
    return out


def toc_graph_out(conn: Connection, task_id: uuid.UUID, *, public: bool = False) -> TocGraphOut:
    """Build the graph read for one theory-of-change task (``public``: no editor names)."""
    graph, rows = store.load_graph(conn, task_id)
    walk = _latest_walk(conn, task_id)
    status = check_status(walk)
    counted = counted_judgements(conn, task_id=task_id)
    pending = pending_judgements(conn, task_id=task_id)
    appraisals = appraisals_for(
        conn,
        task_id=task_id,
        evidence_rows=[r for group in [*counted.values(), *pending.values()] for r in group],
    )
    judged_hashes = {
        (str(row.link_id), row.item_hash)
        for row in conn.execute(
            select(toc_item_evidence.c.link_id, toc_item_evidence.c.item_hash)
            .where(toc_item_evidence.c.task_id == task_id)
            .distinct()
        )
    }
    names = (
        {}
        if public
        else edits.names_of(
            conn, {row.edited_by for row in [*rows.boxes.values(), *rows.links.values()]}
        )
    )
    # A check named on links is "checking" only those links; updating the
    # report checks none.
    walk_context = (walk.context or {}) if walk is not None else {}
    named = set(walk_context.get(TOC_LINKS_KEY) or [])
    report_only = walk_context.get(TOC_CHECK_MODE_KEY) == "report"
    links: list[TocLinkOut] = []
    for key, row in rows.links.items():
        link = graph.links[key]
        source, target = graph.boxes[link.source], graph.boxes[link.target]
        current = item_hash(link, source.text, target.text)
        verdict = link_verdict_of(counted.get(key, []), appraisals)
        links.append(
            TocLinkOut(
                link_id=row.link_id,
                code=row.code,
                source_box_id=row.source_box_id,
                target_box_id=row.target_box_id,
                sentence=row.sentence or "",
                title=row.title,
                if_text=row.if_text,
                for_text=row.for_text,
                then_text=row.then_text,
                because_text=row.because_text,
                conditions=list(row.conditions or []),
                assumption_type=assumption_type(source.layer, target.layer),
                critical=row.critical,
                origin=row.origin,
                revision=row.revision,
                state=link_state(
                    current_hash=current,
                    counted_hash=row.counted_hash,
                    kept_hash=row.kept_hash,
                    kept_by=row.kept_by,
                    checking=status == "checking"
                    and not report_only
                    and (not named or key in named)
                    and (key, current) not in judged_hashes,
                ),
                verdict=verdict.verdict,
                near_threshold=verdict.near_threshold,
                weights=TocWeightsOut(
                    total_weight=round(verdict.total_weight, 3),
                    mean_support=round(verdict.mean_support, 3),
                    refute_share=round(verdict.refute_share, 3),
                    n_documents=verdict.n_documents,
                ),
                evidence_sentence=row.evidence_sentence,
                evidence_cites=list(row.evidence_cites or []),
                evidence_version=evidence_version(row.evidence_sentence, row.counted_hash),
                edited_by=names.get(row.edited_by) if row.edited_by else None,
                edited_at=row.edited_at,
                pending_count=len(pending.get(key, [])),
                verdict_if_accepted=(
                    link_verdict_of([*counted.get(key, []), *pending[key]], appraisals).verdict
                    if pending.get(key)
                    else None
                ),
            )
        )
    steps = _steps(conn, task_id)
    pathways: list[TocPathwayOut] = []
    for key, row in rows.pathways.items():
        ordered = steps.get(key, [])
        positions = [position for position, _ in ordered]
        chain = [graph.links.get(str(link_id)) for _, link_id in ordered]
        broken = positions != list(range(len(positions))) or any(
            a is None or b is None or a.target != b.source
            for a, b in zip(chain, chain[1:], strict=False)
        )
        pathways.append(
            TocPathwayOut(
                pathway_id=row.pathway_id,
                kind=row.kind,
                status=row.status,
                label=row.label,
                reason=row.reason,
                origin=row.origin,
                link_ids=[link_id for _, link_id in ordered],
                broken=broken,
            )
        )
    return TocGraphOut(
        task_id=task_id,
        check_status=status,
        boxes=[
            TocBoxOut(
                box_id=row.box_id,
                layer=row.layer,
                code=row.code,
                text=row.text,
                dosage=row.dosage,
                result_criteria=TocResultCriteriaOut(
                    definition=(row.result_criteria or {}).get("definition"),
                    indicator=row.indicator,
                    timing=(row.result_criteria or {}).get("timing"),
                ),
                description=row.description,
                seen_in=row.seen_in,
                seen_in_cites=list(row.seen_in_cites or []),
                origin=row.origin,
                revision=row.revision,
                position=TocPositionOut(**row.position) if row.position else None,
                edited_by=names.get(row.edited_by) if row.edited_by else None,
                edited_at=row.edited_at,
            )
            for row in rows.boxes.values()
        ],
        links=links,
        pathways=pathways,
        context=[row.text for row in rows.band_items if row.band == "context"],
        supporting_activities=[row.text for row in rows.band_items if row.band == "supporting"],
        grade_rules=[TocGradeRuleOut(label=label, rule=rule) for label, rule in rule_text()],
        report=_report(conn, task_id),
        links_left_out=_links_left_out(conn, task_id),
    )


_SOURCE_TYPE: dict[str, Literal["policy", "web"]] = {"overton": "policy", "web": "web"}


def _source_type(metadata: dict[str, Any]) -> Literal["academic", "policy", "web"]:
    return _SOURCE_TYPE.get(str(metadata.get("backend")), "academic")


#: Least relevance of a document whose levels a box shows (fit review).
BOX_FIGURE_RELEVANCE = 2


def toc_evidence_out(
    conn: Connection, task_id: uuid.UUID, *, public: bool = False
) -> TocEvidenceOut:
    """Build the evidence read: every judged document per link, case studies per box.

    ``public``: the anonymous leg, which carries no person's name (D5).
    """
    _, rows = store.load_graph(conn, task_id)
    evidence = list(
        conn.execute(
            select(
                toc_item_evidence,
                source_snapshot.c.metadata,
                source_snapshot.c.source_locator,
                source_appraisal_result.c.quality_score,
                source_classification_result.c.primary_evidence_type,
            )
            .select_from(
                toc_item_evidence.join(
                    task_source_snapshot,
                    (
                        task_source_snapshot.c.task_source_snapshot_id
                        == toc_item_evidence.c.task_source_snapshot_id
                    )
                    & (task_source_snapshot.c.task_id == toc_item_evidence.c.task_id),
                )
                .join(
                    source_snapshot,
                    source_snapshot.c.source_snapshot_id
                    == task_source_snapshot.c.source_snapshot_id,
                )
                .join(
                    capability_run,
                    (capability_run.c.capability_run_id == toc_item_evidence.c.capability_run_id)
                    & (capability_run.c.task_id == toc_item_evidence.c.task_id),
                )
                .outerjoin(
                    source_appraisal_result,
                    (
                        source_appraisal_result.c.evidence_scope_id
                        == capability_run.c.evidence_scope_id
                    )
                    & (source_appraisal_result.c.task_id == toc_item_evidence.c.task_id)
                    & (
                        source_appraisal_result.c.task_source_snapshot_id
                        == toc_item_evidence.c.task_source_snapshot_id
                    ),
                )
                .outerjoin(
                    source_classification_result,
                    (
                        source_classification_result.c.evidence_scope_id
                        == capability_run.c.evidence_scope_id
                    )
                    & (source_classification_result.c.task_id == toc_item_evidence.c.task_id)
                    & (
                        source_classification_result.c.task_source_snapshot_id
                        == toc_item_evidence.c.task_source_snapshot_id
                    ),
                )
            )
            .where(toc_item_evidence.c.task_id == task_id)
            .order_by(toc_item_evidence.c.created_at, toc_item_evidence.c.evidence_id)
        )
    )
    appraisals = appraisals_for(conn, task_id=task_id, evidence_rows=evidence)
    names = edits.names_of(
        conn,
        set()
        if public
        else {
            uid
            for row in evidence
            for uid in (row.override_by, row.excluded_by, row.added_by)
            if uid is not None
        },
    )
    documents: dict[str, dict[uuid.UUID, TocDocumentOut]] = {key: {} for key in rows.links}
    case_studies: dict[str, list[tuple[TocCaseStudyOut, str, str | None, int, bool]]] = {
        key: [] for key in rows.boxes
    }
    indicators: dict[str, list[str]] = {key: [] for key in rows.boxes}
    # Each judged document's short citation, for its figures.
    cites: dict[uuid.UUID, dict[str, Any]] = {}
    # The current judgement of each (link, document), for its figures' quote in context.
    judgement_of: dict[tuple[str, uuid.UUID], uuid.UUID] = {}
    #: The counted judgement's relevance, for which box figures show.
    relevance_of: dict[tuple[str, uuid.UUID], int] = {}
    #: Judgements that count now: accepted and not removed; only their figures show.
    countable: set[tuple[str, uuid.UUID]] = set()
    for row in evidence:
        key = str(row.link_id)
        link_row = rows.links.get(key)
        if link_row is None:
            continue
        metadata = cast(dict[str, Any], row.metadata or {})
        title = str(metadata.get("title") or "")
        year_value = metadata.get("publication_year", metadata.get("year"))
        year = int(year_value) if isinstance(year_value, int) else None
        url = _url(metadata, row.source_locator)
        source_type = _source_type(metadata)
        cites[row.task_source_snapshot_id] = {
            "task_source_snapshot_id": row.task_source_snapshot_id,
            "source_title": title,
            "source_authors": [author.name for author in _authorships(metadata)],
            "source_year": year,
            "source_venue": _venue(metadata),
            "source_type": source_type,
            "evidence_type": row.primary_evidence_type,
            "url": url,
        }
        previous = row.item_hash != link_row.counted_hash
        if not previous:
            judgement_of[(key, row.task_source_snapshot_id)] = row.evidence_id
            if row.status == "counted" and row.excluded_at is None:
                countable.add((key, row.task_source_snapshot_id))
            effective = row_judgement(row)
            relevance_of[(key, row.task_source_snapshot_id)] = (
                effective.relevance
                if effective.support != "not_about"
                and row.status == "counted"
                and row.excluded_at is None
                else 0
            )
        appraisal = appraisals.get(str(row.task_source_snapshot_id))
        existing = documents[key].get(row.task_source_snapshot_id)
        # One entry per document: the counted judgement wins over an earlier wording's.
        if existing is None or (existing.previous_wording and not previous):
            effective = row_judgement(row)
            documents[key][row.task_source_snapshot_id] = TocDocumentOut(
                evidence_id=row.evidence_id,
                task_source_snapshot_id=row.task_source_snapshot_id,
                title=title,
                authors=[author.name for author in _authorships(metadata)],
                year=year,
                url=url,
                source_type=source_type,
                evidence_type=row.primary_evidence_type,
                appraisal_score=row.quality_score,
                support=cast(Any, effective.support),
                quote=row.quote,
                relevance=effective.relevance,
                relevance_reason=row.relevance_reason,
                quality=quality(appraisal, row.robust_model),
                weight=round(weight(appraisal, effective), 3),
                condition=row.condition,
                previous_wording=previous,
                judge_support=row.support,
                judge_relevance=row.relevance,
                scored_by=names.get(row.override_by) if row.override_by else None,
                removed_by=names.get(row.excluded_by) if row.excluded_by else None,
                added_by=names.get(row.added_by) if row.added_by else None,
                status=row.status,
                revision=row.revision,
            )
        box = str(row.case_box_id) if row.case_box_id is not None else None
        if box in case_studies and row.case_study is not None:
            case = row.case_study
            out = TocCaseStudyOut(
                evidence_id=row.evidence_id,
                task_source_snapshot_id=row.task_source_snapshot_id,
                programme=str(case.get("programme") or ""),
                place=case.get("place"),
                note=str(case.get("note") or ""),
                quote=str(case.get("quote") or ""),
                title=title,
                authors=[author.name for author in _authorships(metadata)],
                year=year,
                url=url,
                source_type=source_type,
            )
            case_studies[box].append(
                (out, out.programme, out.place, *row_case_score(row, appraisal))
            )
        if box in indicators and row.indicator and row.indicator not in indicators[box]:
            indicators[box].append(row.indicator)
    link_figures: dict[str, list[TocFigureOut]] = {key: [] for key in rows.links}
    box_figures: dict[str, list[TocFigureOut]] = {key: [] for key in rows.boxes}
    for figure in conn.execute(
        select(toc_figure)
        .where(toc_figure.c.task_id == task_id)
        .order_by(toc_figure.c.created_at, toc_figure.c.figure_id)
    ):
        key = str(figure.link_id)
        link_row = rows.links.get(key)
        cite = cites.get(figure.task_source_snapshot_id)
        # Only the link's current wording counts, as for its judgements.
        judgement = judgement_of.get((key, figure.task_source_snapshot_id))
        if (
            link_row is None
            or cite is None
            or judgement is None
            or figure.item_hash != link_row.counted_hash
            or (key, figure.task_source_snapshot_id) not in countable
        ):
            continue
        shown = TocFigureOut(
            **{
                name: getattr(figure, name)
                for name in TocFigureOut.model_fields
                if name not in cite and name in figure._mapping
            },
            evidence_id=judgement,
            **cite,
        )
        if figure.box == "link":
            link_figures[key].append(shown)
        elif relevance_of.get((key, figure.task_source_snapshot_id), 0) >= BOX_FIGURE_RELEVANCE:
            # A level of the link's source or target belongs to that box, when its
            # document applies here: a level from another country or setting misleads.
            end = str(link_row.source_box_id if figure.box == "source" else link_row.target_box_id)
            if end in box_figures:
                box_figures[end].append(shown)
    return TocEvidenceOut(
        links=[
            TocLinkEvidenceOut(
                link_id=uuid.UUID(key), documents=list(docs.values()), figures=link_figures[key]
            )
            for key, docs in documents.items()
        ],
        boxes=[
            TocBoxEvidenceOut(
                box_id=uuid.UUID(key),
                case_studies=top_case_studies(case_studies[key]),
                indicators=indicators[key],
                figures=box_figures[key],
            )
            for key in rows.boxes
        ],
    )


@router.get("", response_model=TocGraphOut)
def get_toc(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> TocGraphOut:
    """Return the theory: boxes, links with their verdicts and states, pathways, summary."""
    public = _readable_toc(conn, task_id, user)
    out = toc_graph_out(conn, task_id, public=public)
    out.can_edit = user is not None and _can_edit(conn, task_id, user.user_id)
    if out.can_edit:
        out.edits_since_review = len(edits_since_review(conn, task_id))
        out.queued_link_ids = [uuid.UUID(key) for key in queued_link_ids(conn, task_id)]
        out.reviewing = reviewing(conn, task_id)
    return out


def _can_edit(conn: Connection, task_id: uuid.UUID, user_id: str) -> bool:
    """Whether the caller holds the write grade (C50); never raises."""
    try:
        accessible_task(conn, task_id=task_id, user_id=user_id, write=True)
    except HTTPException:
        return False
    return True


@router.get("/evidence", response_model=TocEvidenceOut)
def get_toc_evidence(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> TocEvidenceOut:
    """Return every judged document per link and every case study per box."""
    public = _readable_toc(conn, task_id, user)
    return toc_evidence_out(conn, task_id, public=public)


def toc_evidence_context_out(
    conn: Connection, task_id: uuid.UUID, evidence_id: uuid.UUID, quote: str | None = None
) -> ChunkContextOut | None:
    """One judgement's verified quote, highlighted in the text the judge read.

    The judge read the document's title and abstract (``check.Document.text``),
    so the passage comes from the same text, through the window helper the
    report's citation sidebar uses.

    Args:
        conn: Open connection.
        task_id: The task; another task's judgement is not found.
        evidence_id: The ``toc_item_evidence`` row.
        quote: Another passage of the same document to highlight (a figure's or
            a case study's quote); the judgement's own quote when ``None``.

    Returns:
        The window, or ``None`` when the row is unknown, has no quote, or the
        quote is not found once in the text.
    """
    row = conn.execute(
        select(
            toc_item_evidence.c.task_source_snapshot_id,
            toc_item_evidence.c.quote,
            source_snapshot.c.source_snapshot_id,
            source_snapshot.c.metadata,
        )
        .select_from(
            toc_item_evidence.join(
                task_source_snapshot,
                (
                    task_source_snapshot.c.task_source_snapshot_id
                    == toc_item_evidence.c.task_source_snapshot_id
                )
                & (task_source_snapshot.c.task_id == toc_item_evidence.c.task_id),
            ).join(
                source_snapshot,
                source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
            )
        )
        .where(toc_item_evidence.c.task_id == task_id)
        .where(toc_item_evidence.c.evidence_id == evidence_id)
    ).one_or_none()
    if row is None:
        return None
    quote = quote or row.quote
    if not quote:
        return None
    metadata = cast(dict[str, Any], row.metadata or {})
    text = Document(
        tss_id=row.task_source_snapshot_id,
        title=str(metadata.get("title") or ""),
        year=None,
        abstract=str(metadata.get("abstract") or ""),
        evidence_type=None,
    ).text
    return _clamped_quote_window(conn, task_id, text, quote, None, row.source_snapshot_id)


@router.get("/evidence/{evidence_id}/context", response_model=ChunkContextOut)
def get_toc_evidence_context(
    task_id: uuid.UUID,
    evidence_id: uuid.UUID,
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    conn: Annotated[Connection, Depends(get_conn)],
    quote: Annotated[str | None, Query(max_length=2_000)] = None,
) -> ChunkContextOut:
    """Return one judgement's quote, or another passage of its document, in its passage."""
    _readable_toc(conn, task_id, user)
    result = toc_evidence_context_out(conn, task_id, evidence_id, quote)
    if result is None:
        raise HTTPException(status_code=404, detail="resource not found")
    return result


# --- Editing ---------------------------------------------------------


def _editable_toc(conn: Connection, task_id: uuid.UUID, user: AuthenticatedUser) -> None:
    """The write grade on a theory-of-change task (C50), or 403/404."""
    access = accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True)
    if access.row["capability"] != THEORY_OF_CHANGE:
        raise ApiNotFound("toc_not_found", "this task is not a theory of change")


def _known_links(conn: Connection, task_id: uuid.UUID, link_ids: list[uuid.UUID]) -> bool:
    """Whether every named connection is in this theory."""
    found = conn.execute(
        select(toc_link.c.link_id).where(
            toc_link.c.task_id == task_id, toc_link.c.link_id.in_(link_ids)
        )
    ).scalars()
    return set(found) == set(link_ids)


@dataclass(frozen=True)
class _CheckRunner:
    """What starting a check walk needs besides the engine."""

    settings: Settings


def _check_runner(
    settings: Annotated[Settings, Depends(get_settings)],
) -> _CheckRunner:
    return _CheckRunner(settings)


def _start_check(
    engine: Engine,
    runner: _CheckRunner,
    task_id: uuid.UUID,
    user_id: str,
    link_ids: list[uuid.UUID],
    *,
    mode: str,
    studies: dict[str, list[str]] | None = None,
) -> TocCheckOut:
    """Start a check walk (C40), or queue it behind the running walk."""
    walk_id = start_toc_check(
        engine,
        task_id=task_id,
        link_ids=link_ids,
        user_id=user_id,
        settings=runner.settings,
        mode=mode,
        studies=studies,
    )
    return TocCheckOut(capability_run_id=walk_id, queued=walk_id is None)


def _toc_backend(backends: RunnerBackends) -> TocBackend:
    """The configured theory-of-change model seam, or the stub."""
    return backends.toc if backends.toc is not None else StubTocBackend()


@router.post("/boxes", response_model=TocCreatedOut, status_code=201)
def create_toc_box(
    task_id: uuid.UUID,
    body: TocBoxCreate,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> TocCreatedOut:
    """Add a box the user wrote (C41)."""
    _editable_toc(conn, task_id, user)
    box_id = edits.create_box(
        conn,
        task_id=task_id,
        actor=user.user_id,
        layer=body.layer,
        text=body.text,
        position=body.position.model_dump() if body.position else None,
    )
    return TocCreatedOut(id=box_id)


@router.patch("/boxes/{box_id}", response_model=TocRevisionOut)
def patch_toc_box(
    task_id: uuid.UUID,
    box_id: uuid.UUID,
    body: TocBoxPatch,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    conn: Annotated[Connection, Depends(get_conn)],
) -> TocRevisionOut:
    """Edit a box's text, layer, description or how we'd know it happened (C41)."""
    _editable_toc(conn, task_id, user)
    fields: dict[str, Any] = body.model_dump(
        exclude_unset=True, exclude={"expected_revision", "criteria"}
    )
    if body.criteria is not None:
        given = body.criteria.model_dump(exclude_unset=True)
        if "indicator" in given:
            fields["indicator"] = given.pop("indicator")
        if given:
            current = conn.execute(
                select(toc_box.c.result_criteria).where(
                    toc_box.c.box_id == box_id, toc_box.c.task_id == task_id
                )
            ).scalar_one_or_none()
            fields["result_criteria"] = {**(current or {}), **given}
    edits.edit_box(
        conn,
        task_id=task_id,
        actor=user.user_id,
        box_id=box_id,
        expected_revision=body.expected_revision,
        fields=fields,
    )
    corrections.append(Correction("toc_draft_edit", box_id, "toc_box"))
    return TocRevisionOut(revision=body.expected_revision + 1)


@router.delete("/boxes/{box_id}", status_code=204)
def delete_toc_box(
    task_id: uuid.UUID,
    box_id: uuid.UUID,
    expected_revision: Annotated[int, Query()],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    conn: Annotated[Connection, Depends(get_conn)],
) -> None:
    """Delete a box and its links; Undo restores them with their evidence (C41)."""
    _editable_toc(conn, task_id, user)
    # The box's links are deleted with it.
    link_ids = conn.execute(
        select(toc_link.c.link_id).where(
            toc_link.c.task_id == task_id,
            (toc_link.c.source_box_id == box_id) | (toc_link.c.target_box_id == box_id),
        )
    ).scalars()
    corrections.append(Correction("toc_draft_edit", box_id, "toc_box"))
    corrections.extend(Correction("toc_draft_edit", link_id, "toc_link") for link_id in link_ids)
    edits.delete_box(
        conn,
        task_id=task_id,
        actor=user.user_id,
        box_id=box_id,
        expected_revision=expected_revision,
    )


@router.patch("/boxes/{box_id}/position", response_model=TocRevisionOut)
def move_toc_box(
    task_id: uuid.UUID,
    box_id: uuid.UUID,
    body: TocMoveIn,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> TocRevisionOut:
    """Save where the user dropped a box (C47)."""
    _editable_toc(conn, task_id, user)
    revision = edits.move_box(
        conn,
        task_id=task_id,
        actor=user.user_id,
        box_id=box_id,
        expected_revision=body.expected_revision,
        position={"x": body.x, "y": body.y},
    )
    return TocRevisionOut(revision=revision)


@router.post("/layout/reset", status_code=204)
def reset_toc_layout(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> None:
    """Return every moved box to the computed layout (C47)."""
    _editable_toc(conn, task_id, user)
    edits.reset_layout(conn, task_id=task_id, actor=user.user_id)


@router.post("/links", response_model=TocCreatedOut, status_code=201)
def create_toc_link(
    task_id: uuid.UUID,
    body: TocLinkCreate,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> TocCreatedOut:
    """Connect two boxes (C41). The sentence starts from the box texts."""
    _editable_toc(conn, task_id, user)
    link_id = edits.create_link(
        conn,
        task_id=task_id,
        actor=user.user_id,
        source_box_id=body.source_box_id,
        target_box_id=body.target_box_id,
    )
    return TocCreatedOut(id=link_id)


@router.patch("/links/{link_id}", response_model=TocRevisionOut)
def patch_toc_link(
    task_id: uuid.UUID,
    link_id: uuid.UUID,
    body: TocLinkPatch,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    conn: Annotated[Connection, Depends(get_conn)],
) -> TocRevisionOut:
    """Edit a link's title, parts or conditions, or mark it critical (C41)."""
    _editable_toc(conn, task_id, user)
    actor = user.user_id
    if body.critical:
        edits.set_critical(
            conn,
            task_id=task_id,
            actor=actor,
            link_id=link_id,
            expected_revision=body.expected_revision,
        )
        return TocRevisionOut(revision=body.expected_revision + 1)
    edits.edit_link(
        conn,
        task_id=task_id,
        actor=actor,
        link_id=link_id,
        expected_revision=body.expected_revision,
        fields=body.model_dump(exclude_unset=True, exclude={"expected_revision", "critical"}),
    )
    corrections.append(Correction("toc_draft_edit", link_id, "toc_link"))
    return TocRevisionOut(revision=body.expected_revision + 1)


@router.delete("/links/{link_id}", status_code=204)
def delete_toc_link(
    task_id: uuid.UUID,
    link_id: uuid.UUID,
    expected_revision: Annotated[int, Query()],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    conn: Annotated[Connection, Depends(get_conn)],
) -> None:
    """Delete a link; Undo restores it with its evidence (C41)."""
    _editable_toc(conn, task_id, user)
    edits.delete_link(
        conn,
        task_id=task_id,
        actor=user.user_id,
        link_id=link_id,
        expected_revision=expected_revision,
    )
    corrections.append(Correction("toc_draft_edit", link_id, "toc_link"))


@router.get("/history", response_model=list[TocHistoryEntryOut])
def get_toc_history(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> list[TocHistoryEntryOut]:
    """Who changed what, newest first (C41). Editors only: it names people."""
    _editable_toc(conn, task_id, user)
    return [
        TocHistoryEntryOut(
            event_id=entry.event_id,
            at=entry.at,
            who=entry.who,
            what=entry.what,
            undoable=entry.undoable,
        )
        for entry in edits.history(conn, task_id)
    ]


@router.post("/events/{event_id}/undo", response_model=TocUndoOut)
def undo_toc_edit(
    task_id: uuid.UUID,
    event_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    conn: Annotated[Connection, Depends(get_conn)],
) -> TocUndoOut:
    """Put back the state before one edit; rows changed since are skipped and named (C10)."""
    _editable_toc(conn, task_id, user)
    skipped = edits.undo(
        conn,
        task_id=task_id,
        actor=user.user_id,
        event_id=event_id,
    )
    corrections.extend(undone_corrections(conn, task_id, event_id))
    return TocUndoOut(skipped=skipped)


@router.post("/check", response_model=TocCheckOut, status_code=202)
def start_toc_link_check(
    task_id: uuid.UUID,
    body: TocCheckIn,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    runner: Annotated[_CheckRunner, Depends(_check_runner)],
) -> TocCheckOut:
    """Check named links only (C40): search, pick, judge, figures, summarise."""
    with engine.begin() as conn:
        _editable_toc(conn, task_id, user)
        known = _known_links(conn, task_id, body.link_ids)
    if not known:
        raise ApiNotFound("toc_not_found", "a named connection is not in this theory")
    return _start_check(engine, runner, task_id, user.user_id, body.link_ids, mode=body.mode)


@router.patch("/evidence/{evidence_id}", response_model=TocRevisionOut)
def patch_toc_evidence(
    task_id: uuid.UUID,
    evidence_id: uuid.UUID,
    body: TocEvidencePatch,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    conn: Annotated[Connection, Depends(get_conn)],
) -> TocRevisionOut:
    """Remove a document from its link, restore it, or set or clear the user's scores (C42)."""
    _editable_toc(conn, task_id, user)
    edits.edit_evidence(
        conn,
        task_id=task_id,
        actor=user.user_id,
        evidence_id=evidence_id,
        expected_revision=body.expected_revision,
        action=body.action,
        support=body.support,
        relevance=body.relevance,
    )
    corrections.append(Correction(EVIDENCE_ACTION_SCORE[body.action], evidence_id))
    return TocRevisionOut(revision=body.expected_revision + 1)


@router.post("/links/keep", response_model=TocCountOut)
def keep_toc_evidence(
    task_id: uuid.UUID,
    body: TocLinksIn,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> TocCountOut:
    """Keep the evidence of edited links for their new wording (C43)."""
    _editable_toc(conn, task_id, user)
    return TocCountOut(
        count=edits.keep_evidence(conn, task_id=task_id, actor=user.user_id, link_ids=body.link_ids)
    )


#: A DOI anywhere in what the user pasted: bare, ``doi:``, or a doi.org address.
_DOI = re.compile(r"10\.\d{4,9}/[^\s\"<>]+", re.IGNORECASE)


@router.post("/links/{link_id}/studies", response_model=TocCheckOut, status_code=202)
def add_toc_study(
    task_id: uuid.UUID,
    link_id: uuid.UUID,
    body: TocStudyIn,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    runner: Annotated[_CheckRunner, Depends(_check_runner)],
) -> TocCheckOut:
    """Add a study to a link by its DOI (C42): Policy Atlas fetches, judges and adds it.

    A check named on the link runs with the DOI as its only search; the judge,
    figures, classify and appraise read it as any other document, and its
    judgement is marked as added by the user.
    """
    with engine.begin() as conn:
        _editable_toc(conn, task_id, user)
        known = _known_links(conn, task_id, [link_id])
    if not known:
        raise ApiNotFound("toc_not_found", "that connection is not in this theory")
    found = _DOI.search(body.identifier)
    if found is None:
        raise ApiUnprocessable(
            "toc_invalid",
            "Paste the study's DOI (for example 10.1016/j.appet.2016.02.017) or its doi.org "
            "address. Other web addresses will work once web search is built.",
        )
    doi = found.group(0).rstrip(".,;)").lower()
    return _start_check(
        engine,
        runner,
        task_id,
        user.user_id,
        [link_id],
        mode="add_study",
        studies={str(link_id): [doi]},
    )


@router.post("/links/{link_id}/decide", response_model=TocCountOut)
def decide_toc_pending(
    task_id: uuid.UUID,
    link_id: uuid.UUID,
    body: TocDecideIn,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    conn: Annotated[Connection, Depends(get_conn)],
) -> TocCountOut:
    """Accept or reject all the new evidence Find more evidence found on one link (C44)."""
    _editable_toc(conn, task_id, user)
    pending = conn.execute(
        select(toc_item_evidence.c.evidence_id).where(
            toc_item_evidence.c.task_id == task_id,
            toc_item_evidence.c.link_id == link_id,
            toc_item_evidence.c.status == "pending",
        )
    ).scalars()
    corrections.extend(Correction("toc_evidence_decision", evidence_id) for evidence_id in pending)
    return TocCountOut(
        count=edits.decide_pending(
            conn,
            task_id=task_id,
            actor=user.user_id,
            link_id=link_id,
            accept=body.accept,
        )
    )


@router.post("/uploads", response_model=TocUploadAcceptedOut, status_code=202)
def upload_toc_theory(
    task_id: uuid.UUID,
    body: TocUploadIn,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    backends: Annotated[RunnerBackends, Depends(get_runner_backends)],
    upload_store: Annotated[UploadStore, Depends(get_upload_store)],
    executor: Annotated[ThreadPoolExecutor, Depends(get_job_executor)],
    process_id: Annotated[uuid.UUID, Depends(get_process_id)],
) -> TocUploadAcceptedOut:
    """Store a user's own theory diagram and read it (increment 5, C8).

    The file is checked and stored first; then the route answers 202 with the
    read's job id and the upload's id, and the slow vision call runs after the
    answer, outside any transaction. Before the draft, the transcription is
    stored for the Task Agent's next plan. Once the theory is drafted, what the
    diagram adds waits as a suggestion, and the chat gets the message and its
    reply. The stream then carries ``toc.upload_read`` (with ``answered`` and
    the counts) or ``toc.upload_failed``.
    """
    with engine.begin() as conn:
        _editable_toc(conn, task_id, user)
    try:
        data = base64.b64decode(body.data_base64, validate=True)
    except binascii.Error as exc:
        raise ApiUnprocessable("upload_type", "The file could not be read.") from exc
    with engine.begin() as conn:
        try:
            saved = uploads.save(
                conn,
                upload_store,
                task_id=task_id,
                purpose="toc_theory",
                file_name=body.file_name,
                content_type=body.content_type,
                data=data,
                user_id=user.user_id,
            )
        except uploads.UploadRefused as exc:
            raise ApiUnprocessable(exc.code, str(exc)) from exc
    job_id = model_jobs.create(
        engine,
        task_id=task_id,
        kind="upload",
        caller=user.user_id,
        owner_process=process_id,
        subject_id=saved.upload_id,
    )
    backend = _toc_backend(backends)
    # The job runs on another thread: carry this request's context (analytics, logs) there.
    context = contextvars.copy_context()

    def read_upload() -> dict[str, Any]:
        try:
            with tracing.trace_scope(user_id=user.user_id):
                response = importing.transcribe(data, body.content_type, backend)
        except importing.NotATheory as exc:
            # Nothing lists an unread upload: drop its row and file rather than orphan them.
            with engine.begin() as conn:
                conn.execute(
                    task_upload.delete().where(task_upload.c.upload_id == saved.upload_id)
                )
            upload_store.delete(saved.object_key)
            raise ApiUnprocessable("upload_not_theory", str(exc)) from exc
        reply = None
        with engine.begin() as conn:
            stored = importing.store_import(
                conn,
                task_id=task_id,
                upload_id=saved.upload_id,
                file_name=saved.file_name,
                response=response,
            )
            if has_graph(conn, task_id):
                reply = importing.suggest_from_diagram(
                    conn, task_id=task_id, response=response, file_name=saved.file_name
                )
        if reply is not None:
            post_agent_message(
                engine, task_id=task_id, text=reply, user_message=body.message or ""
            )
        context.run(
            capture_event,
            request,
            "toc_theory_uploaded",
            properties={"answered": reply is not None},
        )
        return {"answered": reply is not None, "counts": stored["counts"]}

    model_jobs.submit(engine, executor, job_id, read_upload)
    return TocUploadAcceptedOut(job_id=job_id, upload_id=saved.upload_id)


@router.get("/uploads", response_model=list[TocUploadItemOut])
def list_toc_uploads(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> list[TocUploadItemOut]:
    """The task's uploaded diagrams that were read, oldest first, for the chat's pictures."""
    accessible_task(conn, task_id=task_id, user_id=user.user_id, write=False)
    rows = conn.execute(
        select(event_log.c.payload)
        .where(event_log.c.task_id == task_id, event_log.c.event_type == importing.IMPORT_EVENT)
        .order_by(event_log.c.sequence)
    ).scalars()
    return [
        TocUploadItemOut(upload_id=row["upload_id"], file_name=row["file_name"]) for row in rows
    ]


@router.get("/uploads/{upload_id}", response_class=Response)
def get_toc_upload(
    task_id: uuid.UUID,
    upload_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
    upload_store: Annotated[UploadStore, Depends(get_upload_store)],
) -> Response:
    """The uploaded original, to people who can read the task; never on the public leg (C8)."""
    accessible_task(conn, task_id=task_id, user_id=user.user_id, write=False)
    found = uploads.find(conn, task_id=task_id, upload_id=upload_id)
    if found is None:
        raise ApiNotFound("toc_not_found", "no such upload on this task")
    safe = "".join(ch for ch in found.file_name if ch.isalnum() or ch in "._- ") or "upload"
    return Response(
        content=upload_store.get(found.object_key),
        media_type=found.content_type,
        headers={
            "Content-Disposition": f'inline; filename="{safe}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=300",
        },
    )


@router.post("/check/full", response_model=TocCheckOut, status_code=202)
def start_full_toc_check(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    runner: Annotated[_CheckRunner, Depends(_check_runner)],
) -> TocCheckOut:
    """Check the whole theory: after the user reviewed an uploaded theory's draft (increment 5)."""
    with engine.begin() as conn:
        _editable_toc(conn, task_id, user)
        if not has_graph(conn, task_id):
            raise ApiConflict("toc_not_running", "there is no theory to check yet")
    return _start_check(engine, runner, task_id, user.user_id, [], mode="full")


@router.post("/check/stop", status_code=202)
def stop_toc_check(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
    engine: Annotated[Engine, Depends(get_engine)],
) -> dict[str, str]:
    """Stop the running check before its next step; what it finished stays (C48).

    The check's run is cancelled: the checks that waited behind it are dropped,
    and it ends ``aborted`` at its next step end, or at once from a join.
    """
    _editable_toc(conn, task_id, user)
    walk = _latest_walk(conn, task_id)
    if (
        walk is None
        or walk.status != "running"
        or (walk.context or {}).get(TOC_WALK_KEY) != TOC_WALK_CHECK
    ):
        raise ApiConflict("toc_not_running", "no check is running")
    cancel_run(
        engine, conn, task_id=task_id, run_id=walk.capability_run_id, actor=user.user_id
    )
    return {"status": "stopping"}


# --- Review, suggestions and the report -------------------------------------


@router.post("/review", status_code=202, response_model=JobAcceptedOut)
def start_toc_review(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    executor: Annotated[ThreadPoolExecutor, Depends(get_executor)],
    backends: Annotated[RunnerBackends, Depends(get_runner_backends)],
    process_id: Annotated[uuid.UUID, Depends(get_process_id)],
) -> JobAcceptedOut:
    """Review the theory after edits, off the request path; the Task Agent reports (C45).

    Answers 202 with the job's id. ``toc.review_changed`` frames tell the stream
    when the review starts and when it ends, whether it ended well or not.
    """
    with engine.begin() as conn:
        _editable_toc(conn, task_id, user)
        events.append(conn, task_id=task_id, run_id=None, event_type=REVIEW_STARTED, payload={})
    job_id = model_jobs.create(
        engine, task_id=task_id, kind="review", caller=user.user_id, owner_process=process_id
    )
    backend = _toc_backend(backends)

    def review() -> None:
        try:
            with tracing.trace_scope(user_id=user.user_id):
                run_review(engine, task_id=task_id, backend=backend)
        except Exception:
            log.exception("toc_review.failed", task_id=str(task_id))
            post_agent_message(
                engine, task_id=task_id, text="The review failed. Try Review the theory again."
            )
            raise

    model_jobs.submit(engine, executor, job_id, review)
    return JobAcceptedOut(job_id=job_id)


@router.get("/proposals", response_model=list[TocProposalOut])
def get_toc_proposals(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> list[TocProposalOut]:
    """The open suggestions, newest first (C45, C46)."""
    _editable_toc(conn, task_id, user)
    return [proposal_out(row) for row in proposals.open_proposals(conn, task_id)]


def proposal_out(row: Any) -> TocProposalOut:
    """One stored suggestion as the page reads it."""
    return TocProposalOut(
        proposal_id=row.proposal_id,
        source=row.source,
        summary=row.summary,
        created_at=row.created_at,
        edits=[
            TocProposalEditOut(
                index=i,
                op=str(op.get("op")),
                line=str(op.get("line") or proposals.describe(op)),
                reason=str(op.get("reason") or ""),
                status=op.get("status", "pending"),
                **{
                    name: op.get(name)
                    for name in (
                        "group",
                        "key",
                        "layer",
                        "text",
                        "source",
                        "dest",
                        "links",
                        "kind",
                        "label",
                    )
                },
            )
            for i, op in enumerate(row.edits)
        ],
        report_findings=[
            TocReportFindingOut(section=str(f.get("section")), why=str(f.get("why")))
            for f in row.report_findings
        ],
    )


@router.post("/proposals/{proposal_id}/decide", response_model=TocProblemsOut)
def decide_toc_proposal(
    task_id: uuid.UUID,
    proposal_id: uuid.UUID,
    body: TocProposalDecideIn,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    conn: Annotated[Connection, Depends(get_conn)],
) -> TocProblemsOut:
    """Accept or reject one suggested edit, or all; accepted edits apply as the user's (C45)."""
    _editable_toc(conn, task_id, user)
    decided = proposals.decide(
        conn,
        task_id=task_id,
        actor=user.user_id,
        proposal_id=proposal_id,
        index=body.index,
        accept=body.accept,
        group=body.group,
    )
    corrections.append(Correction("toc_proposal_decision", proposal_id))
    return TocProblemsOut(problems=decided.problems, new_link_ids=decided.new_link_ids)


@router.post("/proposals/{proposal_id}/dismiss", status_code=204)
def dismiss_toc_proposal(
    task_id: uuid.UUID,
    proposal_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> None:
    """Close a suggestion without acting on what is left of it."""
    _editable_toc(conn, task_id, user)
    proposals.close(conn, task_id=task_id, proposal_id=proposal_id)


@router.post("/report/update", response_model=TocCheckOut, status_code=202)
def update_toc_report(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    runner: Annotated[_CheckRunner, Depends(_check_runner)],
    proposal_id: Annotated[uuid.UUID | None, Query()] = None,
) -> TocCheckOut:
    """Rewrite the titles, sentences and the report for the theory as it is now (C45)."""
    with engine.begin() as conn:
        _editable_toc(conn, task_id, user)
        if proposal_id is not None:
            proposals.close(conn, task_id=task_id, proposal_id=proposal_id)
    return _start_check(engine, runner, task_id, user.user_id, [], mode="report")
