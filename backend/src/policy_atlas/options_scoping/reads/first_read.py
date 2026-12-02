"""The ``first_read`` step: one cheap read of every document that passed the screen.

For each document of the scope that passed the screen, best screen result
first and up to a limit, one model call reads the numbered text and returns
notes (each with an exact quote and its lines), an outline and a card. A
document that already has a first read in this task is skipped, so a rerun
makes no second read; one read by another walk while this call ran is checked
again just before the store and not stored twice. Each note's quote is checked
against the text sent with the shared ``QuoteMatcher``; a note whose quote is
not found is removed and counted, and a kept note's lines are the ones its quote
is found on. The read is stored as one ``document_read`` row and the card on the
task's document row, in a short transaction of its own when the caller gives
one, so reads already made outlast a failure of the step. A failed call for one
document is counted and logged; it does not fail the step.
"""

from __future__ import annotations

import uuid
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from openai.types.chat import ChatCompletionMessageParam
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.api.stage_vocabulary import activity
from policy_atlas.core import liveness, tracing
from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.prompt_fields import scrub_nul_deep
from policy_atlas.core.schema import (
    document_read,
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
    READ_SLOTS,
)
from policy_atlas.options_scoping.reads.lines import (
    LINE_POLICY,
    DocumentText,
    line_matcher,
    load_documents,
    quote_lines,
    render_lines,
)
from policy_atlas.options_scoping.reads.reads_backend import FIRST_READ_STEP, ReadsBackend
from policy_atlas.options_scoping.suggest.suggest import walk_plan

log = structlog.get_logger()

#: What the analyst is working on, when the caller names nothing else.
CURRENT_SITUATION = "the current situation"


@dataclass(frozen=True)
class _Job:
    tss_id: uuid.UUID
    document: DocumentText
    sent: int
    messages: list[ChatCompletionMessageParam]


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


