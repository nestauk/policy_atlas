"""Authenticated replay-then-tail server-sent events for task activity."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Collection, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Annotated, Any, cast

import anyio
import structlog
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.sql.elements import ColumnElement

from policy_atlas.api import turn_text
from policy_atlas.api.auth import AuthenticatedUser
from policy_atlas.api.check_ins_read import _check_in
from policy_atlas.api.contract import (
    ArtefactSectionCardFrame,
    ArtefactSectionClaimFrame,
    ArtefactSectionCompletedFrame,
    ArtefactSectionDeltaFrame,
    ArtefactSectionRevisingFrame,
    ArtefactSectionSourcesFrame,
    ArtefactSectionStartedFrame,
    ArtefactSkeletonFrame,
    ArtefactSourceNoteFrame,
    CharacteriseThemesFrame,
    CheckinPendingFrame,
    CheckinResolvedFrame,
    LiveTheme,
    PlanUpdatedFrame,
    RunStageOut,
    RunStatus,
    RunStatusFrame,
    SearchQueryFrame,
    SectionSourceRef,
    SectionSpan,
    StageCompletedFrame,
    StageCount,
    StageFailedFrame,
    StageKey,
    StageStartedFrame,
    TaskUpdatedFrame,
    TickFrame,
    TocSketchFrame,
)
from policy_atlas.api.contract.sse import (
    AgentTurnCompletedFrame,
    AgentTurnDeltaFrame,
    AgentTurnFailedFrame,
    CheckinCompiledFrame,
    CheckinCompileFailedFrame,
    FeedbackPaperFailedFrame,
    FeedbackPaperResolvedFrame,
    OptionDesignedFrame,
    OptionDesignFailedFrame,
    PlanPatchFailedFrame,
    RunResumedFrame,
    ShortlistNoteFailedFrame,
    ShortlistNoteWrittenFrame,
    StageRestartedFrame,
    TocReviewChangedFrame,
    TocUploadFailedFrame,
    TocUploadReadFrame,
    UserRunStatusFrame,
)
from policy_atlas.api.deps import get_current_user, get_engine, get_settings
from policy_atlas.api.lifecycle import LIFECYCLE_EVENT_KINDS, both_generations
from policy_atlas.api.read_models.repository import walks_of_event_runs
from policy_atlas.api.routers.access import (
    accessible_task,
    may_read_task,
    readable_task_exists,
    trace_admin_stream_read,
)
from policy_atlas.api.routers.task_agent import plan_slot
from policy_atlas.api.settings import Settings

# Shared with the check-in read model — one vocabulary, one leak surface.
from policy_atlas.api.stage_vocabulary import (
    STAGE_COUNTS,
)
from policy_atlas.api.stage_vocabulary import (
    STAGE_PRESENTATION as _STAGE_PRESENTATION,
)
from policy_atlas.api.stage_vocabulary import (
    presentation as _presentation,
)
from policy_atlas.api.stage_vocabulary import (
    stage_for_payload as _stage,
)
from policy_atlas.api.streams import StreamRegistry, uuid_or_none
from policy_atlas.core import events, tick_store
from policy_atlas.core import run_status as statuses
from policy_atlas.core.liveness import (
    HubMessage,
    SearchQuery,
    SectionCard,
    SectionDelta,
    SectionRevising,
    SectionSources,
    SourceNote,
    SourceRef,
    ThemesFound,
    Tick,
    TocSketch,
)
from policy_atlas.core.run_status import parentless_walk
from policy_atlas.core.schema import capability_run, event_log, runs, task, task_plan
from policy_atlas.core.tick_store import StoredTick, TickReader
from policy_atlas.runtime import steering_events
from policy_atlas.runtime.capability_registry import (
    capability_of_task,
    spec_for,
    validate_plan,
)
from policy_atlas.runtime.stops import STOP_REQUESTED_EVENT
from policy_atlas.theory_of_change.review import REVIEW_FINISHED, REVIEW_STARTED

log = structlog.get_logger()

router = APIRouter(
    prefix="/api/v1/tasks",
    tags=["events"],
    dependencies=[Depends(get_current_user)],
)
#: The user stream: the status changes of the runs of every task the user owns.
user_router = APIRouter(
    prefix="/api/v1/me",
    tags=["events"],
    dependencies=[Depends(get_current_user)],
)
#: A user stream asks again for run status events written this long before its
#: last read, so a write that committed late is not missed (sent ones are skipped).
_USER_READ_MARGIN = timedelta(seconds=10)

def _snapshot(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    user_id: str,
    cursor: int,
) -> tuple[int, list[dict[str, Any]]]:
    """Authorise then read a cursor-bounded durable backlog in one connection.

    This is also the **subscribe** half of contract § 3a's SSE trace grain:
    the grade resolves through `accessible_task`, so a stream opened on the
    admin leg emits exactly one `admin_read` line for the task row here,
    and the tail emits one `admin_stream_read` per re-authorised batch after
    it. Nothing extra is logged for a caller who was entitled to the task
    anyway.
    """
    with engine.connect() as conn:
        accessible_task(conn, task_id=task_id, user_id=user_id, write=False)
        snapshot = int(
            conn.execute(
                select(func.coalesce(func.max(event_log.c.sequence), 0)).where(
                    event_log.c.task_id == task_id
                )
            ).scalar_one()
        )
        rows = _event_rows(conn, task_id=task_id, after=cursor, through=snapshot)
        return snapshot, _map_rows(conn, task_id=task_id, rows=rows, through=snapshot)


@dataclass(frozen=True)
class _Read:
    """What one read of a stream found."""

    last_sequence: int
    frames: list[dict[str, Any]]
    ticks: list[StoredTick]
    turn_texts: dict[uuid.UUID, tuple[str, str | None]]


def _read(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    user_id: str,
    access: bool,
    events_after: int | None,
    ticks_since: datetime | None,
    ticks: bool,
    turns: bool,
) -> _Read | None:
    """Re-authorise when asked, then read the next events, the changed ticks and replies.

    Contract § 5: a stream must close when its caller loses access (de-enrolment,
    a visibility flip, a project cascade, an admin revoke). When ``access`` is
    set the grade is asked again **before** anything is read, so a caller whose
    access has gone is never handed the events of the interval in which they
    lost it. The re-check resolves through ``access._read_legs``, the same legs
    as the snapshot, admin leg included.

    **Each read carries the grade too, in its own statement.** Checking first
    and reading second is two statements, and a revocation committing between
    them would still be worth one batch to the caller who just lost access. So
    the event and tick reads are gated by :func:`access.readable_task_exists`:
    the gate makes a read empty, ``may_read_task`` ends the response.

    **One trace line per admin-carried re-check**, not per frame (contract
    § 3a).

    Args:
        engine: Application engine; this runs in a worker thread.
        task_id: The task being streamed.
        user_id: The caller's token subject.
        access: Ask again whether the caller may read the task.
        events_after: Read events with a number above this; ``None`` reads none.
        ticks_since: The stream's newest tick time (see :func:`tick_store.read_rows`).
        ticks: Read the tick store.
        turns: Read the caller's Task Agent replies being written.

    Returns:
        What was read, or ``None`` when the caller's read grade has gone and
        the stream must close.
    """
    with engine.connect() as conn:
        if access:
            check = may_read_task(conn, task_id=task_id, user_id=user_id)
            if not check.allowed:
                return None
            if check.via_admin:
                trace_admin_stream_read(user_id=user_id, task_id=task_id)
        guard = readable_task_exists(task_id, user_id)
        last_sequence, frames = events_after or 0, []
        if events_after is not None:
            rows = _event_rows(
                conn, task_id=task_id, after=events_after, through=None, guard=guard
            )
            last_sequence = rows[-1]["sequence"] if rows else events_after
            frames = _map_rows(conn, task_id=task_id, rows=rows, through=None)
        stored = (
            tick_store.read_rows(conn, task_id=task_id, since=ticks_since, guard=guard)
            if ticks
            else []
        )
        # The caller's own Task Agent replies while they are written.
        texts = (
            turn_text.texts_for(conn, task_id=task_id, user_id=user_id, guard=guard)
            if turns
            else {}
        )
        return _Read(last_sequence=last_sequence, frames=frames, ticks=stored, turn_texts=texts)


def _event_rows(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    after: int,
    through: int | None,
    guard: ColumnElement[bool] | None = None,
) -> list[dict[str, Any]]:
    """Read ordered durable events in the inclusive/exclusive SSE sequence interval.

    Args:
        conn: Open database connection.
        task_id: The task whose log is read.
        after: Exclusive lower bound on the durable sequence.
        through: Inclusive upper bound, or ``None`` for "everything since".
        guard: An access predicate to AND into **this** statement, so the grade
            and the rows are decided together. The tail passes one (see
            :func:`_tail`); ``_snapshot`` does not, because it has just
            resolved the row through ``accessible_task`` in the same
            connection and nothing has been yielded yet.
    """
    statement = select(event_log).where(event_log.c.task_id == task_id).where(
        event_log.c.sequence > after
    )
    if through is not None:
        statement = statement.where(event_log.c.sequence <= through)
    if guard is not None:
        statement = statement.where(guard)
    return [dict(row._mapping) for row in conn.execute(statement.order_by(event_log.c.sequence))]


def _map_rows(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    rows: Iterable[dict[str, Any]],
    through: int | None,
) -> list[dict[str, Any]]:
    """Map allowlisted durable event rows to validated public frame models."""
    all_rows = list(rows)
    if not all_rows:
        return []
    # The full-history context exists solely for the decided-pause check, so
    # fetch it only when this batch carries a pause, and fetch decisions only.
    # An unconditional after=0 read would re-scan the whole task log
    # (large JSONB payloads included) every poll interval per client, even
    # when idle.
    decision_events: list[dict[str, Any]] = []
    if any(row["event_type"] == "steering.pause" for row in all_rows):
        decision_events = [
            row
            for row in events.read(conn, task_id, event_types=["steering.decision"])
            if through is None or row["sequence"] <= through
        ]
    frames: list[dict[str, Any]] = []
    walks = walks_of_event_runs(conn, task_id, all_rows, _STAGE_EVENT_TYPES)
    for row in all_rows:
        frames.extend(
            _frames_for_row(
                conn, task_id=task_id, row=row, all_events=decision_events, walks=walks
            )
        )
    return frames


#: The event types that map to stage frames.
_STAGE_EVENT_TYPES = frozenset(
    {
        "run.started",
        "component.completed",
        "component.failed",
        "component.skipped",
        "component.cut",
    }
)


def walk_stages(
    conn: Connection, *, task_id: uuid.UUID, walk_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[RunStageOut]]:
    """Each walk's own steps, folded from the stage frames its events map to (round 11).

    The same frames the stream sends (labels, summaries, counts, seconds), so
    an ended walk in the thread renders its rows as the live one did. An
    option search's steps name that child walk and stay with it. A walk-level
    stage without a component run (``option_searches``) names its walk in the
    payload; a completion written before round 11 does not, and belongs to
    the walk whose ``option_searches`` started most recently before it.

    Args:
        conn: Open database connection.
        task_id: The task.
        walk_ids: The walks to fold.

    Returns:
        Walk id → its steps in the order started (absent when it has none).
    """
    wanted = set(walk_ids)
    if not wanted:
        return {}
    walk_runs = select(runs.c.run_id).where(
        runs.c.task_id == task_id, runs.c.capability_run_id.in_(wanted)
    )
    rows = [
        dict(row._mapping)
        for row in conn.execute(
            select(event_log)
            .where(event_log.c.task_id == task_id)
            .where(event_log.c.event_type.in_(_STAGE_EVENT_TYPES))
            .where(or_(event_log.c.run_id.in_(walk_runs), event_log.c.run_id.is_(None)))
            .order_by(event_log.c.sequence)
        )
    ]
    folded: dict[uuid.UUID, list[RunStageOut]] = {}
    open_fan_out: uuid.UUID | None = None
    for frame in _map_rows(conn, task_id=task_id, rows=rows, through=None):
        walk = uuid_or_none(frame.get("capability_run_id"))
        if frame["stage"] == "option_searches":
            if frame["type"] == "stage.started":
                open_fan_out = walk
            elif walk is None:
                walk = open_fan_out
        if walk is None or walk not in wanted:
            continue
        entries = folded.setdefault(walk, [])
        if frame["type"] == "stage.started":
            entries.append(
                RunStageOut(
                    stage=frame["stage"],
                    label=frame["label"],
                    status="started",
                    started_at=frame["occurred_at"],
                )
            )
            continue
        if frame["type"] == "stage.restarted":
            # The cut attempt's entry goes; the stage's next start brings its fresh one.
            cut = _last_started(entries, frame["stage"])
            if cut is not None:
                del entries[cut]
            continue
        if frame["type"] == "stage.completed":
            ended = RunStageOut(
                stage=frame["stage"],
                label=frame["label"],
                status="completed",
                ended_at=frame["occurred_at"],
                summary=frame["summary"] or {},
                counts=frame["counts"] or [],
                seconds=frame["seconds"],
            )
        else:
            ended = RunStageOut(
                stage=frame["stage"],
                label=frame["label"],
                status="skipped" if frame["skipped"] else "failed",
                ended_at=frame["occurred_at"],
                summary={"reason": frame["reason"]},
            )
        open_entry = _last_started(entries, ended.stage)
        if open_entry is None:
            entries.append(ended)
        else:
            entries[open_entry] = ended.model_copy(
                update={"started_at": entries[open_entry].started_at}
            )
    return folded


def _last_started(entries: list[RunStageOut], stage: str) -> int | None:
    """The index of the stage's latest entry still ``started``, if any."""
    return next(
        (
            i
            for i in range(len(entries) - 1, -1, -1)
            if entries[i].stage == stage and entries[i].status == "started"
        ),
        None,
    )


