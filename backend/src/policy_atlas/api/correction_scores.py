"""Langfuse scores for the corrections that users already make.

A user who corrects a model output gives a label with the right value in it:
an override of a document's support, an exclusion, an accepted or rejected
suggestion. The domain tables already hold these corrections, and Postgres
stays the system of record. This module copies each one to Langfuse as a
score on the trace of the step that wrote the corrected thing. It adds no
table, no ``feedback_event`` row and no feedback kind.

How a score is kept right. A route names the corrected row
(:class:`Correction`). After the route's transaction commits,
:func:`sync_corrections` reads the committed row and makes the score say what
the row says:

- the row holds a correction of a model output: the score is written. The
  score id comes from the row id and the score name, so a second correction
  replaces the first score;
- the row holds no correction now (cleared, restored, included again,
  undone): the score is deleted;
- a user made the row, or no step's trace is stored for it: nothing is done.

One score for each corrected thing, with its latest state. No score has free
text. ``Settings.correction_scores`` turns all of it on, and it is off by
default.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Generator, Iterable
from datetime import datetime
from typing import Annotated, Any, NamedTuple

import structlog
from fastapi import Depends
from langfuse import Langfuse
from sqlalchemy import exists, select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.deps import get_engine, get_langfuse_client, get_settings
from policy_atlas.api.settings import Settings
from policy_atlas.core import tracing
from policy_atlas.core.feedback import step_observation, trace_for
from policy_atlas.core.schema import (
    baseline_measure,
    event_log,
    longlist_result,
    option,
    runs,
    toc_box,
    toc_item_evidence,
    toc_link,
    toc_proposal,
)
from policy_atlas.options_scoping.baseline.measures import CORRECTABLE_FIELDS
from policy_atlas.theory_of_change.store import _PRIMARY_KEY, TOC_CHANGED_EVENT

log = structlog.get_logger(__name__)

#: The origins of a box or a link that a model step wrote. ``user`` and
#: ``imported`` (a diagram that the user uploaded) are the user's own.
MODEL_DRAFT_ORIGINS = frozenset({"drafted", "found_in_evidence"})
#: The sources of a suggested edit whose step stores a trace, and the step.
#: ``review`` and ``chat`` are made outside a component run: no stored trace.
PROPOSAL_STEPS = {"discover": "toc_discover", "draft": "toc_draft"}
#: The two steps that judge a document against a link.
JUDGE_STEPS = ("toc_judge", "toc_search_again")
#: The score names of a judged document, and of a box or a link. An Undo can
#: change any of them, so it brings each one into line.
EVIDENCE_SCORES = (
    "toc_evidence_override",
    "toc_evidence_excluded",
    "toc_evidence_decision",
)
DRAFT_TABLES = {"toc_box": toc_box, "toc_link": toc_link}
#: The score that each action on a judged document changes.
EVIDENCE_ACTION_SCORE = {
    "score": "toc_evidence_override",
    "unscore": "toc_evidence_override",
    "remove": "toc_evidence_excluded",
    "restore": "toc_evidence_excluded",
    "accept": "toc_evidence_decision",
    "reject": "toc_evidence_decision",
}


class Correction(NamedTuple):
    """One corrected row, as a route names it.

    Attributes:
        name: The score name.
        row_id: The id of the corrected row.
        table: For ``toc_draft_edit``: ``toc_box`` or ``toc_link``.
    """

    name: str
    row_id: uuid.UUID
    table: str | None = None


class Trace(NamedTuple):
    """Where a score goes: a trace, and the step's observation in it when it has one."""

    trace_id: str | None = None
    observation_id: str | None = None


class _Score(NamedTuple):
    """What one score must be now.

    Attributes:
        score_id: The id of the score.
        value: The categorical value, or ``None`` to delete the score.
        trace: The trace and observation of the step that wrote the corrected thing.
        metadata: Fields for filters in Langfuse. No free text.
    """

    score_id: uuid.UUID
    value: str | None
    trace: Trace = Trace()
    metadata: dict[str, Any] = {}


def score_id(row_id: uuid.UUID, name: str) -> uuid.UUID:
    """Make the id of a score from the corrected row and the score name.

    Args:
        row_id: The id of the corrected row.
        name: The score name. For a suggested edit, with the index of the
            edit after it.

    Returns:
        The same id for the same row and name, so a second correction
        replaces the score and an undo can delete it.
    """
    return uuid.uuid5(row_id, name)


