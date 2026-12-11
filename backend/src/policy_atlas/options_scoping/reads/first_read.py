"""The ``first_read`` step: one cheap read of every document that passed the screen.

For each document of the scope that passed the screen, best screen result
first and up to a limit, one model call reads the numbered text and returns
notes (each pointing to a range of lines), an outline and a card. A
document that already has a first read in this task is skipped, so a rerun
makes no second read; one read by another walk while this call ran is checked
again just before the store and not stored twice. Each note's quote is taken
from its lines in the text sent; a note whose range is outside that text or runs
backwards is removed and counted, and the quote of a range longer than
:data:`NOTE_MAX_LINES` is its first lines (the note still points to the whole
range). The read is stored as one
``document_read`` row and the card on the task's document row, in a short
transaction of its own when the caller gives one, so reads already made
outlast a failure of the step. A failed call for one document is counted and
logged; it does not fail the step.

The same reads can start earlier: :class:`LandedFirstReader` is handed each
document as the full-text stage lands it and reads it on its own thread, while
the stage still runs. The ``first_read`` step then reads what is left; a
document whose early read failed is not tried again by the step of the same walk.
"""

from __future__ import annotations

import contextvars
import queue as queue_module
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import structlog
from openai.types.responses import EasyInputMessageParam
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.api.stage_vocabulary import activity
from policy_atlas.core import limits, liveness, tracing
from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.prompt_fields import scrub_nul_deep
from policy_atlas.core.schema import (
    document_read,
    event_log,
    runs,
    source_snapshot,
    task_source_snapshot,
)
from policy_atlas.core.usage import UsageAccumulator, UsageResult
from policy_atlas.evidence_search.assess.screen import effective_screen_rows
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.model_calls import CallOutcome, call_with_retry
from policy_atlas.options_scoping.reads.first_read_prompt import (
    FIRST_READ_PROMPT_VERSION,
    FirstReadWire,
    build_first_read_messages,
)
from policy_atlas.options_scoping.reads.limits import (
    BASELINE_READ_LIMIT,
    FIRST_READ_MAX_LINES,
    FIRST_READ_WIDTH,
)
from policy_atlas.options_scoping.reads.lines import (
    LINE_POLICY,
    DocumentText,
    document_metadata,
    lines_quote,
    load_documents,
    render_lines,
)
from policy_atlas.options_scoping.reads.reads_backend import FIRST_READ_STEP, ReadsBackend
from policy_atlas.options_scoping.suggest.suggest import walk_plan
from policy_atlas.runtime.scoping_plan import ScopingPlan
from policy_atlas.runtime.step_io import ItemWrite, StepIO, as_step_io, item_writes

log = structlog.get_logger()

#: What the analyst is working on, when the caller names nothing else.
CURRENT_SITUATION = "the current situation"

#: The most lines a first-read note quotes; a longer range still points to all its lines.
NOTE_MAX_LINES = 8

#: The registry name of the full-text stage whose summary carries the early reads.
_INGEST_COMPONENT = "ingest_full_text"


@dataclass(frozen=True)
class _Job:
    tss_id: uuid.UUID
    title: str
    document: DocumentText
    sent: int
    messages: list[EasyInputMessageParam]


@dataclass
class _Tally:
    """What the reads came to, for one summary."""

    read: int = 0
    raced: int = 0
    empty: int = 0
    cut: int = 0
    notes_out_of_range: int = 0
    #: Each failed document's title, by its id.
    failed_documents: dict[uuid.UUID, str] = field(default_factory=dict)
    usage: UsageAccumulator = field(default_factory=UsageAccumulator)

    @property
    def failed(self) -> int:
        return len(self.failed_documents)

    def merge(self, other: _Tally) -> None:
        """Add another tally's counts to this one."""
        self.read += other.read
        self.raced += other.raced
        self.empty += other.empty
        self.cut += other.cut
        self.notes_out_of_range += other.notes_out_of_range
        self.failed_documents.update(other.failed_documents)
        self.usage.add_payload(other.usage.payload())