def _frames_for_row(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    row: dict[str, Any],
    all_events: list[dict[str, Any]],
    walks: dict[uuid.UUID, uuid.UUID] | None = None,
) -> list[dict[str, Any]]:
    """Return zero or more public frames for one allowlisted event row.

    ``walks`` maps a component run to its walk (:func:`repository.walks_of_event_runs`); a
    stage frame carries that walk as ``capability_run_id`` (task 045, A3).
    """
    payload = row["payload"]
    if not isinstance(payload, dict):
        return []
    event_type = row["event_type"]
    persisted = _persisted_kwargs(row)
    # A walk-level stage with no component run of its own (the longlist
    # walk's ``option_searches``, written by the runner's fan-out and join)
    # names its walk in the payload.
    stage_walk = (
        (walks or {}).get(row["run_id"])
        if row.get("run_id") is not None
        else uuid_or_none(payload.get("capability_run_id"))
    )
    if event_type in events.RUN_STATUS_EVENTS:
        found = run_status(event_type, payload)
        if found is None:
            return []
        run_frame = RunStatusFrame(
            type="run.status", capability_run_id=found[0], status=found[1], **persisted
        )
        return [run_frame.model_dump(mode="json")]
    if event_type == "run.resumed":
        capability_run_id = uuid_or_none(payload.get("capability_run_id"))
        if capability_run_id is None:
            return []
        resumed_stage = payload.get("stage")
        known = resumed_stage in _STAGE_PRESENTATION
        return [
            RunResumedFrame(
                type="run.resumed",
                capability_run_id=capability_run_id,
                stage=cast(StageKey, resumed_stage) if known else None,
                label=_presentation(cast(StageKey, resumed_stage))[0] if known else None,
                **persisted,
            ).model_dump(mode="json")
        ]
    if event_type == "component.cut":
        stage = _stage(payload)
        if stage is None:
            return []
        return [
            StageRestartedFrame(
                type="stage.restarted", stage=stage, capability_run_id=stage_walk, **persisted
            ).model_dump(mode="json")
        ]
    if event_type == "run.started":
        stage = _stage(payload)
        if stage is None:
            return []
        label, blurb = _presentation(stage)
        stage_frame = StageStartedFrame(
            type="stage.started",
            stage=stage,
            label=label,
            blurb=blurb,
            capability_run_id=stage_walk,
            **persisted,
        )
        return [stage_frame.model_dump(mode="json")]
    if event_type == "component.completed":
        stage = _stage(payload)
        if stage is None:
            return []
        label, _ = _presentation(stage)
        summary = _summary(payload)
        return [
            StageCompletedFrame(
                type="stage.completed",
                stage=stage,
                label=label,
                summary=summary,
                seconds=_seconds(conn, task_id=task_id, row=row, payload=payload),
                counts=[
                    StageCount(value=int(summary[key]), noun=noun)
                    for key, noun in STAGE_COUNTS.get(stage, ())
                    if isinstance(summary.get(key), int | float)
                ],
                capability_run_id=stage_walk,
                **persisted,
            ).model_dump(mode="json")
        ]
    if event_type in {"component.failed", "component.skipped"}:
        stage = _stage(payload)
        if stage is None:
            return []
        label, _ = _presentation(stage)
        reason = (
            payload.get("reason")
            if event_type == "component.skipped"
            else payload.get("error")
        )
        return [
            StageFailedFrame(
                type="stage.failed",
                stage=stage,
                label=label,
                reason=str(reason or "The stage did not complete."),
                skipped=event_type == "component.skipped",
                capability_run_id=stage_walk,
                **persisted,
            ).model_dump(mode="json")
        ]
    if event_type == "artefact.skeleton":
        try:
            return [
                ArtefactSkeletonFrame(
                    type="artefact.skeleton", **payload, **persisted
                ).model_dump(mode="json")
            ]
        except (TypeError, ValueError):
            return []
    if event_type == "artefact.section_started":
        try:
            return [
                ArtefactSectionStartedFrame(
                    type="artefact.section_started", **payload, **persisted
                ).model_dump(mode="json")
            ]
        except (TypeError, ValueError):
            return []
    if event_type == "artefact.section_completed":
        try:
            return [
                ArtefactSectionCompletedFrame(
                    type="artefact.section_completed", **payload, **persisted
                ).model_dump(mode="json")
            ]
        except (TypeError, ValueError):
            return []
    if event_type == "steering.pause":
        decided = _is_decided_pause(row, all_events)
        try:
            check_in = _check_in(row, decided=decided)
        except LookupError:
            return []
        checkin_frame = CheckinPendingFrame(
            type="checkin.pending", check_in=check_in, **persisted
        )
        return [checkin_frame.model_dump(mode="json")]
    if event_type == "steering.decision":
        frames = _decision_frames(conn, task_id=task_id, payload=payload, persisted=persisted)
        return [frame.model_dump(mode="json") for frame in frames]
    if event_type == "plan.approved":
        plan_frame = _plan_frame(conn, task_id=task_id, payload=payload, persisted=persisted)
        return [plan_frame.model_dump(mode="json")] if plan_frame is not None else []
    job_frame = _JOB_FRAMES.get(event_type)
    if job_frame is not None:
        try:
            return [job_frame(type=event_type, **payload, **persisted).model_dump(mode="json")]
        except (TypeError, ValueError):
            return []
    if event_type in (REVIEW_STARTED, REVIEW_FINISHED):
        code, message = payload.get("code"), payload.get("message")
        return [
            TocReviewChangedFrame(
                type="toc.review_changed",
                reviewing=event_type == REVIEW_STARTED,
                code=code if isinstance(code, str) else None,
                message=message if isinstance(message, str) else None,
                **persisted,
            ).model_dump(mode="json")
        ]
    if event_type == STOP_REQUESTED_EVENT:
        # A stop asked for in one view: the others re-read the task.
        return [TaskUpdatedFrame(type="task.updated", **persisted).model_dump(mode="json")]
    # Both generations: rows written before the project-to-task rename say
    # `project.*`.
    if event_type in both_generations(*LIFECYCLE_EVENT_KINDS):
        task_frame = _task_frame(
            conn,
            task_id=task_id,
            event_type=event_type,
            payload=payload,
            persisted=persisted,
        )
        return [task_frame.model_dump(mode="json")]
    return []


