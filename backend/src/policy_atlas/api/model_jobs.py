"""Model calls that a route answers at once (HTTP 202) and runs afterwards in this process.

A route that would otherwise wait minutes for a model checks its input, stores a
job (a ``model_job`` row, or for a Task Agent turn its transcript row), answers
202 with the job's id, and hands the work to the API process's thread pool. When
the work ends, its result or its failure is written as an event on the task's log
in the same transaction that ends the job, so every API process and every open
stream learns of it through the usual notice.

Each stored job names the process that runs it (``owner_process``, the id of that
process's row in ``worker``). A process that stops cleanly finishes its jobs
before it removes its row. A process that dies leaves its jobs pending: the sweep
(:func:`sweep_lost`), run by every API process on a timer, ends each job whose
process has no live heartbeat with its kind's failure event, so the browser is
told and never waits for ever.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import structlog
from fastapi import HTTPException
from sqlalchemy import and_, exists, func, insert, select, update
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core import events, tracing
from policy_atlas.core.schema import model_job, task_agent_transcript, worker
from policy_atlas.theory_of_change.review import REVIEW_FINISHED

if TYPE_CHECKING:
    from policy_atlas.runtime.worker import Worker

log = structlog.get_logger()

JobKind = Literal[
    "compile", "plan_patch", "review", "option_design", "upload", "paper_lookup", "shortlist_note"
]

#: Jobs one process runs at once. They wait on a model, not on this machine;
#: more wait in the pool's queue.
WORKERS = 16

#: The error code of a job whose process stopped before it ended.
LOST = "lost"

@dataclass(frozen=True)
class _Kind:
    """How a job of one kind ends on the task's log.

    Attributes:
        done: The event written when it ends well, or ``None`` when the work
            writes its own.
        failed: The event written when it fails.
        subject: The payload field that names the job's ``subject_id``, for
            the kinds that have one.
        result_in_event: Whether its stored result goes in the success event:
            only when every reader of the task may see it.
        bare: Whether its events carry no job id or result, only a failure's
            code and message (the review's).
    """

    done: str | None
    failed: str
    subject: str | None = None
    result_in_event: bool = False
    bare: bool = False


_KINDS: dict[str, _Kind] = {
    "compile": _Kind("checkin.compiled", "checkin.compile_failed", subject="check_in_id"),
    "plan_patch": _Kind(None, "plan.patch_failed"),
    "review": _Kind(REVIEW_FINISHED, REVIEW_FINISHED, bare=True),
    "option_design": _Kind("option.designed", "option.design_failed", result_in_event=True),
    "upload": _Kind(
        "toc.upload_read", "toc.upload_failed", subject="upload_id", result_in_event=True
    ),
    "paper_lookup": _Kind(
        "feedback.paper_resolved", "feedback.paper_failed", subject="feedback_event_id"
    ),
    "shortlist_note": _Kind(
        "shortlist.note_written", "shortlist.note_failed", result_in_event=True
    ),
}
AGENT_TURN_COMPLETED = "agent_turn.completed"
AGENT_TURN_FAILED = "agent_turn.failed"


def _for_the_person(exc: BaseException) -> bool:
    """Whether an exception is one of this API's own errors, written for the person.

    Only these carry a ``code`` and ``message`` a failure frame may show. Any
    other exception's attributes are not trusted: a model provider's error
    (``openai.APIError``) carries the provider's own code and text, which can
    name cloud roles and account ids.
    """
    # Imported here: these modules import this one, directly or through the app.
    from policy_atlas.api.app import ApiCapacity, ApiConflict, ApiNotFound, ApiUnprocessable
    from policy_atlas.api.assessment_start import AssessmentRefused
    from policy_atlas.api.longlist_start import LonglistRefused
    from policy_atlas.api.missing_paper import LookupUnavailable
    from policy_atlas.api.run_queue import RunRefused
    from policy_atlas.api.toc_start import TocRefused
    from policy_atlas.core.uploads import UploadRefused
    from policy_atlas.theory_of_change.edits import EditRefused

    return isinstance(
        exc,
        ApiConflict
        | ApiUnprocessable
        | ApiNotFound
        | ApiCapacity
        | EditRefused
        | UploadRefused
        | RunRefused
        | LonglistRefused
        | TocRefused
        | AssessmentRefused
        | LookupUnavailable,
    )


def error_code(exc: BaseException) -> str:
    """The short code a failure frame carries for an exception.

    Args:
        exc: What the work raised.

    Returns:
        The code of one of the API's own errors written for the person (see
        :func:`_for_the_person`), ``not_found`` for a missing row, ``invalid``
        for a refused input, else ``model_failed``.
    """
    code = getattr(exc, "code", None)
    if _for_the_person(exc) and isinstance(code, str) and code:
        return code
    if isinstance(exc, HTTPException) and exc.status_code >= 500:
        return "model_failed"
    if isinstance(exc, HTTPException) and exc.status_code == 404:
        return "not_found"
    if isinstance(exc, HTTPException | ValueError):
        return "invalid"
    if isinstance(exc, LookupError):
        return "not_found"
    return "model_failed"


def error_message(exc: BaseException) -> str | None:
    """The message a failure frame carries: what the API's error answer says for it.

    Args:
        exc: What the work raised.

    Returns:
        The message of one of the API's own errors written for the person, an
        HTTP exception's message as the error answer shows it, else ``None``
        (the browser shows its own sentence).
    """
    from policy_atlas.api.app import http_error_message  # the app imports this module

    message = getattr(exc, "message", None)
    if _for_the_person(exc) and isinstance(message, str) and message:
        return message
    if isinstance(exc, HTTPException):
        return http_error_message(exc)
    return None


def _event_payload(
    row: Any, *, code: str | None, message: str | None, result: dict[str, Any] | None
) -> dict[str, Any]:
    kind = _KINDS[row.kind]
    if kind.bare:
        return {} if code is None else {"code": code, "message": message}
    payload: dict[str, Any] = {"job_id": str(row.job_id)}
    if row.subject_id is not None and kind.subject is not None:
        payload[kind.subject] = str(row.subject_id)
    if code is not None:
        payload["code"] = code
        payload["message"] = message
    elif kind.result_in_event and result is not None:
        payload.update(result)
    return payload


def new_executor() -> ThreadPoolExecutor:
    """The API process's pool for jobs; the process shuts it down, waiting, when it stops."""
    return ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="policy-atlas-job")