def document_metadata(
    conn: Connection, *, task_id: uuid.UUID, ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Return each document's stored source metadata.

    Args:
        conn: Open connection.
        task_id: The task.
        ids: The ``task_source_snapshot_id`` values.

    Returns:
        The metadata of each document found, by id.
    """
    if not ids:
        return {}
    rows = conn.execute(
        select(task_source_snapshot.c.task_source_snapshot_id, source_snapshot.c.metadata)
        .join(
            source_snapshot,
            source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
        )
        .where(task_source_snapshot.c.task_id == task_id)
        .where(task_source_snapshot.c.task_source_snapshot_id.in_(ids))
    ).all()
    return {row.task_source_snapshot_id: dict(row.metadata or {}) for row in rows}


def _text(value: Any, absent: str) -> str:
    return str(value) if value not in (None, "") else absent


def _call(
    backend: ReadsBackend, messages: list[ChatCompletionMessageParam]
) -> CallOutcome[FirstReadWire]:
    def once() -> UsageResult[FirstReadWire]:
        with READ_SLOTS:
            return backend.first_read(messages)

    return call_with_retry(FIRST_READ_STEP, once, lambda wire: wire, event="first_read")


def _content(job: _Job, wire: FirstReadWire) -> dict[str, Any]:
    sent = job.document.lines[: job.sent]
    # A note's lines are where its quote is found, not the numbers the model gave.
    matcher = line_matcher(sent)
    found = [(note, quote_lines(sent, note.quote, matcher=matcher)) for note in wire.notes]
    kept = [
        note.model_copy(update={"line_from": at[0], "line_to": at[1]})
        for note, at in found
        if at is not None
    ]
    content = wire.model_dump(mode="json")
    content["notes"] = [note.model_dump(mode="json") for note in kept]
    content["quotes_removed"] = len(wire.notes) - len(kept)
    content["text_kind"] = job.document.text_kind
    content["snapshot_id"] = str(job.document.snapshot_id)
    scrubbed: dict[str, Any] = scrub_nul_deep(content)
    return scrubbed


def first_read_scope(
    conn: Connection,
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
        conn: The component's connection; every write happens on it unless
            ``connect`` is given.
        task_id: The scoping task.
        run_id: This component run.
        context: The walk's intent record (the scope).
        backend: The reads model seam.
        limit: The most documents read, best screen result first (documents
            already read count toward it).
        focus: What the analyst is working on, for the prompt.
        connect: Opens one short committed transaction. Given, each read and
            its card commit on their own, so they outlast a failure of the
            step. ``None`` writes everything on ``conn``.

    Returns:
        Counts: ``documents`` (the chosen set), ``read`` (new reads stored),
        ``already_read`` (a read another walk stored while this one's call ran
        included), ``failed`` (a call that failed twice, an answer cut
        off at the output limit included), ``failed_documents`` (their titles),
        ``empty`` (no text to read), ``cut`` (texts cut at the line limit),
        ``quotes_removed``, and ``usage_totals``.
    """
    plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
    capability_run_id = conn.execute(
        select(runs.c.capability_run_id).where(runs.c.run_id == run_id)
    ).scalar_one_or_none()
    chosen = chosen_documents(conn, task_id=task_id, scope_id=context.scope_id, limit=limit)
    done = _already_read(conn, task_id=task_id, ids=chosen)
    todo = [tss_id for tss_id in chosen if tss_id not in done]
    documents = load_documents(conn, task_id=task_id, task_source_snapshot_ids=todo)
    metadata = document_metadata(conn, task_id=task_id, ids=todo)

    jobs: list[_Job] = []
    empty = cut = 0
    for tss_id in todo:
        document = documents.get(tss_id)
        if document is None or not document.lines:
            empty += 1
            continue
        total = len(document.lines)
        sent = min(total, FIRST_READ_MAX_LINES)
        text_kind = str(document.text_kind)
        if sent < total:
            cut += 1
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
        jobs.append(_Job(tss_id, document, sent, messages))

    usage = UsageAccumulator()
    read = failed = raced = quotes_removed = 0
    failed_documents: list[str] = []

    def progress() -> None:
        finished = read + failed + raced
        liveness.publish_progress(
            activity=activity("first_read.progress", done=finished, total=len(jobs)),
            done=finished,
            total=len(jobs),
            unit="documents",
        )

    progress()
    with ThreadPoolExecutor(
        max_workers=FIRST_READ_WIDTH, thread_name_prefix="policy-atlas-first-read"
    ) as executor:
        futures: dict[Future[CallOutcome[FirstReadWire]], _Job] = {
            tracing.submit_with_context(executor, _call, backend, job.messages): job
            for job in jobs
        }
        for future in as_completed(futures):
            job = futures[future]
            outcome = future.result()
            for call_usage in outcome.usages:
                usage.add(call_usage)
            if outcome.value is None:
                failed += 1
                title = _text(metadata.get(job.tss_id, {}).get("title"), str(job.tss_id))
                failed_documents.append(title)
                log.warning(
                    "first_read.document_failed",
                    task_source_snapshot_id=str(job.tss_id),
                )
                progress()
                continue
            content = _content(job, outcome.value)
            quotes_removed += content["quotes_removed"]
            now = datetime.now(UTC)
            with connect() if connect is not None else nullcontext(conn) as db:
                # Another walk on the task may have read it meanwhile: the
                # document's row lock orders the two stores, then the check.
                db.execute(
                    select(task_source_snapshot.c.task_source_snapshot_id)
                    .where(task_source_snapshot.c.task_id == task_id)
                    .where(task_source_snapshot.c.task_source_snapshot_id == job.tss_id)
                    .with_for_update()
                )
                if _already_read(db, task_id=task_id, ids=[job.tss_id]):
                    raced += 1
                    progress()
                    continue
                db.execute(
                    document_read.insert().values(
                        document_read_id=uuid.uuid4(),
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
            read += 1
            progress()

    summary = {
        "documents": len(chosen),
        "read": read,
        "already_read": len(done) + raced,
        "failed": failed,
        "failed_documents": sorted(failed_documents),
        "empty": empty,
        "cut": cut,
        "quotes_removed": quotes_removed,
        "usage_totals": usage.payload(),
    }
    log.info("first_read.summary", **summary)
    return summary