def chosen_documents(
    conn: Connection, *, task_id: uuid.UUID, scope_id: uuid.UUID, limit: int
) -> list[uuid.UUID]:
    """Return the scope's documents that passed the screen, policy documents first.

    Policy documents (from Overton) come before research papers, then the best
    screen result, then the row id; so when ``limit`` cuts the list, the
    government's own documents are the last to be left out.

    Args:
        conn: Open connection.
        task_id: The task.
        scope_id: The scope whose screen is read.
        limit: The most documents returned.

    Returns:
        The task's document rows, in that order.
    """
    effective = effective_screen_rows()
    return list(
        conn.execute(
            select(effective.c.task_source_snapshot_id)
            .join(
                task_source_snapshot,
                task_source_snapshot.c.task_source_snapshot_id
                == effective.c.task_source_snapshot_id,
            )
            .join(
                source_snapshot,
                source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
            )
            .where(effective.c.task_id == task_id)
            .where(effective.c.evidence_scope_id == scope_id)
            .where(effective.c.status == "relevant")
            .order_by(
                (source_snapshot.c.metadata["backend"].astext == "overton").desc().nulls_last(),
                effective.c.screen_decision_confidence.desc().nulls_last(),
                effective.c.task_source_snapshot_id,
            )
            .limit(limit)
        ).scalars()
    )


