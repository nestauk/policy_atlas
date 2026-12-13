"""In-app feedback routes: submit a record, list the caller's records, retract one.

One ``POST`` takes every feedback kind. Each kind is behind the feature flag of
its element: with the flag off the request is a 404, so the API surface is the
same as before the element.

Order of work for a submit. The Postgres row commits first, because Postgres
is the system of record. The Langfuse score is written after the commit. A
failure of the mirror is logged and does not fail the request.

The three-week follow-up (``use_outcome``) has two more routes: the read of
the caller's due follow-up on one task, and the mark that one was shown. The rule for
"due" is in :mod:`policy_atlas.api.follow_up`.

A problem report is also emailed after the response: one copy to the team
inbox, and one to the user when they asked for it. A failed email is logged
and the stored report is not changed.
"""

from __future__ import annotations

import html
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Annotated, Any, NamedTuple, get_args

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from langfuse import Langfuse
from sqlalchemy import or_, select, true
from sqlalchemy.engine import Connection, Engine, RowMapping
from sqlalchemy.exc import IntegrityError

from policy_atlas.api import model_jobs
from policy_atlas.api.analytics import capture_event
from policy_atlas.api.auth import AuthenticatedUser
from policy_atlas.api.contract.feedback import (
    AssessmentRatingReason,
    ChatAnswerRatingReason,
    CitationFlagIn,
    ClaimFlagIn,
    ClaimRatingReason,
    FeedbackIn,
    FeedbackKind,
    FeedbackListOut,
    FeedbackOut,
    FindingRatingReason,
    FollowUpListOut,
    FollowUpOut,
    FollowUpShownIn,
    MissingPaperIn,
    MissingPaperResolutionOut,
    ProblemReportIn,
    RatingIn,
    ScopingChangeReason,
    ScreeningOverrideIn,
    SectionRatingReason,
    SourceRatingReason,
    StrengthFlagIn,
    TocChangeReason,
    TocLinkRatingReason,
    UseIntentChangeReason,
    UseIntentIn,
    UseOutcomeIn,
    WhyNotOnlyReason,
)
from policy_atlas.api.deps import (
    get_current_user,
    get_engine,
    get_job_executor,
    get_langfuse_client,
    get_optional_mail_settings,
    get_optional_mailer,
    get_paper_lookup,
    get_process_id,
    get_settings,
)
from policy_atlas.api.follow_up import (
    active_record_id,
    follow_up,
    is_due,
    latest_output,
    mark_shown,
    toc_report_walk,
)
from policy_atlas.api.identity import provision_user
from policy_atlas.api.missing_paper import RECORD_COMPONENT, PaperLookup, resolve_and_store
from policy_atlas.api.rated_outputs import (
    Rated,
    rated_assessment,
    rated_chat_answer,
    rated_finding,
    rated_section,
    rated_toc_link,
    rated_toc_section,
)
from policy_atlas.api.read_models.repository import _effective_screens
from policy_atlas.api.routers.access import NOT_FOUND_DETAIL, accessible_task
from policy_atlas.api.run_queue import run_end_facts
from policy_atlas.api.settings import Settings
from policy_atlas.core import tracing
from policy_atlas.core.feedback import (
    record_feedback,
    retract_feedback,
    route_problem_report,
)
from policy_atlas.core.schema import (
    annotation,
    app_user,
    artefact,
    block,
    capability_run,
    citation,
    feedback_event,
    missing_paper_resolution,
    scoping_report,
    source_snapshot,
    task_source_snapshot,
)
from policy_atlas.evidence_search.assess.appraise import appraisal_label
from policy_atlas.ops.mail import Mailer, MailSettings, failure_code
from policy_atlas.options_scoping.labels import labels_for_snapshots
from policy_atlas.runtime.capability_registry import (
    EVIDENCE_SEARCH,
    OPTIONS_SCOPING,
    THEORY_OF_CHANGE,
)

log = structlog.get_logger(__name__)

router = APIRouter(
    prefix="/api/v1/feedback",
    tags=["feedback"],
    dependencies=[Depends(get_current_user)],
)

#: The feature flag (``settings.FEEDBACK_ELEMENTS``) that each kind is behind.
ELEMENT_OF_KIND: dict[str, str] = {
    "citation_flag": "citation_flag",
    "problem_report": "problem_report",
    "missing_paper": "missing_paper",
    "screening_override": "missing_paper",
    "use_intent": "use_intent",
    "claim_flag": "claim_flag",
    "use_outcome": "use_follow_up",
    # ponytail: the strength flag is in the same table of sources as the
    # citation flag, so it is behind that element. Give it its own element if
    # one must ship without the other.
    "strength_flag": "citation_flag",
}


class _UseIntentRules(NamedTuple):
    """What the use-intent question is on a task of one capability.

    Attributes:
        element: The feature flag of the question for this capability.
        surface: The one surface that asks it.
        reasons: The permitted "What would need to change?" codes.
        component: The pipeline step that wrote the output. The answer joins
            to this step's trace.
    """

    element: str
    surface: str
    reasons: frozenset[str]
    component: str


#: The use-intent question of each capability. For this kind the feature flag
#: depends on the task, so the route reads the task before it checks the flag.
USE_INTENT_RULES: dict[str, _UseIntentRules] = {
    EVIDENCE_SEARCH: _UseIntentRules(
        "use_intent",
        "report_key_findings",
        frozenset(get_args(UseIntentChangeReason)),
        "synthesise",
    ),
    THEORY_OF_CHANGE: _UseIntentRules(
        "use_intent_toc", "toc_result", frozenset(get_args(TocChangeReason)), "toc_report"
    ),
    OPTIONS_SCOPING: _UseIntentRules(
        "use_intent_scoping",
        "scoping_report",
        frozenset(get_args(ScopingChangeReason)),
        "scoping_report",
    ),
}