#: The result and failure events of work a route answered 202 for; each event's
#: payload holds its frame's fields.
_JOB_FRAMES: dict[str, type[BaseModel]] = {
    "agent_turn.completed": AgentTurnCompletedFrame,
    "agent_turn.failed": AgentTurnFailedFrame,
    "plan.patch_failed": PlanPatchFailedFrame,
    "checkin.compiled": CheckinCompiledFrame,
    "checkin.compile_failed": CheckinCompileFailedFrame,
    "option.designed": OptionDesignedFrame,
    "option.design_failed": OptionDesignFailedFrame,
    "toc.upload_read": TocUploadReadFrame,
    "toc.upload_failed": TocUploadFailedFrame,
    "feedback.paper_resolved": FeedbackPaperResolvedFrame,
    "feedback.paper_failed": FeedbackPaperFailedFrame,
    "shortlist.note_written": ShortlistNoteWrittenFrame,
    "shortlist.note_failed": ShortlistNoteFailedFrame,
}

#: A run status event and the status it sets; ``run.finished`` carries its own.
_RUN_STATUS_OF = {
    "run.queued": "queued",
    "run.opened": "running",
    "run.parked": "paused",
    "run.interrupted": "interrupted",
    # The claim IS the durable paused→running transition of a boundary
    # continuation — without this frame, replay and the live store show a
    # continuing walk as still paused (live-check finding).
    "continuation.claimed": "running",
    # A run a deploy handed back runs again (read by the person's stream of runs).
    "run.resumed": "running",
}