def _already_read(conn: Connection, *, task_id: uuid.UUID, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if not ids:
        return set()
    return set(
        conn.execute(
            select(document_read.c.task_source_snapshot_id)
            .where(document_read.c.task_id == task_id)
            .where(document_read.c.purpose == "first_read")
            .where(document_read.c.task_source_snapshot_id.in_(ids))
        ).scalars()
    )


def _text(value: Any, absent: str) -> str:
    return str(value) if value not in (None, "") else absent


def _call(
    backend: ReadsBackend, messages: list[EasyInputMessageParam]
) -> CallOutcome[FirstReadWire]:
    def once() -> UsageResult[FirstReadWire]:
        with limits.slots("read"):
            return backend.first_read(messages)

    return call_with_retry(FIRST_READ_STEP, once, lambda wire: wire, event="first_read")


def _content(job: _Job, wire: FirstReadWire) -> dict[str, Any]:
    sent = job.document.lines[: job.sent]
    kept: list[dict[str, Any]] = []
    for note in wire.notes:
        # The pointer keeps the whole range; only the quote is cut to its first lines.
        quote_to = min(note.line_to, note.line_from + NOTE_MAX_LINES - 1)
        quote = lines_quote(sent, note.line_from, quote_to) if note.line_to <= len(sent) else None
        if quote is not None:
            kept.append({**note.model_dump(mode="json"), "quote": quote})
    content = wire.model_dump(mode="json")
    content["notes"] = kept
    content["notes_out_of_range"] = len(wire.notes) - len(kept)
    content["text_kind"] = job.document.text_kind
    content["snapshot_id"] = str(job.document.snapshot_id)
    scrubbed: dict[str, Any] = scrub_nul_deep(content)
    return scrubbed


def first_read_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    limit: int = BASELINE_READ_LIMIT,
    focus: str = CURRENT_SITUATION,
    connect: ConnectFactory | None = None,
) -> dict[str, Any]:
    """Give every document of the scope that passed the screen one first read.

    Args:
        target: The step's database access (or one open connection). It
            reads in a short transaction; no connection is held through a call.
        task_id: The scoping task.
        run_id: This component run.
        context: The walk's intent record (the scope).
        backend: The reads model seam.
        limit: The most documents read, best screen result first (documents
            already read count toward it).
        focus: What the analyst is working on, for the prompt.
        connect: Opens one short committed transaction for each read and its
            card, so they outlast a failure of the step; ``None`` uses the
            step's own short writes.

    Returns:
        Counts: ``documents`` (the chosen set), ``read`` (new reads stored),
        ``already_read`` (a read another walk stored while this one's call ran
        included, and so a read made while the fetch stage ran), ``failed``
        (a call that failed twice, an answer cut off at the output limit
        included, and a read that failed while the walk's fetch stage ran,
        which is not tried again), ``failed_documents`` (their titles),
        ``empty`` (no text to read), ``cut`` (texts cut at the line limit),
        ``notes_out_of_range`` (notes dropped because their line range is
        outside the text sent or runs backwards), and ``usage_totals``.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    tally = _Tally()
    todo: list[uuid.UUID] = []
    with io.read() as conn:
        plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
        capability_run_id = _capability_run_id(conn, run_id)
        chosen = chosen_documents(conn, task_id=task_id, scope_id=context.scope_id, limit=limit)
        done = _already_read(conn, task_id=task_id, ids=chosen)
        failed_early = _failed_early(conn, task_id=task_id, capability_run_id=capability_run_id)
        for tss_id in chosen:
            if tss_id in done:
                continue
            if tss_id in failed_early:
                # Its read failed while the fetch stage ran: no second try in this walk.
                tally.failed_documents[tss_id] = failed_early[tss_id]
                continue
            todo.append(tss_id)
        jobs = _jobs(conn, task_id=task_id, todo=todo, plan=plan, focus=focus, tally=tally)
    early = tally.failed

    def progress() -> None:
        finished = tally.read + tally.failed - early + tally.raced
        liveness.publish_progress(
            activity=activity("first_read.progress", done=finished, total=len(jobs)),
            done=finished,
            total=len(jobs),
            unit="documents",
        )

    progress()
    lock = threading.Lock()
    store_turn: AbstractContextManager[Any] = (
        threading.Lock() if connect is None else nullcontext()
    )

    def read_one(job: _Job) -> None:
        # The read is stored by the worker that made the call, once it returned;
        # over one caller's connection the stores take turns.
        own = _Tally()
        outcome = _call(backend, job.messages)
        with store_turn:
            _settle(
                job,
                outcome,
                own,
                task_id=task_id,
                capability_run_id=capability_run_id,
                store=item_writes(connect) if connect is not None else io.write_item,
            )
        with lock:
            tally.merge(own)
            progress()

    with ThreadPoolExecutor(
        max_workers=FIRST_READ_WIDTH, thread_name_prefix="policy-atlas-first-read"
    ) as executor:
        futures: list[Future[None]] = [
            tracing.submit_with_context(executor, read_one, job) for job in jobs
        ]
        for future in as_completed(futures):
            future.result()

    summary = {
        "documents": len(chosen),
        "read": tally.read,
        "already_read": len(done) + tally.raced,
        "failed": tally.failed,
        "failed_documents": sorted(tally.failed_documents.values()),
        "empty": tally.empty,
        "cut": tally.cut,
        "notes_out_of_range": tally.notes_out_of_range,
        "usage_totals": tally.usage.payload(),
    }
    log.info("first_read.summary", **summary)
    return summary


def _capability_run_id(conn: Connection, run_id: uuid.UUID) -> uuid.UUID | None:
    return conn.execute(
        select(runs.c.capability_run_id).where(runs.c.run_id == run_id)
    ).scalar_one_or_none()


def _failed_early(
    conn: Connection, *, task_id: uuid.UUID, capability_run_id: uuid.UUID | None
) -> dict[uuid.UUID, str]:
    """The documents whose read failed during the walk's last full-text stage, with titles."""
    if capability_run_id is None:
        return {}
    payload = conn.execute(
        select(event_log.c.payload)
        .select_from(event_log.join(runs, runs.c.run_id == event_log.c.run_id))
        .where(event_log.c.task_id == task_id)
        .where(event_log.c.event_type == "component.completed")
        .where(event_log.c.payload["component"].astext == _INGEST_COMPONENT)
        .where(runs.c.capability_run_id == capability_run_id)
        .order_by(event_log.c.sequence.desc())
        .limit(1)
    ).scalar_one_or_none()
    reads = payload.get("first_read") if isinstance(payload, dict) else None
    if not isinstance(reads, dict):
        return {}
    return {
        uuid.UUID(str(tss_id)): str(title)
        for tss_id, title in (reads.get("failed_ids") or {}).items()
    }


def _jobs(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    todo: list[uuid.UUID],
    plan: ScopingPlan,
    focus: str,
    tally: _Tally,
) -> list[_Job]:
    """Build one call for each document of ``todo`` that has text; count the rest."""
    documents = load_documents(conn, task_id=task_id, task_source_snapshot_ids=todo)
    metadata = document_metadata(conn, task_id=task_id, ids=todo)
    jobs: list[_Job] = []
    for tss_id in todo:
        document = documents.get(tss_id)
        if document is None or not document.lines:
            tally.empty += 1
            continue
        total = len(document.lines)
        sent = min(total, FIRST_READ_MAX_LINES)
        text_kind = str(document.text_kind)
        if sent < total:
            tally.cut += 1
            text_kind = f"{text_kind}, cut at line {sent} of {total}"
        meta = metadata.get(tss_id, {})
        messages = build_first_read_messages(
            question=plan.question,
            where=plan.where.text,
            focus=focus,
            title=_text(meta.get("title"), "title not known"),
            year=_text(meta.get("year"), "year not known"),
            publisher=_text(meta.get("publisher_org"), "publisher not known"),
            text_kind=text_kind,
            numbered_text=render_lines(document.lines[:sent]),
        )
        title = _text(meta.get("title"), str(tss_id))
        jobs.append(_Job(tss_id, title, document, sent, messages))
    return jobs