def create(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    kind: JobKind,
    caller: str,
    owner_process: uuid.UUID,
    subject_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Store a pending job and commit it, so it exists before the route answers.

    Args:
        engine: Database engine.
        task_id: The task the job belongs to.
        kind: ``compile``, ``plan_patch``, ``review``, ``option_design``, ``upload``,
            ``paper_lookup`` or ``shortlist_note``.
        caller: The user id that asked.
        owner_process: The id of the process that will run it.
        subject_id: The check-in a compile is for, the upload a read is for, or
            the missing-paper record a lookup is for.
        job_id: The job's id, when the work needs it before the job starts;
            a new one by default.

    Returns:
        The new job's id.
    """
    job_id = job_id or uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            insert(model_job).values(
                job_id=job_id,
                task_id=task_id,
                kind=kind,
                status="pending",
                caller=caller,
                owner_process=owner_process,
                subject_id=subject_id,
            )
        )
    return job_id


def finish(
    conn: Connection,
    job_id: uuid.UUID,
    *,
    result: dict[str, Any] | None = None,
    code: str | None = None,
    message: str | None = None,
) -> bool:
    """End a pending job and write its event; a job already ended is left alone.

    Args:
        conn: A connection inside the caller's transaction.
        job_id: The job.
        result: What the work produced (stored on the row), for a success.
            An option design's, an upload read's or a shortlist note's result
            also goes in the success event, whose frame every reader of the task sees.
        code: The failure code; set means the job failed.
        message: The failure's message for the person (none for a lost job).

    Returns:
        Whether this call ended the job.
    """
    row = conn.execute(
        update(model_job)
        .where(model_job.c.job_id == job_id, model_job.c.status == "pending")
        .values(
            status="failed" if code is not None else "completed",
            result=result,
            error_code=code,
            finished_at=func.now(),
        )
        .returning(
            model_job.c.job_id, model_job.c.task_id, model_job.c.kind, model_job.c.subject_id
        )
    ).one_or_none()
    if row is None:
        return False
    kind = _KINDS[row.kind]
    event_type = kind.failed if code is not None else kind.done
    if event_type is not None:
        events.append(
            conn,
            task_id=row.task_id,
            run_id=None,
            event_type=event_type,
            payload=_event_payload(row, code=code, message=message, result=result),
        )
    return True


def run(engine: Engine, job_id: uuid.UUID, work: Callable[[], dict[str, Any] | None]) -> None:
    """Run a job's work and end the job with its result or its failure.

    Args:
        engine: Database engine.
        job_id: The stored job.
        work: The model call and whatever it writes; returns the result to store.
    """
    try:
        result = work()
    except Exception as exc:  # noqa: BLE001 - every failure is reported on the stream
        code = error_code(exc)
        log.warning("model_job.failed", job_id=str(job_id), code=code, error=type(exc).__name__)
        with engine.begin() as conn:
            finish(conn, job_id, code=code, message=error_message(exc))
        return
    with engine.begin() as conn:
        finish(conn, job_id, result=result)


def start(
    engine: Engine,
    executor: ThreadPoolExecutor,
    *,
    kind: JobKind,
    task_id: uuid.UUID,
    user_id: str,
    process_id: uuid.UUID,
    work: Callable[[], dict[str, Any] | None],
    subject_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Store a job, then run its work on the process's pool; the job ends with its result.

    The work runs under the caller's trace user and in a copy of the request's
    context (its analytics, log fields and trace), so what it records is
    recorded as the request's.

    Args:
        engine: Database engine.
        executor: The API process's pool for jobs.
        kind: The job's kind (see :func:`create`).
        task_id: The task the job belongs to.
        user_id: The user id that asked.
        process_id: The id of this process (the job's owner).
        work: The model call and whatever it writes; returns the result to store.
        subject_id: See :func:`create`.
        job_id: See :func:`create`.

    Returns:
        The new job's id.
    """
    job_id = create(
        engine,
        task_id=task_id,
        kind=kind,
        caller=user_id,
        owner_process=process_id,
        subject_id=subject_id,
        job_id=job_id,
    )

    def traced() -> dict[str, Any] | None:
        with tracing.trace_scope(user_id=user_id):
            return work()

    tracing.submit_with_context(executor, run, engine, job_id, traced)
    return job_id


def _process_alive(owner: Any, lease_s: float) -> Any:
    return exists().where(
        and_(
            worker.c.worker_id == owner,
            worker.c.heartbeat_at > func.now() - func.make_interval(0, 0, 0, 0, 0, 0, lease_s),
        )
    )


def sweep_lost(engine: Engine, sweeper: Worker) -> int:
    """Fail the jobs and Task Agent turns whose process has no live heartbeat.

    A process's heartbeat is live while its ``worker`` row was written within
    the last lease (``lease_s``) seconds. The sweeping process judges others
    only while its own heartbeats have run without a gap for the streak the
    claim of an expired run needs (:meth:`Worker.may_claim_expired`): after a
    database outage every process renews its heartbeat before any is judged
    dead. It never ends its own jobs. Each job ended here gets its kind's
    failure event with the code ``lost``, in the same transaction; each turn
    ended here gets ``agent_turn.failed`` and loses its ``owner_process``, so a
    late completion of it is refused (see :mod:`policy_atlas.api.transcript_rows`).

    Args:
        engine: Database engine.
        sweeper: This process's worker (its heartbeat, its lease and its id).

    Returns:
        How many jobs and turns were ended.
    """
    if not sweeper.may_claim_expired():
        return 0
    lease_s = sweeper.config.lease_s
    own = sweeper.worker_id
    with engine.begin() as conn:
        lost_jobs = conn.execute(
            select(model_job.c.job_id)
            .where(model_job.c.status == "pending")
            .where(model_job.c.owner_process.is_distinct_from(own))
            .where(~_process_alive(model_job.c.owner_process, lease_s))
            .with_for_update(skip_locked=True)
        ).scalars().all()
        ended = sum(finish(conn, job_id, code=LOST) for job_id in lost_jobs)
        lost_turns = conn.execute(
            update(task_agent_transcript)
            .where(task_agent_transcript.c.status == "pending")
            .where(task_agent_transcript.c.owner_process.is_not(None))
            .where(task_agent_transcript.c.owner_process != own)
            .where(~_process_alive(task_agent_transcript.c.owner_process, lease_s))
            .values(status="failed", completed_at=func.now(), reply=None, owner_process=None)
            .returning(
                task_agent_transcript.c.task_id,
                task_agent_transcript.c.client_turn_id,
                task_agent_transcript.c.turn_index,
            )
        ).all()
        for turn in lost_turns:
            events.append(
                conn,
                task_id=turn.task_id,
                run_id=None,
                event_type=AGENT_TURN_FAILED,
                payload={
                    "client_turn_id": str(turn.client_turn_id),
                    "turn_index": turn.turn_index,
                    "code": LOST,
                    "message": None,
                },
            )
    ended += len(lost_turns)
    if ended:
        log.warning("model_job.lost_swept", ended=ended)
    return ended