#: The keys of a claim's annotation payload that hold the grounding judge's
#: verdict. A claim flag stores them, so that each flag is a labelled case
#: for the calibration of the judge.
JUDGE_VERDICT_KEYS = (
    "verdict",
    "weakly_grounded",
    "rationale",
    "judge_model",
    "judge_prompt_version",
)
#: How many characters of the record's id the subject of a problem report email has.
PROBLEM_EMAIL_ID_CHARS = 8
#: The HTML part of a problem report email: the escaped text, with its line breaks kept.
PROBLEM_EMAIL_HTML = '<pre style="font-family:inherit;white-space:pre-wrap;">{}</pre>'
#: The Langfuse score values of a citation flag (the brief, element A).
CITATION_FLAG_SCORE = {"useful": 1.0, "not_relevant": -1.0}
#: The Langfuse score values of a use-intent answer (the brief, element C).
#: "Not now" has no number: the SDK cannot write a score with a null value, so
#: it is the categorical score ``dismissed`` under the same name.
USE_INTENT_SCORE: dict[str, float | str] = {
    "as_is": 2.0,
    "with_edits": 1.0,
    "no": 0.0,
    "dismissed": "dismissed",
}
#: The Langfuse score values of a follow-up answer. "Not yet" and "Not now"
#: have no number, so each is a categorical score under the same name.
USE_OUTCOME_SCORE: dict[str, float | str] = {
    "as_is": 2.0,
    "with_edits": 1.0,
    "no": 0.0,
    "not_yet": "not_yet",
    "dismissed": "dismissed",
}
#: The follow-up answers that mean "Yes". Only these take "How did you use it?".
USE_OUTCOME_YES = frozenset({"as_is", "with_edits"})
#: The "Why not?" codes that every capability has, beside its change reasons.
WHY_NOT_ONLY = frozenset(get_args(WhyNotOnlyReason))
#: The Langfuse score value of a claim flag that has a note and no reason.
CLAIM_FLAG_NO_REASON = "reported"
#: The Langfuse score values of a rating (thumbs-up, thumbs-down).
RATING_SCORE = {"up": 1.0, "down": -1.0}
#: A submit that loses a race on the toggle index is tried once more.
SUBMIT_ATTEMPTS = 2
#: The pipeline step that removes documents at each screening stage.
SCREEN_COMPONENT = {1: "screen_abstract", 2: "screen_full"}
#: The Langfuse score value of a screening override.
SCREENING_OVERRIDE_SCORE = 1.0
#: The Langfuse score value of a strength flag: the user disagrees.
STRENGTH_FLAG_SCORE = -1.0


class _Prepared(NamedTuple):
    """What one kind adds to the envelope, and what its Langfuse score holds.

    Attributes:
        target_type: The type of artefact that the feedback is about.
        target_id: The id of that artefact, or ``None``.
        payload: The kind-specific fields to store.
        capability_run_id: The user-facing run, or ``None``.
        component: The pipeline step whose trace the record joins to, or
            ``None`` for the newest component run.
        score_value: The value of the mirrored score, or ``None`` when the
            score is written later (a missing paper, after its resolution).
        score_comment: Free text from the user for the score comment, if any.
        score_metadata: Fields for filters in Langfuse. No free text.
        trace_id: The trace, when the kind knows it without the trace join.
        observation_id: The step's observation in ``trace_id``, when known.
    """

    target_type: str
    target_id: str | None
    payload: dict[str, Any]
    capability_run_id: uuid.UUID | None
    component: str | None
    score_value: float | str | None
    score_comment: str | None
    score_metadata: dict[str, Any]
    trace_id: str | None = None
    observation_id: str | None = None


def _not_found() -> HTTPException:
    """Return the generic 404 that an unreadable or absent resource gets."""
    return HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)


def _require_element(settings: Settings, element: str) -> None:
    """Raise a 404 when a feedback element is off.

    Args:
        settings: The application settings.
        element: A name from ``settings.FEEDBACK_ELEMENTS``.

    Raises:
        HTTPException: 404 when the element's flag is off.
    """
    if element not in settings.feedback_elements:
        raise _not_found()


def _rating_element(target_type: str) -> str:
    """Return the feature flag of a rating of one type of output.

    Args:
        target_type: The type of output.

    Returns:
        The flag, or ``""`` (a flag that is never on) for a type of output
        that takes no rating.
    """
    rules = RATING_RULES.get(target_type)
    return rules.element if rules is not None else ""


def _require_record_element(
    conn: Connection, settings: Settings, feedback_event_id: uuid.UUID, user_id: str
) -> None:
    """Raise a 404 when the element of one of the caller's records is off.

    A use-intent record is behind the flag of its capability. Each capability
    asks the question on its own surface, so the surface names the flag. A
    rating is behind the flag of its type of output.

    Args:
        conn: Open database connection.
        settings: The application settings.
        feedback_event_id: The record.
        user_id: The caller.

    Raises:
        HTTPException: 404 when the caller has no record with this id, or
            when the flag of the record's kind is off.
    """
    row = conn.execute(
        select(
            feedback_event.c.kind, feedback_event.c.surface, feedback_event.c.target_type
        ).where(
            feedback_event.c.feedback_event_id == feedback_event_id,
            feedback_event.c.user_id == user_id,
        )
    ).first()
    if row is None:
        raise _not_found()
    if row.kind == "use_intent":
        element = next(
            (r.element for r in USE_INTENT_RULES.values() if r.surface == row.surface), ""
        )
    elif row.kind == "rating":
        element = _rating_element(row.target_type)
    else:
        element = ELEMENT_OF_KIND.get(row.kind, "")
    _require_element(settings, element)


def _start_lookup(
    engine: Engine,
    executor: ThreadPoolExecutor,
    process_id: uuid.UUID,
    langfuse: Langfuse | None,
    lookup: PaperLookup | None,
    *,
    task_id: uuid.UUID,
    feedback_event_id: uuid.UUID,
    user_id: str,
) -> uuid.UUID:
    """Store the lookup of a missing paper as a job, and start it after the answer.

    The job writes the answer to the record's resolution row, then its end goes
    on the task's stream: ``feedback.paper_resolved``, or
    ``feedback.paper_failed`` when the paper could not be looked up.

    Args:
        engine: The process engine.
        executor: The process's pool for jobs.
        process_id: The process that runs the job.
        langfuse: The Langfuse client, or ``None`` when tracing is off.
        lookup: The OpenAlex lookups, or ``None`` when no key is configured.
        task_id: The task of the record.
        feedback_event_id: The ``missing_paper`` record.
        user_id: The caller.

    Returns:
        The job's id.
    """
    def resolve() -> None:
        resolve_and_store(engine, langfuse, lookup, feedback_event_id=feedback_event_id)

    return model_jobs.start(
        engine,
        executor,
        kind="paper_lookup",
        task_id=task_id,
        user_id=user_id,
        process_id=process_id,
        subject_id=feedback_event_id,
        work=resolve,
    )


def _require_use_intent(
    conn: Connection, settings: Settings, task_id: uuid.UUID, user_id: str
) -> None:
    """Raise a 404 when the use-intent question is off for a task's capability.

    Args:
        conn: Open database connection.
        settings: The application settings.
        task_id: The task.
        user_id: The caller.

    Raises:
        HTTPException: 404 when the task is absent or not readable by the
            caller, or when the flag of its capability is off.
    """
    capability = accessible_task(conn, task_id=task_id, user_id=user_id).row["capability"]
    _require_element(settings, USE_INTENT_RULES[capability].element)


def _latest_run(conn: Connection, task_id: uuid.UUID) -> RowMapping | None:
    """Return the newest user-facing run row of a task, or ``None`` when it has none."""
    return (
        conn.execute(
            select(
                capability_run.c.capability_run_id,
                capability_run.c.status,
                capability_run.c.stop_reason,
                capability_run.c.crash_resumes,
            )
            .where(capability_run.c.task_id == task_id)
            .order_by(
                capability_run.c.started_at.desc(), capability_run.c.capability_run_id.desc()
            )
            .limit(1)
        )
        .mappings()
        .one_or_none()
    )