def _settle(
    job: _Job,
    outcome: CallOutcome[FirstReadWire],
    tally: _Tally,
    *,
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID | None,
    store: ItemWrite,
) -> None:
    """Count one finished call and store its read, unless another walk stored one."""
    for call_usage in outcome.usages:
        tally.usage.add(call_usage)
    if outcome.value is None:
        tally.failed_documents[job.tss_id] = job.title
        log.warning("first_read.document_failed", task_source_snapshot_id=str(job.tss_id))
        return
    content = _content(job, outcome.value)
    tally.notes_out_of_range += content["notes_out_of_range"]
    now = datetime.now(UTC)
    read_id = uuid.uuid4()

    def save(db: Connection) -> bool:
        # Another walk on the task may have read it meanwhile: the
        # document's row lock orders the two stores, then the check.
        db.execute(
            select(task_source_snapshot.c.task_source_snapshot_id)
            .where(task_source_snapshot.c.task_id == task_id)
            .where(task_source_snapshot.c.task_source_snapshot_id == job.tss_id)
            .with_for_update()
        )
        if _already_read(db, task_id=task_id, ids=[job.tss_id]):
            return False
        db.execute(
            document_read.insert().values(
                document_read_id=read_id,
                task_id=task_id,
                task_source_snapshot_id=job.tss_id,
                purpose="first_read",
                step=FIRST_READ_STEP,
                prompt_version=FIRST_READ_PROMPT_VERSION,
                line_policy=LINE_POLICY,
                line_from=1,
                line_to=job.sent,
                content=content,
                capability_run_id=capability_run_id,
                created_at=now,
            )
        )
        db.execute(
            task_source_snapshot.update()
            .where(task_source_snapshot.c.task_id == task_id)
            .where(task_source_snapshot.c.task_source_snapshot_id == job.tss_id)
            .values(card=content["card"])
        )
        return True

    if store(save):
        tally.read += 1
    else:
        tally.raced += 1