def _step_trace(
    conn: Connection,
    steps: Iterable[str],
    *,
    before: datetime,
    task_id: uuid.UUID | None = None,
    walk_id: uuid.UUID | None = None,
) -> Trace:
    """Find the trace of the newest run of some steps that started before a time.

    Used where a row does not name the run that wrote it: the row's own time
    picks the run.

    Args:
        conn: Open database connection.
        steps: The step names, as the runner writes them in ``component.started``.
        before: The time the row was written.
        task_id: Look in every walk of this task.
        walk_id: Look in this walk only.

    Returns:
        The trace and the step's observation; empty when no such run has a
        stored trace.
    """
    query = (
        select(runs.c.trace_id, runs.c.capability_run_id, runs.c.run_id)
        .where(
            runs.c.trace_id.is_not(None),
            runs.c.started_at <= before,
            exists().where(
                event_log.c.run_id == runs.c.run_id,
                event_log.c.task_id == runs.c.task_id,
                event_log.c.event_type == "component.started",
                event_log.c.payload["component"].astext.in_(list(steps)),
            ),
        )
        .order_by(runs.c.started_at.desc())
        .limit(1)
    )
    if task_id is not None:
        query = query.where(runs.c.task_id == task_id)
    if walk_id is not None:
        query = query.where(runs.c.capability_run_id == walk_id)
    return _trace_of(conn.execute(query).first())


def _trace_of(row: Any) -> Trace:
    """A ``runs`` row's trace and step observation (``core.feedback.step_observation``)."""
    if row is None or row.trace_id is None:
        return Trace()
    return Trace(row.trace_id, step_observation(row.trace_id, row.capability_run_id, row.run_id))


def _run_trace(conn: Connection, run_id: Any) -> Trace:
    """Return the stored trace of one component run (empty when it has none)."""
    if run_id is None:
        return Trace()
    return _trace_of(
        conn.execute(
            select(runs.c.trace_id, runs.c.capability_run_id, runs.c.run_id).where(
                runs.c.run_id == uuid.UUID(str(run_id))
            )
        ).first()
    )


def _evidence(conn: Connection, correction: Correction) -> list[_Score]:
    """Read the three scores of one judged document on a link.

    The judge's own support and relevance are never written over, so the
    score has the model's value and the user's value side by side.
    """
    sid = score_id(correction.row_id, correction.name)
    row = conn.execute(
        select(toc_item_evidence).where(
            toc_item_evidence.c.evidence_id == correction.row_id
        )
    ).first()
    if row is None:
        return [_Score(sid, None)]
    value: str | None = None
    extra: dict[str, Any] = {}
    if correction.name == "toc_evidence_override":
        value = row.support_override
        extra = {"user_relevance": row.relevance_override}
    elif correction.name == "toc_evidence_excluded":
        # A document that the user added is the user's own choice of document.
        if row.added_by is not None:
            return []
        value = "excluded" if row.excluded_at is not None else None
    elif row.decided_at is not None and row.status in ("counted", "rejected"):
        value = "accepted" if row.status == "counted" else "rejected"
    if value is None:
        return [_Score(sid, None)]
    trace_id = _step_trace(
        conn, JUDGE_STEPS, before=row.created_at, walk_id=row.capability_run_id
    )
    metadata = {
        "model_support": row.support,
        "model_relevance": row.relevance,
        **extra,
        "link_id": str(row.link_id),
        "document_id": str(row.task_source_snapshot_id),
    }
    return [_Score(sid, value, trace_id, metadata)]


def _proposal(conn: Connection, correction: Correction) -> list[_Score]:
    """Read the score of each decided edit of one suggestion.

    A rejection has no undo, and an Undo of an accepted edit leaves the edit
    marked as accepted, so a score of a suggestion is never deleted.
    """
    row = conn.execute(
        select(toc_proposal).where(toc_proposal.c.proposal_id == correction.row_id)
    ).first()
    step = PROPOSAL_STEPS.get(row.source) if row is not None else None
    if row is None or step is None:
        return []
    # The proposal has no key to its run: the step's newest run before it.
    trace_id = _step_trace(conn, [step], before=row.created_at, task_id=row.task_id)
    return [
        _Score(
            score_id(correction.row_id, f"{correction.name}:{index}"),
            edit["status"],
            trace_id,
            {"source": row.source, "index": index},
        )
        for index, edit in enumerate(row.edits or [])
        if edit.get("status") in ("accepted", "rejected")
    ]