def _latest_run_id(conn: Connection, task_id: uuid.UUID) -> uuid.UUID | None:
    """Return the newest user-facing run of a task, or ``None`` when it has none."""
    run = _latest_run(conn, task_id)
    return run["capability_run_id"] if run is not None else None


def _run_of_report(
    conn: Connection, task_id: uuid.UUID, artefact_id: uuid.UUID | None
) -> uuid.UUID | None:
    """Find the run that feedback on a task's report or sources belongs to.

    Args:
        conn: Open database connection.
        task_id: The task, which the caller can read.
        artefact_id: The report that the feedback was given on, or ``None``.

    Returns:
        The run that wrote the report. With no report, the task's newest run.

    Raises:
        HTTPException: 404 when the report is not a report of this task.
    """
    if artefact_id is None:
        return _latest_run_id(conn, task_id)
    row = conn.execute(
        select(artefact.c.capability_run_id).where(
            artefact.c.artefact_id == artefact_id, artefact.c.task_id == task_id
        )
    ).first()
    if row is None:
        raise _not_found()
    run_id: uuid.UUID | None = row.capability_run_id
    return run_id


def _document_identity(
    conn: Connection, task_id: uuid.UUID, source_id: uuid.UUID
) -> dict[str, Any]:
    """Read the external identity of one document of a task.

    The document id in a feedback record is ``task_source_snapshot_id``, which
    is internal and scoped to one task. The provider's own id and the DOI are
    copied into the payload, so that records for one paper join across tasks.

    Args:
        conn: Open database connection.
        task_id: The task.
        source_id: The document's ``task_source_snapshot_id``.

    Returns:
        ``backend`` (``openalex`` or ``overton``), ``backend_record_id`` and
        ``doi``, each only when the document has it.

    Raises:
        HTTPException: 404 when the document is not a document of this task.
    """
    row = conn.execute(
        select(source_snapshot.c.metadata)
        .select_from(
            task_source_snapshot.join(
                source_snapshot,
                source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
            )
        )
        .where(
            task_source_snapshot.c.task_source_snapshot_id == source_id,
            task_source_snapshot.c.task_id == task_id,
        )
    ).first()
    if row is None:
        raise _not_found()
    return {
        key: row.metadata[key]
        for key in ("backend", "backend_record_id", "doi")
        if row.metadata.get(key) is not None
    }


def _citation_flag(conn: Connection, body: CitationFlagIn, user_id: str) -> _Prepared:
    """Prepare a citation flag (element A). The trace is the synthesise step's."""
    accessible_task(conn, task_id=body.task_id, user_id=user_id)
    document = _document_identity(conn, body.task_id, body.source_id)
    choice = body.model_dump(include={"action", "reason"}, exclude_none=True)
    payload = {**choice, "document": document}
    if body.note:
        payload["note"] = body.note
    return _Prepared(
        target_type="document",
        target_id=str(body.source_id),
        payload=payload,
        capability_run_id=_run_of_report(conn, body.task_id, body.artefact_id),
        component="synthesise",
        score_value=CITATION_FLAG_SCORE[body.action],
        score_comment=body.note,
        score_metadata={**choice, "source_id": str(body.source_id), **document},
    )


def _problem_report(conn: Connection, body: ProblemReportIn, user_id: str) -> _Prepared:
    """Prepare a problem report (element E). The trace is the newest component run's.

    Why the run ended and whether a stop was asked for are read from the run's
    row, as the run read gives them, and stored only when set.
    """
    run_id = None
    where = body.model_dump(
        include={"problem_kind", "page", "step_reached", "step_status"}, exclude_defaults=True
    )
    if body.task_id is not None:
        accessible_task(conn, task_id=body.task_id, user_id=user_id, include_archived=True)
        run = _latest_run(conn, body.task_id)
        if run is not None:
            run_id = run["capability_run_id"]
            where |= {k: v for k, v in run_end_facts(run).items() if v}
    payload = {
        **where,
        "description": body.description,
        "client": body.client.model_dump(mode="json"),
    }
    if body.query_text:
        payload["query_text"] = body.query_text
    if body.email_copy:
        payload["email_copy"] = True
    return _Prepared(
        target_type="run",
        target_id=str(run_id) if run_id is not None else None,
        payload=payload,
        capability_run_id=run_id,
        component=None,
        score_value=body.problem_kind,
        score_comment=body.description or None,
        score_metadata=where,
    )


def email_problem_report(
    mailer: Mailer,
    body: ProblemReportIn,
    *,
    feedback_event_id: uuid.UUID,
    run_id: uuid.UUID | None,
    end_reason: str | None,
    stop_requested: bool,
    pa_version: str | None,
    team_address: str,
    user_address: str | None,
    reporter: str,
) -> None:
    """Email one problem report to the team inbox, and to the user on request.

    The two emails are sent separately, so that a failure of one does not stop
    the other. A failure is logged with a short code only, because the error's
    message can hold an address.

    Args:
        mailer: Sends each email. It adds ``From`` and ``Reply-To``.
        body: The report as the user sent it.
        feedback_event_id: The stored ``feedback_event`` row of the report.
        run_id: The run the report is about, if there is one.
        end_reason: Why that run ended, when the run read names it.
        stop_requested: Whether a person asked that run to stop.
        pa_version: The version of the running application, if known.
        team_address: The team inbox, which gets every report.
        user_address: The address on the user's account, or ``None``. The user
            cannot type one, so a report cannot send email to a stranger.
        reporter: Who sent the report: the address, else the user id.
    """
    # ponytail: no limit on how many reports one user emails to the team; add a
    # per-user rate limit here if the inbox gets flooded.
    lines = {
        "Report": str(feedback_event_id),
        "Reported by": reporter,
        "Page": body.page,
        "Step reached": " · ".join(
            filter(
                None,
                (
                    body.step_reached,
                    body.step_status,
                    end_reason,
                    "stop requested" if stop_requested else None,
                ),
            )
        )
        or "None",
        "Run": str(run_id) if run_id is not None else "No run",
        "Version": pa_version or "unknown",
        "Browser": body.client.browser,
        "Time": body.client.time.isoformat(),
    }
    if body.query_text:
        lines["Research question"] = body.query_text
    report = "\n".join(
        [body.description or "(No description)", "", *(f"{k}: {v}" for k, v in lines.items())]
    )
    # The id keeps a mail program from threading every report into one conversation.
    subject = f"Policy Atlas problem report {str(feedback_event_id)[:PROBLEM_EMAIL_ID_CHARS]}"
    copies = {team_address: report}
    if body.email_copy and user_address:
        copies[user_address] = (
            "This is a copy of the problem report that you sent to the Policy Atlas team.\n\n"
            + report
        )
    for address, text in copies.items():
        try:
            mailer.send(
                to=address,
                subject=subject,
                html=PROBLEM_EMAIL_HTML.format(html.escape(text)),
                text=text + "\n",
                headers={},
            )
        except Exception as exc:  # noqa: BLE001 - the report is stored; the email is a copy
            log.warning(
                "feedback.problem_report.email_failed",
                feedback_event_id=str(feedback_event_id),
                copy="team" if address == team_address else "user",
                code=failure_code(exc),
            )