def run_status(event_type: str, payload: dict[str, Any]) -> tuple[uuid.UUID, RunStatus] | None:
    """The run and the status a run status event sets, or ``None`` for a malformed row.

    Args:
        event_type: One of :data:`events.RUN_STATUS_EVENTS`.
        payload: The event's payload.

    Returns:
        ``(capability_run_id, status)``.
    """
    capability_run_id = uuid_or_none(payload.get("capability_run_id"))
    status = _RUN_STATUS_OF.get(event_type, payload.get("status"))
    if capability_run_id is None or status not in statuses.ALL:
        return None
    return capability_run_id, cast(RunStatus, status)


def _persisted_kwargs(row: dict[str, Any]) -> dict[str, Any]:
    """Extract the common persisted-frame fields from one event row."""
    return {"sequence": row["sequence"], "occurred_at": row["occurred_at"]}


def _summary(payload: dict[str, Any]) -> dict[str, int | float | str]:
    """Keep only scalar terminal counts; never expose nested raw component payloads.

    ``already_in_store`` (the full-text stage's documents linked from the shared
    document store) stays in the stored counts but out of the public summary
    (task 057, G6: owner 2026-11-03, "hide it").
    """
    hidden = {
        "component", "registry_component", "plan_id", "plan_version", "session_id",
        "already_in_store", "capability_run_id",
        # The runner's stamp names the frame's stage; it is no count.
        "stage",
    }
    summary: dict[str, int | float | str] = {
        key: value
        for key, value in payload.items()
        if key not in hidden
        and isinstance(value, (int, float, str))
        and not isinstance(value, bool)
    }
    # Search-loop round index is nested under ``search`` today; flatten it
    # so the running card can label Searching (Round 2) without seeing the
    # raw component payload.
    if "round_index" not in summary:
        for value in payload.values():
            if isinstance(value, dict):
                round_index = value.get("round_index")
                if isinstance(round_index, int):
                    summary["round_index"] = round_index
                    break
    return summary