class LandedFirstReader:
    """Gives each chosen document its first read as the full-text stage lands it.

    The full-text stage's ``LandedReader``: the stage hands over the documents
    that reached a final status at each tick; a thread of its own loads the
    chosen ones on its own connection and sends their calls to a pool of
    :data:`FIRST_READ_WIDTH`; each read commits on its own (``connect``), so a
    read outlasts a failed stage. It publishes no progress line: the stage's
    own line stays. No error of a read or a load reaches the stage.

    Args:
        connect: Opens one short committed transaction.
        backend: The reads model seam.
        task_id: The task.
        plan: The walk's scoping plan.
        focus: What the analyst is working on, for the prompt.
        chosen: The documents to read: the walk's chosen set, less those read.
        capability_run_id: The walk, stored on each read.
    """

    def __init__(
        self,
        *,
        connect: ConnectFactory,
        backend: ReadsBackend,
        task_id: uuid.UUID,
        plan: ScopingPlan,
        focus: str,
        chosen: set[uuid.UUID],
        capability_run_id: uuid.UUID | None,
    ) -> None:
        self._connect = connect
        self._backend = backend
        self._task_id = task_id
        self._plan = plan
        self._focus = focus
        self._chosen = chosen
        self._capability_run_id = capability_run_id
        self._handed: set[uuid.UUID] = set()
        # Each load and read counts into a tally of its own, merged in under the lock.
        self._tally = _Tally()
        self._lock = threading.Lock()
        self._inbox: queue_module.SimpleQueue[list[uuid.UUID] | None] = (
            queue_module.SimpleQueue()
        )
        self._pool = ThreadPoolExecutor(
            max_workers=FIRST_READ_WIDTH, thread_name_prefix="policy-atlas-landed-read"
        )
        # A copy of the caller's context, so log lines and traces keep the run.
        self._thread = threading.Thread(
            target=contextvars.copy_context().run,
            args=(self._loop,),
            name="policy-atlas-landed-reader",
            daemon=True,
        )
        self._thread.start()

    def _count(self, tally: _Tally) -> None:
        with self._lock:
            self._tally.merge(tally)

    def _loop(self) -> None:
        while (ids := self._inbox.get()) is not None:
            tally = _Tally()
            try:
                with self._connect() as db:
                    jobs = _jobs(
                        db, task_id=self._task_id, todo=ids, plan=self._plan,
                        focus=self._focus, tally=tally,
                    )
                for job in jobs:
                    tracing.submit_with_context(self._pool, self._read, job)
            except Exception:  # noqa: BLE001 - the step reads them later
                log.warning("first_read.landed_load_failed", count=len(ids), exc_info=True)
            finally:
                self._count(tally)

    def _read(self, job: _Job) -> None:
        tally = _Tally()
        try:
            outcome = _call(self._backend, job.messages)
            _settle(
                job, outcome, tally, task_id=self._task_id,
                capability_run_id=self._capability_run_id, store=item_writes(self._connect),
            )
        except Exception:  # noqa: BLE001 - a store failure leaves it to the step
            log.warning(
                "first_read.landed_store_failed",
                task_source_snapshot_id=str(job.tss_id),
                exc_info=True,
            )
        finally:
            self._count(tally)

    def hand(self, task_source_snapshot_ids: set[uuid.UUID]) -> None:
        """Queue the chosen documents not handed over before.

        Args:
            task_source_snapshot_ids: Documents that reached a final status.
        """
        new = sorted((task_source_snapshot_ids & self._chosen) - self._handed)
        if new:
            self._handed.update(new)
            self._inbox.put(new)

    def _close(self, *, cancel: bool) -> None:
        self._inbox.put(None)
        self._thread.join()
        self._pool.shutdown(wait=True, cancel_futures=cancel)

    def stop(self) -> None:
        """Stop loading, drop the calls not started, and wait for those running."""
        self._close(cancel=True)

    def finish(self) -> dict[str, Any]:
        """Wait for every read handed over and return the counts.

        Returns:
            ``read``, ``already_read`` (stored by another walk meanwhile),
            ``failed`` with ``failed_documents`` (titles) and ``failed_ids``
            (titles by document id, which the ``first_read`` step of this walk
            does not try again), ``empty``, ``cut``, ``notes_out_of_range`` and
            ``usage_totals``.
        """
        self._close(cancel=False)
        tally = self._tally
        counts = {
            "read": tally.read,
            "already_read": tally.raced,
            "failed": tally.failed,
            "failed_documents": sorted(tally.failed_documents.values()),
            "failed_ids": {str(k): v for k, v in tally.failed_documents.items()},
            "empty": tally.empty,
            "cut": tally.cut,
            "notes_out_of_range": tally.notes_out_of_range,
            "usage_totals": tally.usage.payload(),
        }
        log.info("first_read.landed_summary", **counts)
        return counts


def start_landed_reader(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    scope_id: uuid.UUID,
    backend: ReadsBackend,
    connect: ConnectFactory,
    limit: int,
    focus: str,
) -> LandedFirstReader:
    """Start a reader for the walk's chosen documents that have no first read yet.

    The chosen set is fixed now, from the screen (which the fetch stage does
    not change), with the same order and limit as :func:`first_read_scope`.

    Args:
        conn: The full-text stage's connection (read only here).
        task_id: The task.
        run_id: The full-text stage's run.
        scope_id: The walk's intent record.
        backend: The reads model seam.
        connect: Opens one short committed transaction.
        limit: The most documents chosen.
        focus: What the analyst is working on, for the prompt.

    Returns:
        The started reader.
    """
    plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=scope_id)
    chosen = chosen_documents(conn, task_id=task_id, scope_id=scope_id, limit=limit)
    done = _already_read(conn, task_id=task_id, ids=chosen)
    return LandedFirstReader(
        connect=connect,
        backend=backend,
        task_id=task_id,
        plan=plan,
        focus=focus,
        chosen=set(chosen) - done,
        capability_run_id=_capability_run_id(conn, run_id),
    )