def _missing_paper(conn: Connection, body: MissingPaperIn, user_id: str) -> _Prepared:
    """Prepare a missing-paper report (element B). The trace is the synthesise step's.

    The score is not written here: it needs the failure stage, which the
    resolver adds after the record is stored.
    """
    access = accessible_task(conn, task_id=body.task_id, user_id=user_id)
    run_id = _run_of_report(conn, body.task_id, body.artefact_id)
    if run_id is None:
        raise _not_found()
    payload = {"raw_input": body.raw_input.strip(), "query_text": access.row["question"]}
    if body.why:
        payload["why"] = body.why
    return _Prepared(
        target_type="run",
        target_id=str(run_id),
        payload=payload,
        capability_run_id=run_id,
        component=RECORD_COMPONENT,
        score_value=None,
        score_comment=None,
        score_metadata={},
    )


def _screening_override(conn: Connection, body: ScreeningOverrideIn, user_id: str) -> _Prepared:
    """Prepare "Should have been kept" (element B). The trace is the screen step's."""
    accessible_task(conn, task_id=body.task_id, user_id=user_id)
    document = _document_identity(conn, body.task_id, body.source_id)
    # ponytail: reads every effective screening row of the task for one
    # document. Filter the helper's query by document if a click is slow.
    screen = _effective_screens(conn, body.task_id).get(body.source_id)
    # Only a "not relevant" judgement can be disagreed with: a failed screen
    # and a retracted paper are not judgements of the model.
    if screen is None or screen.status != "not_relevant":
        raise HTTPException(status_code=422, detail="this document was not screened out")
    stage = f"s{screen.screen_stage}"
    return _Prepared(
        target_type="document",
        target_id=str(body.source_id),
        payload={"stage": stage, "document": document},
        capability_run_id=_latest_run_id(conn, body.task_id),
        component=SCREEN_COMPONENT[screen.screen_stage],
        score_value=SCREENING_OVERRIDE_SCORE,
        score_comment=None,
        score_metadata={"stage": stage, "source_id": str(body.source_id), **document},
    )


def _strength_flag(conn: Connection, body: StrengthFlagIn, user_id: str) -> _Prepared:
    """Prepare a disagreement with a document's strength. The trace is the appraise step's.

    The strength and the evidence type at this time are stored, so that each
    flag is a labelled case for the appraisal.

    Raises:
        HTTPException: 422 when the document has no strength.
    """
    accessible_task(conn, task_id=body.task_id, user_id=user_id)
    document = _document_identity(conn, body.task_id, body.source_id)
    label = labels_for_snapshots(conn, task_id=body.task_id, tss_ids=[body.source_id]).get(
        body.source_id
    )
    tier = appraisal_label(label.quality_score, unrated=label.unrated) if label else None
    if label is None or tier is None:
        raise HTTPException(status_code=422, detail="this document has no strength")
    appraised = {"appraisal_tier": tier, "evidence_type": label.evidence_type}
    return _Prepared(
        target_type="document",
        target_id=str(body.source_id),
        payload={**appraised, "note": body.note, "document": document},
        capability_run_id=_latest_run_id(conn, body.task_id),
        component="appraise",
        score_value=STRENGTH_FLAG_SCORE,
        score_comment=body.note,
        score_metadata={**appraised, "source_id": str(body.source_id), **document},
    )


def _use_target(
    conn: Connection, capability: str, task_id: uuid.UUID, artefact_id: uuid.UUID | None
) -> tuple[str, str, uuid.UUID]:
    """Find the output that a use-intent answer is about, and the walk that wrote it.

    Args:
        conn: Open database connection.
        capability: The capability of the task.
        task_id: The task, which the caller can read.
        artefact_id: The report, or ``None`` for a theory of change.

    Returns:
        The target type, the target id and the walk. A report is the target of
        an Evidence search and of an Options scoping task. A theory of change
        has no report row, so its target is the task.

    Raises:
        HTTPException: 422 when ``artefact_id`` is given for a theory, or is
            absent for a report. 404 when the report is not a report of the
            task (for Options scoping: not a comparison report, so a baseline
            is refused), or when the theory has no check that wrote a report.
    """
    if capability == THEORY_OF_CHANGE:
        if artefact_id is not None:
            raise HTTPException(status_code=422, detail="a theory of change has no artefact_id")
        walk = toc_report_walk(conn, task_id)
        if walk is None:
            raise _not_found()
        return "task", str(task_id), walk.capability_run_id
    if artefact_id is None:
        raise HTTPException(status_code=422, detail="artefact_id is required")
    run_id = _run_of_report(conn, task_id, artefact_id)
    if capability == OPTIONS_SCOPING:
        comparison_report = conn.execute(
            select(scoping_report.c.scoping_report_id).where(
                scoping_report.c.task_id == task_id, scoping_report.c.artefact_id == artefact_id
            )
        ).first()
        if comparison_report is None:
            raise _not_found()
    if run_id is None:
        raise _not_found()
    return "report", str(artefact_id), run_id


def _use_intent(conn: Connection, body: UseIntentIn, user_id: str) -> _Prepared:
    """Prepare a use-intent answer (element C). The trace is the writing step's.

    The payload keeps when the question was first shown (the browser's clock)
    and when it was answered (the server's clock).

    Raises:
        HTTPException: 422 when the surface or a change reason does not belong
            to the capability of the task. See also :func:`_use_target`.
    """
    capability = accessible_task(conn, task_id=body.task_id, user_id=user_id).row["capability"]
    rules = USE_INTENT_RULES[capability]
    if body.surface != rules.surface:
        raise HTTPException(status_code=422, detail="this surface is for another kind of task")
    if not set(body.change_reasons) <= rules.reasons:
        raise HTTPException(status_code=422, detail="a change reason is for another kind of task")
    target_type, target_id, run_id = _use_target(conn, capability, body.task_id, body.artefact_id)
    answer: dict[str, Any] = {"use_intent": body.use_intent}
    if body.change_reasons:
        answer["change_reasons"] = body.change_reasons
    payload = {
        **answer,
        "shown_at": body.shown_at.isoformat(),
        "answered_at": datetime.now(UTC).isoformat(),
    }
    if body.note:
        payload["note"] = body.note
    return _Prepared(
        target_type=target_type,
        target_id=target_id,
        payload=payload,
        capability_run_id=run_id,
        component=rules.component,
        score_value=USE_INTENT_SCORE[body.use_intent],
        score_comment=body.note,
        score_metadata=answer,
    )