def _seconds(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    row: dict[str, Any],
    payload: dict[str, Any],
) -> float | None:
    """Return a stage's seconds: the terminal payload's time first, else its timing row.

    The runner puts ``wall_clock_s`` on ``component.completed`` (task 058, N5),
    so a live tail has the time before the later ``component.timing`` row
    lands. Older rows without it fall back to that timing row.
    """
    wall_clock = payload.get("wall_clock_s")
    if isinstance(wall_clock, int | float) and not isinstance(wall_clock, bool):
        return float(wall_clock)
    run_id = row.get("run_id")
    if not isinstance(run_id, uuid.UUID):
        return None
    timing = conn.execute(
        select(event_log.c.payload)
        .where(event_log.c.task_id == task_id)
        .where(event_log.c.run_id == run_id)
        .where(event_log.c.event_type == "component.timing")
        .order_by(event_log.c.sequence.asc())
        .limit(1)
    ).scalar_one_or_none()
    if not isinstance(timing, dict):
        return None
    seconds = timing.get("wall_clock_s")
    if isinstance(seconds, int | float) and not isinstance(seconds, bool):
        return float(seconds)
    return None


def _is_decided_pause(pause: dict[str, Any], all_events: list[dict[str, Any]]) -> bool:
    """Determine whether the pause has a later decision for the same walk."""
    payload = pause["payload"]
    if not isinstance(payload, dict):
        return False
    capability_run_id = payload.get("capability_run_id")
    return any(
        event["event_type"] == "steering.decision"
        and event["sequence"] > pause["sequence"]
        and isinstance(event["payload"], dict)
        and event["payload"].get("capability_run_id") == capability_run_id
        for event in all_events
    )


def _decision_frames(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    payload: dict[str, Any],
    persisted: dict[str, Any],
) -> list[CheckinResolvedFrame | PlanUpdatedFrame]:
    """Map a decision and, when it created one, its superseding plan version."""
    check_in_id = uuid_or_none(payload.get("check_in_id"))
    # Steering decisions identify the preceding pause by capability walk rather
    # than duplicating its event id. Resolve that relationship deterministically.
    if check_in_id is None:
        capability_run_id = payload.get("capability_run_id")
        pause = conn.execute(
            select(event_log.c.event_id)
            .where(event_log.c.task_id == task_id)
            .where(event_log.c.event_type == "steering.pause")
            .where(event_log.c.sequence < cast(int, persisted["sequence"]))
            .order_by(event_log.c.sequence.desc())
        ).mappings().all()
        for candidate in pause:
            event_payload = conn.execute(
                select(event_log.c.payload).where(event_log.c.event_id == candidate["event_id"])
            ).scalar_one()
            if (
                isinstance(event_payload, dict)
                and event_payload.get("capability_run_id") == capability_run_id
            ):
                check_in_id = candidate["event_id"]
                break
    if check_in_id is None:
        return []
    response = payload.get("interpreted_action")
    # Rows written before the orchestrator-to-agent rename carry the old actor
    # word; the set below would drop them.
    decided_by = steering_events.canonical_actor(payload.get("decided_by"))
    frame: list[CheckinResolvedFrame | PlanUpdatedFrame] = [
        CheckinResolvedFrame(
            type="checkin.resolved",
            check_in_id=check_in_id,
            response=(
                response if isinstance(response, dict) else {"response": payload.get("response")}
            ),
            decided_by=(
                cast(Any, decided_by)
                if decided_by in {"user", "agent", "standing_default"}
                else None
            ),
            **persisted,
        )
    ]
    if (
        payload.get("response") in {"adjust", "mode_change"}
        or payload.get("rerun_mode") is not None
    ):
        version = payload.get("plan_version")
        if isinstance(version, int):
            plan_frame = _plan_frame(
                conn,
                task_id=task_id,
                payload={"version": version + 1},
                persisted=persisted,
            )
            if plan_frame is not None:
                frame.append(plan_frame)
    return frame


def _plan_frame(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    payload: dict[str, Any],
    persisted: dict[str, Any],
) -> PlanUpdatedFrame | None:
    """Load the versioned plan row and task it through the public contract."""
    version = payload.get("version")
    if not isinstance(version, int):
        return None
    row = conn.execute(
        select(task_plan)
        .where(task_plan.c.task_id == task_id)
        .where(task_plan.c.version == version)
    ).mappings().one_or_none()
    if row is None or not isinstance(row["payload"], dict):
        return None
    capability = capability_of_task(conn, task_id)
    validated = validate_plan(capability, row["payload"])
    # A scoping plan travels on its own field; the other is null.
    draft = spec_for(capability).task_agent.draft_from_plan(validated)
    return PlanUpdatedFrame(
        type="plan.updated",
        **plan_slot(draft),
        version=version,
        job_id=uuid_or_none(payload.get("job_id")),
        **persisted,
    )