def _draft_edit(conn: Connection, correction: Correction) -> list[_Score]:
    """Read the score of one box or link that a model step drafted.

    ``edited`` when a user changed its content (a move on the canvas stamps no
    editor). ``deleted`` when the row is gone: its origin then comes from the
    event that deleted it.
    """
    sid = score_id(correction.row_id, correction.name)
    table_name = correction.table or ""
    table = DRAFT_TABLES[table_name]
    key = _PRIMARY_KEY[table_name]
    row_id = str(correction.row_id)
    row = conn.execute(
        select(table.c.origin, table.c.edited_at).where(
            table.c[key] == correction.row_id
        )
    ).first()
    if row is not None:
        origin, value = row.origin, "edited" if row.edited_at is not None else None
    else:
        deleted = conn.execute(
            select(event_log.c.payload)
            .where(
                event_log.c.event_type == TOC_CHANGED_EVENT,
                event_log.c.payload["before"].contains(
                    [{"table": table_name, "deleted": True, "row": {key: row_id}}]
                ),
            )
            .order_by(event_log.c.occurred_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if deleted is None:
            return []
        origin = next(
            entry["row"].get("origin")
            for entry in deleted["before"]
            if entry.get("table") == table_name and entry["row"].get(key) == row_id
        )
        value = "deleted"
    if origin not in MODEL_DRAFT_ORIGINS:
        return []
    if value is None:
        return [_Score(sid, None)]
    # The step that drafted it: the event that lists the row as created.
    wrote = conn.execute(
        select(event_log.c.run_id)
        .where(
            event_log.c.event_type == TOC_CHANGED_EVENT,
            event_log.c.run_id.is_not(None),
            event_log.c.payload["created"].contains(
                [{"table": table_name, "id": row_id}]
            ),
        )
        .order_by(event_log.c.occurred_at)
        .limit(1)
    ).scalar_one_or_none()
    kind = "box" if table_name == "toc_box" else "link"
    return [
        _Score(sid, value, _run_trace(conn, wrote), {"kind": kind, "origin": origin})
    ]


def _option_excluded(conn: Connection, correction: Correction) -> list[_Score]:
    """Read the score of one longlist option that the user excluded.

    The reason is free text (there is no closed list), so it is not in the score.
    """
    sid = score_id(correction.row_id, correction.name)
    row = conn.execute(
        select(option).where(option.c.option_id == correction.row_id)
    ).first()
    if row is None or row.origin == "added_by_you":
        return []
    if row.state != "excluded" or (row.exclusion or {}).get("by") != "user":
        return [_Score(sid, None)]
    trace_id = _run_trace(conn, row.created_by_run_id)
    return [_Score(sid, "excluded", trace_id, {"origin": row.origin})]


def _shortlist(conn: Connection, correction: Correction) -> list[_Score]:
    """Read the score of one option whose shortlist place the user changed.

    ``set_aside``: the user removed a pick of the model. ``added``: the user
    put on the shortlist an option that the model did not pick (the option's
    newest ``option.shortlisted`` event says what the place was before).
    """
    sid = score_id(correction.row_id, correction.name)
    row = conn.execute(
        select(option).where(option.c.option_id == correction.row_id)
    ).first()
    if row is None:
        return []
    value: str | None = None
    if row.shortlist_state == "set_aside":
        value = "set_aside"
    elif row.shortlist_state == "added_by_you":
        shortlisted = conn.execute(
            select(event_log.c.payload)
            .where(
                event_log.c.task_id == row.task_id,
                event_log.c.event_type == "option.shortlisted",
                event_log.c.payload["option_id"].astext == str(row.option_id),
            )
            .order_by(event_log.c.sequence.desc())
            .limit(1)
        ).scalar_one_or_none()
        if shortlisted is not None and shortlisted.get("previous_state") is None:
            value = "added"
    if value is None:
        return [_Score(sid, None)]
    proposed = conn.execute(
        select(longlist_result.c.shortlist)
        .where(longlist_result.c.task_id == row.task_id)
        .order_by(longlist_result.c.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    run_id = ((proposed or {}).get("provenance") or {}).get("run_id")
    return [_Score(sid, value, _run_trace(conn, run_id), {"origin": row.origin})]


def _baseline_measure(conn: Connection, correction: Correction) -> list[_Score]:
    """Read the score of one baseline measure that the user corrected or removed.

    The metadata has the names of the changed fields only: a measure's text
    is not sent. A removed measure cannot be restored, so ``removed`` stays.
    """
    sid = score_id(correction.row_id, correction.name)
    row = conn.execute(
        select(baseline_measure).where(
            baseline_measure.c.baseline_measure_id == correction.row_id
        )
    ).first()
    if row is None or row.origin != "model":
        return []
    # ``changed_from`` is set by a user's change only: a model's own removal has none.
    if row.changed_from is None:
        return [_Score(sid, None)]
    changed = sorted(
        field
        for field in CORRECTABLE_FIELDS
        if row.changed_from.get(field) != getattr(row, field)
    )
    # ponytail: the ledger step inserts the measures, and the analysts step
    # can change them later; the row does not say which touched it last. Read
    # both traces if the analysts' changes need their own labels.
    trace_id = Trace(
        *trace_for(conn, capability_run_id=row.capability_run_id, component="measures_ledger")
    )
    value = "removed" if row.removed else "corrected"
    return [_Score(sid, value, trace_id, {"fields": changed})]


_READ: dict[str, Callable[[Connection, Correction], list[_Score]]] = {
    **dict.fromkeys(EVIDENCE_SCORES, _evidence),
    "toc_proposal_decision": _proposal,
    "toc_draft_edit": _draft_edit,
    "option_excluded": _option_excluded,
    "shortlist_correction": _shortlist,
    "baseline_measure_correction": _baseline_measure,
}


def undone_corrections(
    conn: Connection, task_id: uuid.UUID, event_id: uuid.UUID
) -> list[Correction]:
    """Name each scored row that one undone edit touched.

    Every Undo of a theory-of-change edit reverses one ``toc.changed`` event,
    and the event lists the rows that the edit made, changed and deleted.

    Args:
        conn: Open database connection.
        task_id: The task.
        event_id: The event that the Undo reversed.

    Returns:
        A correction for each score name of each judged document, box and
        link in the event.
    """
    payload = (
        conn.execute(
            select(event_log.c.payload).where(
                event_log.c.event_id == event_id, event_log.c.task_id == task_id
            )
        ).scalar_one_or_none()
        or {}
    )
    # A deleted document comes back as it was, and its scores were not
    # deleted with it: an Undo of a delete changes no score of a document.
    touched = {
        (entry["table"], entry["id"])
        for entry in payload.get("created") or []
        if "id" in entry
    } | {
        (entry["table"], entry["row"][_PRIMARY_KEY[entry["table"]]])
        for entry in payload.get("before") or []
        if entry.get("table") in DRAFT_TABLES
        or (entry.get("table") == "toc_item_evidence" and not entry.get("deleted"))
    }
    corrections: list[Correction] = []
    for table_name, row_id in sorted(touched):
        # ponytail: a row that never had a score gets a delete that finds
        # nothing (one logged warning each). Keep a list of written scores if
        # the warnings get in the way.
        if table_name == "toc_item_evidence":
            corrections += [
                Correction(name, uuid.UUID(row_id)) for name in EVIDENCE_SCORES
            ]
        elif table_name in DRAFT_TABLES:
            corrections.append(
                Correction("toc_draft_edit", uuid.UUID(row_id), table_name)
            )
    return corrections


def sync_corrections(
    engine: Engine,
    langfuse: Langfuse | None,
    settings: Settings,
    corrections: Iterable[Correction],
) -> None:
    """Make the Langfuse score of each corrected row say what the row says now.

    Call it after the route's transaction has committed: it reads the rows in
    a connection of its own. A failure is logged and not raised, so a score
    never fails the user's action.

    Args:
        engine: The process engine.
        langfuse: The Langfuse client, or ``None`` when tracing is off.
        settings: The application settings (``correction_scores``).
        corrections: The corrected rows.
    """
    if not settings.correction_scores or langfuse is None:
        return
    try:
        with engine.connect() as conn:
            scores = [
                (correction.name, score)
                for correction in corrections
                for score in _READ[correction.name](conn, correction)
            ]
        for name, score in scores:
            if score.value is None:
                tracing.delete_feedback_score(langfuse, score.score_id)
            else:
                tracing.score_correction(
                    langfuse,
                    score_id=score.score_id,
                    trace_id=score.trace.trace_id,
                    observation_id=score.trace.observation_id,
                    name=name,
                    value=score.value,
                    metadata=score.metadata,
                )
    except Exception as exc:  # noqa: BLE001 - the correction is safe in Postgres
        log.warning("correction_scores.failed", error=type(exc).__name__)


def corrections_after_commit(
    engine: Annotated[Engine, Depends(get_engine)],
    langfuse: Annotated[Langfuse | None, Depends(get_langfuse_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Generator[list[Correction], None, None]:
    """Collect a route's corrections and write their scores after its commit.

    **Declare this parameter before the route's connection parameter.**
    FastAPI leaves dependencies in the reverse of the order it entered them.
    Entered before ``get_conn``, this one is left after it: the code below the
    ``yield`` then runs when ``get_conn`` has committed. Entered after it, the
    scores would be read from the rows before the commit. When the route
    raises, the code below the ``yield`` does not run.

    Args:
        engine: The process engine.
        langfuse: The Langfuse client, or ``None`` when tracing is off.
        settings: The application settings (``correction_scores``).

    Yields:
        The list that the route adds its corrections to.
    """
    pending: list[Correction] = []
    yield pending
    sync_corrections(engine, langfuse, settings, pending)


#: The parameter type of a route that makes corrections. See
#: :func:`corrections_after_commit` for where to declare it.
Corrections = Annotated[list[Correction], Depends(corrections_after_commit)]