def _use_outcome(
    conn: Connection, settings: Settings, body: UseOutcomeIn, user_id: str
) -> _Prepared:
    """Prepare a follow-up answer. The trace is the trace of a use-intent answer.

    The server stores when the question was first shown (``follow_up_shown``),
    how many days after the output the answer came, and the id of the caller's
    use-intent answer on the same output, so that intent and outcome pair.

    Args:
        conn: Open database connection.
        settings: The application settings (when a follow-up is due).
        body: The answer.
        user_id: The caller.

    Raises:
        HTTPException: 404 when the caller does not own the task, when the
            named output is not the latest output of the task, or when no
            follow-up is due for it. 422 when ``how_used`` comes with an
            answer that is not a Yes, when ``why_not`` comes with an answer
            that is not ``no``, or when a ``why_not`` code belongs to another
            capability.
    """
    owned = accessible_task(conn, task_id=body.task_id, user_id=user_id).row
    if owned["owner_user_id"] != user_id:
        raise _not_found()
    rules = USE_INTENT_RULES[owned["capability"]]
    output = latest_output(conn, owned["capability"], body.task_id)
    answered_at = datetime.now(UTC)
    if output is None or not is_due(settings, output.completed_at, answered_at):
        raise _not_found()
    # A report is named by its id. A theory of change is the task, with no id.
    named = None if body.artefact_id is None else str(body.artefact_id)
    if named != (output.target_id if output.target_type == "report" else None):
        raise _not_found()
    if body.how_used and body.use_outcome not in USE_OUTCOME_YES:
        raise HTTPException(status_code=422, detail="how_used is for a Yes answer")
    if body.why_not and body.use_outcome != "no":
        raise HTTPException(status_code=422, detail="why_not is for the answer no")
    if not set(body.why_not) <= rules.reasons | WHY_NOT_ONLY:
        raise HTTPException(status_code=422, detail="a reason is for another kind of task")
    answer: dict[str, Any] = {"use_outcome": body.use_outcome}
    if body.how_used:
        answer["how_used"] = body.how_used
    if body.why_not:
        answer["why_not"] = body.why_not
    use_intent_id = active_record_id(conn, user_id, "use_intent", output)
    payload = {
        **answer,
        # An answer with no show before it is its own first show.
        "shown_at": mark_shown(conn, user_id, output, answered_at).isoformat(),
        "answered_at": answered_at.isoformat(),
        "days_since_completed": (answered_at - output.completed_at).days,
        "use_intent_event_id": str(use_intent_id) if use_intent_id is not None else None,
    }
    if body.note:
        payload["note"] = body.note
    return _Prepared(
        target_type=output.target_type,
        target_id=output.target_id,
        payload=payload,
        capability_run_id=output.capability_run_id,
        component=rules.component,
        score_value=USE_OUTCOME_SCORE[body.use_outcome],
        score_comment=body.note,
        score_metadata=answer,
    )


def _claim_of_report(conn: Connection, artefact_id: uuid.UUID, claim_id: uuid.UUID) -> Any:
    """Read one claim of a report.

    Args:
        conn: Open database connection.
        artefact_id: The report, which the caller can read.
        claim_id: The claim: the ``unit_id`` of its annotation.

    Returns:
        The row of the claim's annotation: ``annotation_id``, ``block_id``
        (the claim's section) and ``payload`` (it holds the judge's verdict).

    Raises:
        HTTPException: 404 when the claim is not a claim of the report.
    """
    claim = conn.execute(
        select(annotation.c.annotation_id, annotation.c.block_id, annotation.c.payload)
        .select_from(annotation.join(block, block.c.block_id == annotation.c.block_id))
        .where(annotation.c.unit_id == claim_id, block.c.artefact_id == artefact_id)
    ).first()
    if claim is None:
        raise _not_found()
    return claim


def _claim_flag(conn: Connection, body: ClaimFlagIn, user_id: str) -> _Prepared:
    """Prepare a claim flag (element D). The trace is the synthesise step's.

    The server reads the claim: its section (a block), its citations and the
    grounding judge's verdict at this time. The judge gives one verdict for a
    claim, not one for each citation, so one verdict is stored.

    Raises:
        HTTPException: 404 when the claim is not a claim of the report. 422
            when a failing citation is not a citation of the claim, when the
            reason is ``unsupported`` and no citation is named, or when the
            flag has no reason and no note.
    """
    accessible_task(conn, task_id=body.task_id, user_id=user_id)
    run_id = _run_of_report(conn, body.task_id, body.artefact_id)
    claim = _claim_of_report(conn, body.artefact_id, body.claim_id)
    citation_ids = set(
        conn.execute(
            select(citation.c.citation_id).where(citation.c.annotation_id == claim.annotation_id)
        ).scalars()
    )
    if not set(body.failing_citation_ids) <= citation_ids:
        raise HTTPException(status_code=422, detail="a failing citation is not in this claim")
    if body.reason == "unsupported" and not body.failing_citation_ids:
        raise HTTPException(status_code=422, detail="tick at least one source above")
    if body.reason is None and not (body.note or "").strip():
        raise HTTPException(status_code=422, detail="say what the problem is")
    failing = [str(citation_id) for citation_id in body.failing_citation_ids]
    verdict = {key: claim.payload[key] for key in JUDGE_VERDICT_KEYS if key in claim.payload}
    payload = {
        "reason": body.reason,
        "failing_citation_ids": failing,
        "provenance_viewed": [
            str(viewed_id) for viewed_id in body.provenance_viewed if viewed_id in citation_ids
        ],
        "section_id": str(claim.block_id),
        "citation_ids": sorted(str(citation_id) for citation_id in citation_ids),
        "claim_tier": verdict.get("verdict"),
        "judge_verdict": verdict,
    }
    if body.note:
        payload["note"] = body.note
    return _Prepared(
        target_type="claim",
        target_id=str(body.claim_id),
        payload=payload,
        capability_run_id=run_id,
        component="synthesise",
        score_value=body.reason or CLAIM_FLAG_NO_REASON,
        score_comment=body.note,
        score_metadata={
            "reason": body.reason,
            "failing_citation_ids": failing,
            "claim_tier": verdict.get("verdict"),
        },
    )


class _RatingRules(NamedTuple):
    """What a rating is on one type of output.

    Attributes:
        element: The feature flag of the thumbs on this output.
        surface: The one surface that has them.
        reasons: The permitted reasons after a thumbs-down.
        read: Reads the output for the caller: checks that it is an output of
            the task, and returns its pin and its run.
    """

    element: str
    surface: str
    reasons: frozenset[str]
    read: Callable[[Connection, RatingIn, str], Rated]


def _rated_claim(conn: Connection, body: RatingIn, user_id: str) -> Rated:
    """Read the claim of a rating. The trace is the synthesise step's.

    The grounding judge's verdict at this time is stored, as for a claim flag,
    so that each rating is a labelled case for the calibration of the judge.

    Raises:
        HTTPException: 422 when the report is not named. 404 when the claim
            is not a claim of the report.
    """
    if body.artefact_id is None:
        raise HTTPException(status_code=422, detail="artefact_id is required")
    run_id = _run_of_report(conn, body.task_id, body.artefact_id)
    claim = _claim_of_report(conn, body.artefact_id, body.target_id)
    verdict = {key: claim.payload[key] for key in JUDGE_VERDICT_KEYS if key in claim.payload}
    return Rated(
        target_id=str(body.target_id),
        pin={
            "section_id": str(claim.block_id),
            "claim_tier": verdict.get("verdict"),
            "judge_verdict": verdict,
        },
        capability_run_id=run_id,
        component="synthesise",
        metadata={"claim_tier": verdict.get("verdict")},
    )