def _task_frame(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    event_type: str,
    payload: dict[str, Any],
    persisted: dict[str, Any],
) -> TaskUpdatedFrame:
    """Project a lifecycle audit event without leaking its actor or old values.

    A sharing flip carries no row field the frame names, so it projects as a
    bare ``task.updated`` (the client re-reads the task).
    """
    del conn, task_id
    if event_type in both_generations("renamed"):
        name = payload.get("name_to")
        return TaskUpdatedFrame(
            type="task.updated", name=name if isinstance(name, str) else None, **persisted
        )
    if event_type in both_generations("archived"):
        return TaskUpdatedFrame(type="task.updated", status="archived", **persisted)
    return TaskUpdatedFrame(type="task.updated", **persisted)


def _encode_frame(frame: dict[str, Any]) -> str:
    """Serialize one validated persisted SSE frame with the protocol envelope."""
    payload = json.dumps(frame, separators=(",", ":"))
    return f"id: {frame['sequence']}\nevent: {frame['type']}\ndata: {payload}\n\n"


def _encode_ephemeral(message: HubMessage) -> str:
    """Serialize a validated ephemeral frame without an SSE id line."""
    if isinstance(message, Tick):
        stage = (
            cast(StageKey | None, message.stage)
            if message.stage in _STAGE_PRESENTATION
            else None
        )
        frame: (
            TickFrame
            | ArtefactSectionDeltaFrame
            | ArtefactSectionRevisingFrame
            | ArtefactSectionSourcesFrame
            | ArtefactSectionClaimFrame
            | ArtefactSectionCardFrame
            | ArtefactSourceNoteFrame
            | SearchQueryFrame
            | CharacteriseThemesFrame
            | TocSketchFrame
        ) = (
            TickFrame(
                type="tick",
                stage=stage,
                activity=message.activity,
                done=message.done,
                total=message.total,
                unit=message.unit,
                section=message.section,
                heartbeat=message.heartbeat,
                capability_run_id=message.run_id,
                occurred_at=message.occurred_at,
            )
        )
    elif isinstance(message, SectionDelta):
        frame = ArtefactSectionDeltaFrame(
            type="artefact.section_delta",
            index=message.index,
            text=message.text,
            mode=message.mode,
            occurred_at=message.occurred_at,
            attempt=message.attempt,
            start=message.start,
        )
    elif isinstance(message, SectionRevising):
        frame = ArtefactSectionRevisingFrame(
            type="artefact.section_revising",
            index=message.index,
            spans=[SectionSpan(start=start, end=end) for start, end in message.spans],
            occurred_at=message.occurred_at,
        )
    elif isinstance(message, SectionSources):
        frame = ArtefactSectionSourcesFrame(
            type="artefact.section_sources",
            index=message.index,
            sources=_source_refs(message.sources),
            occurred_at=message.occurred_at,
        )
    elif isinstance(message, SectionCard):
        frame = ArtefactSectionCardFrame(
            type="artefact.section_card",
            index=message.index,
            title=message.title,
            prose=message.prose,
            occurred_at=message.occurred_at,
        )
    elif isinstance(message, SourceNote):
        frame = ArtefactSourceNoteFrame(
            type="artefact.source_note",
            source_id=message.source_id,
            title=message.title,
            note=message.note,
            occurred_at=message.occurred_at,
        )
    elif isinstance(message, SearchQuery):
        frame = SearchQueryFrame(
            type="search.query",
            backend=message.backend,
            query=message.query,
            kind=message.kind,
            results=message.results,
            occurred_at=message.occurred_at,
        )
    elif isinstance(message, ThemesFound):
        frame = CharacteriseThemesFrame(
            type="characterise.themes",
            stage=message.stage,
            themes=[
                LiveTheme(label=label, description=description)
                for label, description in message.themes
            ],
            occurred_at=message.occurred_at,
        )
    elif isinstance(message, TocSketch):
        frame = TocSketchFrame.model_validate(
            {
                "type": "toc.sketch",
                "boxes": [
                    {"key": key, "layer": layer, "text": text}
                    for key, layer, text in message.boxes
                ],
                "links": [
                    {"key": key, "source": source, "target": target}
                    for key, source, target in message.links
                ],
                "occurred_at": message.occurred_at,
            }
        )
    else:
        frame = ArtefactSectionClaimFrame(
            type="artefact.section_claim",
            index=message.index,
            start=message.start,
            end=message.end,
            sources=_source_refs(message.sources),
            occurred_at=message.occurred_at,
        )
    return f"event: {frame.type}\ndata: {frame.model_dump_json()}\n\n"


class _ReplyReader:
    """Sends a Task Agent reply's text only when it changed since this stream last sent it."""

    def __init__(self) -> None:
        self._sent: dict[uuid.UUID, str] = {}

    def lines(self, texts: dict[uuid.UUID, tuple[str, str | None]]) -> Iterator[str]:
        """Encoded ``agent_turn.delta`` frames for the replies that grew."""
        for client_turn_id, (text, label) in texts.items():
            if self._sent.get(client_turn_id) == text:
                continue
            self._sent[client_turn_id] = text
            frame = AgentTurnDeltaFrame(
                type="agent_turn.delta", client_turn_id=client_turn_id, text=text, label=label
            )
            yield f"event: agent_turn.delta\ndata: {frame.model_dump_json()}\n\n"