def _rated_source(conn: Connection, body: RatingIn, user_id: str) -> Rated:
    """Read the source of a rating. A source's pane has no trace.

    The pane shows the output of several steps (screening, classification,
    appraisal, extraction), so no one trace is the pane's. The rating is
    stored with no run and no trace, and no Langfuse score is written.

    Args:
        conn: Open database connection.
        body: The rating. Its target is the ``task_source_snapshot`` row.
        user_id: The caller. Not used: the route has checked the task.

    Returns:
        The pin: the document's external identity, as for a citation flag.

    Raises:
        HTTPException: 404 when the document is not a document of the task.
    """
    # ponytail: the pin names the document, not the type, the strength and the
    # reasons that the pane showed. Add their values if a rating must be read
    # against a later appraisal.
    document = _document_identity(conn, body.task_id, body.target_id)
    return Rated(
        target_id=str(body.target_id),
        pin={"task_id": str(body.task_id), "document": document},
        capability_run_id=None,
    )


#: The rating of each type of output. The flag and the trace step come from
#: the target type: the browser does not send them.
RATING_RULES: dict[str, _RatingRules] = {
    "claim": _RatingRules(
        "claim_flag", "report_claim_sidebar", frozenset(get_args(ClaimRatingReason)), _rated_claim
    ),
    "chat_answer": _RatingRules(
        "rating_chat", "chat_answer", frozenset(get_args(ChatAnswerRatingReason)), rated_chat_answer
    ),
    "section": _RatingRules(
        "rating_section", "report_section", frozenset(get_args(SectionRatingReason)), rated_section
    ),
    "finding": _RatingRules(
        "rating_finding", "findings_row", frozenset(get_args(FindingRatingReason)), rated_finding
    ),
    "toc_link": _RatingRules(
        "rating_toc_link",
        "toc_link_panel",
        frozenset(get_args(TocLinkRatingReason)),
        rated_toc_link,
    ),
    # A section of a theory-of-change report: the flag, the surface and the
    # reasons of a report section.
    "toc_section": _RatingRules(
        "rating_section",
        "report_section",
        frozenset(get_args(SectionRatingReason)),
        rated_toc_section,
    ),
    "assessment": _RatingRules(
        "rating_assessment",
        "scoping_assessment",
        frozenset(get_args(AssessmentRatingReason)),
        rated_assessment,
    ),
    "source": _RatingRules(
        "rating_source", "source_dossier", frozenset(get_args(SourceRatingReason)), _rated_source
    ),
}
#: Every feature flag that a feedback kind can be behind.
KIND_ELEMENTS = (
    frozenset(ELEMENT_OF_KIND.values())
    | {rules.element for rules in USE_INTENT_RULES.values()}
    | {rules.element for rules in RATING_RULES.values()}
)


def _rating(conn: Connection, body: RatingIn, user_id: str) -> _Prepared:
    """Prepare a rating of one output. The trace is the trace of the step that wrote it.

    Raises:
        HTTPException: 422 when the surface, the section key or a reason does
            not belong to the target type, or when a reason comes with a thumbs-up. See also
            the ``read`` function of the target type in :data:`RATING_RULES`.
    """
    accessible_task(conn, task_id=body.task_id, user_id=user_id)
    rules = RATING_RULES[body.target_type]
    if body.surface != rules.surface:
        raise HTTPException(status_code=422, detail="this surface is for another output")
    if (body.section_key is not None) != (body.target_type == "toc_section"):
        raise HTTPException(
            status_code=422, detail="a section key is for a theory-of-change section"
        )
    if body.reasons and body.rating != "down":
        raise HTTPException(status_code=422, detail="a reason is for a thumbs-down")
    if not set(body.reasons) <= rules.reasons:
        raise HTTPException(status_code=422, detail="a reason is for another output")
    rated = rules.read(conn, body, user_id)
    payload: dict[str, Any] = {"rating": body.rating, **rated.pin}
    choice: dict[str, Any] = {"rating": body.rating, "target_type": body.target_type}
    if body.reasons:
        payload["reasons"] = choice["reasons"] = body.reasons
    if body.note:
        payload["note"] = body.note
    return _Prepared(
        target_type=body.target_type,
        target_id=rated.target_id,
        payload=payload,
        capability_run_id=rated.capability_run_id,
        component=rated.component,
        score_value=RATING_SCORE[body.rating],
        score_comment=body.note,
        score_metadata={**choice, **rated.metadata},
        trace_id=rated.trace_id,
        observation_id=rated.observation_id,
    )


#: One prepare function per kind. Each checks access and builds the record.
#: ``use_outcome`` is not here: its function also takes the settings.
_PREPARE: dict[str, Callable[[Connection, Any, str], _Prepared]] = {
    "citation_flag": _citation_flag,
    "problem_report": _problem_report,
    "missing_paper": _missing_paper,
    "screening_override": _screening_override,
    "use_intent": _use_intent,
    "claim_flag": _claim_flag,
    "rating": _rating,
    "strength_flag": _strength_flag,
}

#: Feedback records with the resolution of a missing paper beside them.
_FEEDBACK_ROWS = select(
    feedback_event,
    missing_paper_resolution.c.failure_stage,
    missing_paper_resolution.c.resolved_id,
    missing_paper_resolution.c.resolver_confidence,
    missing_paper_resolution.c.resolved_at,
).outerjoin(
    missing_paper_resolution,
    missing_paper_resolution.c.feedback_event_id == feedback_event.c.feedback_event_id,
)


def _feedback_out(row: Any) -> FeedbackOut:
    """Build the outbound model from a row mapping of :data:`_FEEDBACK_ROWS`."""
    resolution = (
        MissingPaperResolutionOut.model_validate(
            {key: row[key] for key in MissingPaperResolutionOut.model_fields}
        )
        if row["kind"] == "missing_paper"
        else None
    )
    record = {
        key: row[key] for key in FeedbackOut.model_fields if key not in ("resolution", "job_id")
    }
    return FeedbackOut.model_validate({**record, "resolution": resolution})


def _read_feedback(conn: Connection, feedback_event_id: uuid.UUID, user_id: str) -> FeedbackOut:
    """Read one of the caller's records.

    Raises:
        HTTPException: 404 when the caller has no record with this id.
    """
    row = conn.execute(
        _FEEDBACK_ROWS.where(
            feedback_event.c.feedback_event_id == feedback_event_id,
            feedback_event.c.user_id == user_id,
        )
    ).mappings().first()
    if row is None:
        raise _not_found()
    return _feedback_out(row)


def _same_report(conn: Connection, user_id: str, prepared: _Prepared) -> uuid.UUID | None:
    """Find the caller's earlier report of the same missing paper in the same run.

    The same paper reported in another run is a separate record: only a
    repeat within one run is the same report.
    """
    return conn.execute(
        select(feedback_event.c.feedback_event_id)
        .where(
            feedback_event.c.user_id == user_id,
            feedback_event.c.kind == "missing_paper",
            feedback_event.c.capability_run_id == prepared.capability_run_id,
            feedback_event.c.payload["raw_input"].astext == prepared.payload["raw_input"],
            feedback_event.c.retracted_at.is_(None),
        )
        .limit(1)
    ).scalar_one_or_none()


@router.post("", response_model=FeedbackOut, status_code=status.HTTP_201_CREATED)
def submit_feedback(
    body: FeedbackIn,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
    langfuse: Annotated[Langfuse | None, Depends(get_langfuse_client)],
    lookup: Annotated[PaperLookup | None, Depends(get_paper_lookup)],
    mailer: Annotated[Mailer | None, Depends(get_optional_mailer)],
    mail_settings: Annotated[MailSettings | None, Depends(get_optional_mail_settings)],
    background: BackgroundTasks,
    executor: Annotated[ThreadPoolExecutor, Depends(get_job_executor)],
    process_id: Annotated[uuid.UUID, Depends(get_process_id)],
) -> FeedbackOut:
    """Store one feedback record, then mirror it as a Langfuse score.

    For a toggle kind, a second submit for the same target replaces the first:
    the earlier record is retracted and its score is deleted.

    A missing-paper report answers at once with a pending resolution and the
    ``job_id`` of its lookup. The lookup runs as a stored job; its end arrives
    on the task's stream, and ``GET /api/v1/feedback/{id}`` then has the answer.

    Args:
        body: The validated record of one kind.
        request: The request, whose PostHog context names the caller.
        user: The authenticated caller.
        engine: The process engine. The route owns its transaction, so that
            the mirror runs after the commit.
        settings: The application settings (feature flags, version).
        langfuse: The Langfuse client, or ``None`` when tracing is off.
        lookup: The OpenAlex lookups for a missing paper, or ``None``.
        mailer: The mailer, or ``None`` when the sender settings are unset.
        mail_settings: The sender settings; the reply address is the team inbox.
        background: Runs the problem report emails after the response.
        executor: The process's pool for jobs (a missing paper's lookup).
        process_id: The process that runs the jobs this route starts.

    Returns:
        The stored record.

    Raises:
        HTTPException: 404 when the element is off, or when the task, the
            report or the document is absent or not readable by the caller.
            404 for a follow-up answer that is not due or not the owner's.
            422 for an override of a document that was not screened out, and
            for a strength flag on a document that has no strength.
    """
    if isinstance(body, RatingIn):
        _require_element(settings, _rating_element(body.target_type))
    elif not isinstance(body, UseIntentIn):
        _require_element(settings, ELEMENT_OF_KIND[body.kind])
    pending_retry: uuid.UUID | None = None
    for attempt in range(SUBMIT_ATTEMPTS):
        try:
            with engine.begin() as conn:
                provision_user(conn, user.user_id)
                if isinstance(body, UseIntentIn):
                    _require_use_intent(conn, settings, body.task_id, user.user_id)
                prepared = (
                    _use_outcome(conn, settings, body, user.user_id)
                    if isinstance(body, UseOutcomeIn)
                    else _PREPARE[body.kind](conn, body, user.user_id)
                )
                if isinstance(body, MissingPaperIn):
                    earlier = _same_report(conn, user.user_id, prepared)
                    if earlier is not None:
                        found = _read_feedback(conn, earlier, user.user_id)
                        if found.resolution is None or found.resolution.failure_stage is not None:
                            return found
                        # Still pending (OpenAlex was down, or the first
                        # lookup is slow): this submit is the retry. Its job is
                        # stored after this transaction.
                        pending_retry = earlier
                        break
                recorded = record_feedback(
                    conn,
                    user_id=user.user_id,
                    surface=body.surface,
                    kind=body.kind,
                    target_type=prepared.target_type,
                    target_id=prepared.target_id,
                    payload=prepared.payload,
                    capability_run_id=prepared.capability_run_id,
                    component=prepared.component,
                    trace_id=prepared.trace_id,
                    observation_id=prepared.observation_id,
                    pa_version=settings.pa_version,
                )
                if isinstance(body, MissingPaperIn):
                    # The pending state: a resolution row with no stage yet.
                    conn.execute(
                        missing_paper_resolution.insert().values(
                            feedback_event_id=recorded.feedback_event_id
                        )
                    )
            break
        except IntegrityError:
            # Two submits for one toggle at the same time: the index refused
            # the second. The retry finds the first one's row and replaces it.
            if attempt == SUBMIT_ATTEMPTS - 1:
                raise

    if pending_retry is not None:
        assert isinstance(body, MissingPaperIn)
        return _with_lookup(
            engine, executor, process_id, langfuse, lookup, body, pending_retry, user.user_id
        )

    # PostHog gets the kind and the surface only. No payload, so no free text.
    capture_event(
        request,
        "feedback_submitted",
        properties={"kind": body.kind, "surface": body.surface},
    )
    if recorded.replaced_id is not None:
        tracing.delete_feedback_score(langfuse, recorded.replaced_id)
    if prepared.score_value is not None:
        tracing.score_feedback(
            langfuse,
            feedback_event_id=recorded.feedback_event_id,
            trace_id=recorded.trace_id,
            observation_id=recorded.observation_id,
            name=body.kind,
            value=prepared.score_value,
            comment=prepared.score_comment,
            metadata={"surface": body.surface, **prepared.score_metadata},
        )
    if isinstance(body, ProblemReportIn):
        route_problem_report(
            langfuse,
            feedback_event_id=recorded.feedback_event_id,
            problem_kind=body.problem_kind,
            trace_id=recorded.trace_id,
        )
        if mailer is not None and mail_settings is not None:
            with engine.connect() as conn:
                user_email = conn.execute(
                    select(app_user.c.email).where(app_user.c.user_id == user.user_id)
                ).scalar_one()
            background.add_task(
                email_problem_report,
                mailer,
                body,
                feedback_event_id=recorded.feedback_event_id,
                run_id=prepared.capability_run_id,
                end_reason=prepared.score_metadata.get("end_reason"),
                stop_requested=bool(prepared.score_metadata.get("stop_requested")),
                pa_version=settings.pa_version,
                team_address=mail_settings.reply_to,
                user_address=user_email,
                reporter=user_email or user.user_id,
            )
    if isinstance(body, MissingPaperIn):
        return _with_lookup(
            engine,
            executor,
            process_id,
            langfuse,
            lookup,
            body,
            recorded.feedback_event_id,
            user.user_id,
        )
    with engine.connect() as conn:
        return _read_feedback(conn, recorded.feedback_event_id, user.user_id)