def _ephemeral_lines(messages: Iterable[HubMessage]) -> Iterator[str]:
    """Encode each ephemeral message, skipping one that cannot be encoded.

    The hub remembers what it sent, so one bad message would otherwise close
    every reader's stream on every reconnect. The skip logs the message's
    type only, never its text.
    """
    for message in messages:
        try:
            yield _encode_ephemeral(message)
        except ValueError:
            # Pydantic's serialisation error and UnicodeEncodeError are both
            # ValueErrors (a lone surrogate raises either).
            log.warning("api.sse_ephemeral_skipped", message_type=type(message).__name__)


def _source_refs(sources: tuple[SourceRef, ...]) -> list[SectionSourceRef]:
    """Name each ``(source_id, title)`` pair as the frame carries it."""
    return [SectionSourceRef(source_id=source_id, title=title) for source_id, title in sources]


@router.get("/{task_id}/events")
async def stream_events(
    task_id: uuid.UUID,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
    cursor: Annotated[int, Query(ge=0)] = 0,
) -> StreamingResponse:
    """Stream a read-graded durable replay, then the task's events and live progress.

    The replay is authorised once by ``_snapshot`` and ends with the comment
    line ``: replay.done``. After it the stream reads the database only when
    there is something to read: a notice names the task (a new event, live
    progress, or a change of access), or the slow timer
    (``stream_slow_seconds``) passes, the net for a lost notice. With notices
    off it reads on the short timer (``sse_poll_interval_seconds``), as before.
    The stream keeps its last access verdict and asks the database again on
    an access notice and on each timer read; every frame, ticks included, is
    sent only while that verdict allows it, and each read is also gated by the
    access predicate in the same statement. The response ends normally when
    access is gone (contract § 5) or the process is stopping.

    Raises:
        StreamLimit: The caller already holds the most streams allowed on this
            process (answered 429 with ``Retry-After``).
    """
    registry: StreamRegistry = request.app.state.streams
    waker = registry.open(task_id=task_id, user_id=user.user_id)
    try:
        snapshot, replay = await anyio.to_thread.run_sync(
            partial(_snapshot, engine, task_id=task_id, user_id=user.user_id, cursor=cursor)
        )
    except BaseException:
        registry.close(waker)
        raise
    # With notices on, the timer is the net; with them off, the short read timer.
    timer = settings.stream_slow_seconds if settings.events_notify else (
        settings.sse_poll_interval_seconds
    )

    async def body() -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        next_sequence = max(snapshot + 1, cursor + 1)
        last_heartbeat = last_full_read = loop.time()
        ticks = TickReader()
        replies = _ReplyReader()
        try:
            for frame in replay:
                yield _encode_frame(frame)
            first = await anyio.to_thread.run_sync(
                partial(
                    _read,
                    engine,
                    task_id=task_id,
                    user_id=user.user_id,
                    access=False,
                    events_after=None,
                    ticks_since=None,
                    ticks=True,
                    turns=True,
                )
            )
            for line in _ephemeral_lines(ticks.messages(first.ticks if first else [])):
                yield line
            for line in replies.lines(first.turn_texts if first else {}):
                yield line
            yield ": replay.done\n\n"
            while True:
                now = loop.time()
                await waker.wait(
                    max(
                        0.0,
                        min(
                            timer - (now - last_full_read),
                            settings.sse_heartbeat_seconds - (now - last_heartbeat),
                        ),
                    )
                )
                if waker.closing:
                    log.info("api.sse_stopping", task_id=str(task_id))
                    return
                read_events, read_ticks, read_turns, check_access = waker.take()
                now = loop.time()
                if now - last_full_read >= timer:
                    read_events = read_ticks = read_turns = check_access = True
                    last_full_read = now
                if read_events or read_ticks or read_turns or check_access:
                    batch = await anyio.to_thread.run_sync(
                        partial(
                            _read,
                            engine,
                            task_id=task_id,
                            user_id=user.user_id,
                            access=check_access,
                            events_after=next_sequence - 1 if read_events else None,
                            ticks_since=ticks.since,
                            ticks=read_ticks,
                            turns=read_turns,
                        )
                    )
                    # Access gone. Ending the generator completes the HTTP
                    # response and the client sees a normal close; the
                    # protocol carries no error frame.
                    if batch is None:
                        log.info("api.sse_revoked", task_id=str(task_id))
                        return
                    # Durable rows first: a run's ``run.opened`` and its first
                    # ticks can share a read, and a tick ahead of it would be
                    # dropped as another walk's.
                    for frame in batch.frames:
                        yield _encode_frame(frame)
                    for line in _ephemeral_lines(ticks.messages(batch.ticks)):
                        yield line
                    for line in replies.lines(batch.turn_texts):
                        yield line
                    next_sequence = batch.last_sequence + 1 if read_events else next_sequence
                now = loop.time()
                if now - last_heartbeat >= settings.sse_heartbeat_seconds:
                    yield ": keep-alive\n\n"
                    last_heartbeat = now
        finally:
            registry.close(waker)
            log.debug("api.sse_closed", task_id=str(task_id))

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )


@user_router.get("/events")
async def stream_user_events(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> StreamingResponse:
    """Stream the status of the runs of every task the user owns.

    On connect, one ``run.status`` frame (:class:`UserRunStatusFrame`) for
    each run (a parentless walk) that is queued, running or paused, and the
    comment line ``: replay.done``; then one frame for each change. No cursor.
    The stream reads when a run status notice names the user, and on the slow
    timer (the short timer with notices off). Access to each task is checked
    before each frame: the verdict is kept and asked again on an access notice
    for the user or the task, and on each timer read.

    Raises:
        StreamLimit: The caller already holds the most streams allowed on this
            process (answered 429 with ``Retry-After``).
    """
    registry: StreamRegistry = request.app.state.streams
    waker = registry.open(task_id=None, user_id=user.user_id)
    timer = (
        settings.stream_slow_seconds
        if settings.events_notify
        else settings.sse_poll_interval_seconds
    )

    async def body() -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        last_heartbeat = last_full_read = loop.time()
        seen: dict[uuid.UUID, datetime] = {}
        verdicts: dict[uuid.UUID, bool] = {}
        since = datetime.now(UTC)
        try:
            frames = await anyio.to_thread.run_sync(
                partial(_user_runs_now, engine, user_id=user.user_id, verdicts=verdicts)
            )
            for frame in frames:
                yield _encode_user_frame(frame)
            # Also the response's first bytes: the server sends its headers then.
            yield ": replay.done\n\n"
            while True:
                now = loop.time()
                await waker.wait(
                    max(
                        0.0,
                        min(
                            timer - (now - last_full_read),
                            settings.sse_heartbeat_seconds - (now - last_heartbeat),
                        ),
                    )
                )
                if waker.closing:
                    return
                read_events, _ticks, _turns, check_access = waker.take()
                now = loop.time()
                if now - last_full_read >= timer:
                    read_events = check_access = True
                    last_full_read = now
                if check_access:
                    verdicts.clear()
                if read_events:
                    started = datetime.now(UTC)
                    frames = await anyio.to_thread.run_sync(
                        partial(
                            _user_changes,
                            engine,
                            user_id=user.user_id,
                            since=since - _USER_READ_MARGIN,
                            seen=seen,
                            verdicts=verdicts,
                        )
                    )
                    for frame in frames:
                        yield _encode_user_frame(frame)
                    since = started
                    for event_id, at in list(seen.items()):
                        if at < since - _USER_READ_MARGIN:
                            del seen[event_id]
                now = loop.time()
                if now - last_heartbeat >= settings.sse_heartbeat_seconds:
                    yield ": keep-alive\n\n"
                    last_heartbeat = now
        finally:
            registry.close(waker)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )


def _encode_user_frame(frame: UserRunStatusFrame) -> str:
    """Serialize a user-stream frame (no ``id:`` line: the user stream has no cursor)."""
    return f"event: {frame.type}\ndata: {frame.model_dump_json()}\n\n"


def _may_read(
    conn: Connection, *, task_id: uuid.UUID, user_id: str, verdicts: dict[uuid.UUID, bool]
) -> bool:
    """The kept access verdict for one task, asked again when it was cleared."""
    if task_id not in verdicts:
        verdicts[task_id] = may_read_task(conn, task_id=task_id, user_id=user_id).allowed
    return verdicts[task_id]


def _user_runs_now(
    engine: Engine, *, user_id: str, verdicts: dict[uuid.UUID, bool]
) -> list[UserRunStatusFrame]:
    """One frame for each queued, running or paused run of the tasks the user owns."""
    read_at = datetime.now(UTC)
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                capability_run.c.task_id,
                capability_run.c.capability_run_id,
                capability_run.c.capability,
                capability_run.c.status,
            )
            .join(task, task.c.task_id == capability_run.c.task_id)
            .where(task.c.owner_user_id == user_id)
            .where(parentless_walk())
            .where(capability_run.c.status.in_(statuses.ACTIVE))
            .order_by(capability_run.c.started_at)
        ).all()
        return [
            UserRunStatusFrame(
                type="run.status",
                task_id=row.task_id,
                capability_run_id=row.capability_run_id,
                capability=row.capability,
                status=cast(RunStatus, row.status),
                occurred_at=read_at,
            )
            for row in rows
            if _may_read(conn, task_id=row.task_id, user_id=user_id, verdicts=verdicts)
        ]


def _user_changes(
    engine: Engine,
    *,
    user_id: str,
    since: datetime,
    seen: dict[uuid.UUID, datetime],
    verdicts: dict[uuid.UUID, bool],
) -> list[UserRunStatusFrame]:
    """The run status events of the user's tasks since ``since`` not sent yet, as frames.

    Only parentless runs; each event once (``seen`` keeps the ids sent).
    """
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                event_log.c.event_id,
                event_log.c.task_id,
                event_log.c.event_type,
                event_log.c.payload,
                event_log.c.occurred_at,
            )
            .join(task, task.c.task_id == event_log.c.task_id)
            .where(task.c.owner_user_id == user_id)
            .where(event_log.c.event_type.in_(events.USER_STATUS_EVENTS))
            .where(event_log.c.occurred_at > since)
            .order_by(event_log.c.occurred_at, event_log.c.sequence)
        ).all()
        changes: list[tuple[uuid.UUID, uuid.UUID, RunStatus, datetime]] = []
        for row in rows:
            if row.event_id in seen or not isinstance(row.payload, dict):
                continue
            seen[row.event_id] = row.occurred_at
            found = run_status(row.event_type, row.payload)
            if found is not None:
                changes.append((row.task_id, found[0], found[1], row.occurred_at))
        if not changes:
            return []
        parentless = {
            row.capability_run_id: row.capability
            for row in conn.execute(
                select(capability_run.c.capability_run_id, capability_run.c.capability)
                .where(capability_run.c.capability_run_id.in_({run for _, run, _, _ in changes}))
                .where(parentless_walk())
            )
        }
        return [
            UserRunStatusFrame(
                type="run.status",
                task_id=task_id,
                capability_run_id=run_id,
                capability=parentless[run_id],
                status=status,
                occurred_at=occurred_at,
            )
            for task_id, run_id, status, occurred_at in changes
            if run_id in parentless
            and _may_read(conn, task_id=task_id, user_id=user_id, verdicts=verdicts)
        ]