def _with_lookup(
    engine: Engine,
    executor: ThreadPoolExecutor,
    process_id: uuid.UUID,
    langfuse: Langfuse | None,
    lookup: PaperLookup | None,
    body: MissingPaperIn,
    feedback_event_id: uuid.UUID,
    user_id: str,
) -> FeedbackOut:
    """Read a pending missing-paper record, and start its lookup.

    The record is read before the job starts, so the answer is always the
    pending one, with the job's id.
    """
    with engine.connect() as conn:
        record = _read_feedback(conn, feedback_event_id, user_id)
    job_id = _start_lookup(
        engine,
        executor,
        process_id,
        langfuse,
        lookup,
        task_id=body.task_id,
        feedback_event_id=feedback_event_id,
        user_id=user_id,
    )
    return record.model_copy(update={"job_id": job_id})


@router.get("", response_model=FeedbackListOut)
def list_feedback(
    task_id: uuid.UUID,
    kind: FeedbackKind,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedbackListOut:
    """List the caller's active records of one kind on one task.

    The frontend reads this to show a flag again after a reload.

    Args:
        task_id: The task.
        kind: The feedback kind.
        user: The authenticated caller.
        engine: The process engine.
        settings: The application settings (feature flags).

    Returns:
        The caller's records that are not retracted, newest first.

    Raises:
        HTTPException: 404 when the kind's element is off, or the task is
            absent or not readable by the caller.
    """
    # A rating: the types of output whose thumbs are on. None on is a 404.
    rated_types = [
        target_type
        for target_type, rules in RATING_RULES.items()
        if rules.element in settings.feedback_elements
    ]
    if kind == "rating":
        if not rated_types:
            raise _not_found()
    elif kind != "use_intent":
        _require_element(settings, ELEMENT_OF_KIND.get(kind, ""))
    with engine.connect() as conn:
        if kind == "use_intent":
            _require_use_intent(conn, settings, task_id, user.user_id)
        else:
            accessible_task(conn, task_id=task_id, user_id=user.user_id)
        rows = conn.execute(
            # A chat answer can have no run, so its rating names the task in
            # the payload: the outer join keeps the row.
            _FEEDBACK_ROWS.outerjoin(
                capability_run,
                capability_run.c.capability_run_id == feedback_event.c.capability_run_id,
            ).where(
                or_(
                    capability_run.c.task_id == task_id,
                    feedback_event.c.payload["task_id"].astext == str(task_id),
                ),
                feedback_event.c.user_id == user.user_id,
                feedback_event.c.kind == kind,
                feedback_event.c.retracted_at.is_(None),
                feedback_event.c.target_type.in_(rated_types) if kind == "rating" else true(),
            )
            .order_by(feedback_event.c.created_at.desc())
        ).mappings().all()
    return FeedbackListOut(data=[_feedback_out(row) for row in rows])


# The two follow-up routes are above ``GET /{feedback_event_id}``. FastAPI
# tries routes in the order of declaration: below it, ``follow-ups`` is read
# as a record id and the request gets a 422.
@router.get("/follow-ups", response_model=FollowUpListOut)
def list_follow_ups(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
    task_id: uuid.UUID,
) -> FollowUpListOut:
    """List the follow-up question of one task that is due for the caller.

    The output page reads it. The follow-up is returned while it is due,
    answered or not, with the id of the stored answer.

    Args:
        user: The authenticated caller.
        engine: The process engine.
        settings: The application settings (the flag, and when a follow-up is due).
        task_id: The task of the output page.

    Returns:
        The task's due follow-up, or an empty list. Empty for a task that the
        caller does not own.

    Raises:
        HTTPException: 404 when the follow-up is off.
    """
    _require_element(settings, "use_follow_up")
    with engine.connect() as conn:
        due = follow_up(conn, settings, user.user_id, task_id)
    if due is None:
        return FollowUpListOut(data=[])
    return FollowUpListOut(
        data=[FollowUpOut.model_validate({**due._asdict(), **due.output._asdict()})]
    )


@router.post("/follow-ups/shown", status_code=status.HTTP_204_NO_CONTENT)
def mark_follow_ups_shown(
    body: FollowUpShownIn,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Response:
    """Store that the browser showed a task's follow-up question to the caller.

    Only the first show of each output is kept. A task with no due follow-up
    of the caller is ignored, so the caller cannot mark an output of another
    person.

    Args:
        body: The task whose question was shown.
        user: The authenticated caller.
        engine: The process engine.
        settings: The application settings (the flag, and when a follow-up is due).

    Returns:
        An empty 204 response.

    Raises:
        HTTPException: 404 when the follow-up is off.
    """
    _require_element(settings, "use_follow_up")
    with engine.begin() as conn:
        provision_user(conn, user.user_id)
        due = follow_up(conn, settings, user.user_id, body.task_id)
        if due is not None:
            mark_shown(conn, user.user_id, due.output, datetime.now(UTC))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{feedback_event_id}", response_model=FeedbackOut)
def get_feedback(
    feedback_event_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FeedbackOut:
    """Return one of the caller's records.

    After a missing paper's lookup has ended (its frame is on the task's
    stream), the person who reported it reads the answer here; a page that
    opens later reads it here too. The answer is the reporter's alone, so the
    frame carries ids only.

    Args:
        feedback_event_id: The record.
        user: The authenticated caller.
        engine: The process engine.
        settings: The application settings (feature flags).

    Returns:
        The record, with its resolution for a missing paper.

    Raises:
        HTTPException: 404 when the element of the record's kind is off, or
            when the caller has no record with this id.
    """
    if not settings.feedback_elements & KIND_ELEMENTS:
        raise _not_found()
    with engine.connect() as conn:
        _require_record_element(conn, settings, feedback_event_id, user.user_id)
        return _read_feedback(conn, feedback_event_id, user.user_id)


@router.delete("/{feedback_event_id}", status_code=status.HTTP_204_NO_CONTENT)
def retract(
    feedback_event_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
    langfuse: Annotated[Langfuse | None, Depends(get_langfuse_client)],
) -> Response:
    """Retract one of the caller's records. The row is kept; its score is deleted.

    Args:
        feedback_event_id: The record.
        user: The authenticated caller.
        engine: The process engine.
        settings: The application settings (feature flags).
        langfuse: The Langfuse client, or ``None`` when tracing is off.

    Returns:
        An empty 204 response.

    Raises:
        HTTPException: 404 when the element of the record's kind is off, or
            when the caller has no active record with this id.
    """
    if not settings.feedback_elements & KIND_ELEMENTS:
        raise _not_found()
    with engine.begin() as conn:
        _require_record_element(conn, settings, feedback_event_id, user.user_id)
        retracted = retract_feedback(
            conn, feedback_event_id=feedback_event_id, user_id=user.user_id
        )
    if not retracted:
        raise _not_found()
    tracing.delete_feedback_score(langfuse, feedback_event_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
