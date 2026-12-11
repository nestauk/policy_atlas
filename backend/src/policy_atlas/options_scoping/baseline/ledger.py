"""The ``measures_ledger`` step, and the stored ledger every later baseline step reads.

The ledger is built from the first-read notes of the baseline's documents
(notes on topic ``measures`` and each document's named schemes), in batches of
:data:`LEDGER_BATCH_DOCUMENTS`: one part call for each batch, side by side.
Each finished part is stored at once (a ``scoping_paper`` row of kind
:data:`LEDGER_PART_KIND`), so a rerun of the step reuses it. Then every part
row gets an id (``R001`` ...) and one merge call reads all of them in a
compact form and answers only which rows are one measure, which are not
measures and which states to fix; code applies that answer
(:func:`apply_merge`). Only when there are more than
:data:`LEDGER_MERGE_MAX_ROWS` rows are the two halves merged first and the
survivors merged once more. Each row is stored in ``baseline_measure`` with
origin ``model``; its documents are stored as the task's document row ids,
and its dated events only when each date is ``YYYY``, ``YYYY-MM`` or
``YYYY-MM-DD``.

When a model sees the ledger, each row carries an id for this walk (``M001``,
``M002`` ...), in stored order (:func:`load_ledger`).
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Callable, Collection, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import structlog
from openai.types.responses import EasyInputMessageParam
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.engine import Connection

from policy_atlas.core import tracing
from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.prompt_fields import scrub_nul, scrub_nul_deep
from policy_atlas.core.schema import (
    baseline_measure,
    document_read,
    runs,
    scoping_paper,
    source_snapshot,
    task_source_snapshot,
)
from policy_atlas.core.usage import UsageAccumulator
from policy_atlas.options_scoping.baseline.ledger_prompt import (
    MEASURES_LEDGER_MAX_OUTPUT_TOKENS,
    MEASURES_LEDGER_PROMPT_VERSION,
    MeasureEvent,
    MeasureRow,
    MeasuresLedgerWire,
    MeasuresMergeWire,
    build_ledger_merge_messages,
    build_ledger_part_messages,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.model_calls import call_with_retry
from policy_atlas.options_scoping.reads.first_read import chosen_documents
from policy_atlas.options_scoping.reads.handles import document_handle, resolve_handle
from policy_atlas.options_scoping.reads.limits import BASELINE_READ_LIMIT
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.suggest.suggest import walk_plan
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()

#: The route steps of the part and merge calls.
LEDGER_PART_STEP = "measures_ledger_part"
LEDGER_MERGE_STEP = "measures_ledger_merge"
#: Documents whose notes go into one part call.
LEDGER_BATCH_DOCUMENTS = 25
#: The most part rows one merge call is sent; more are merged in two halves first.
LEDGER_MERGE_MAX_ROWS = 1_500
#: The ``scoping_paper`` kind of a stored part ledger (not an analyst's paper).
LEDGER_PART_KIND = "ledger_part"
#: Ledger calls made at once.
LEDGER_WIDTH = 8

_DATE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")


def capability_run_of(conn: Connection, run_id: uuid.UUID) -> uuid.UUID:
    """Return the walk a component run belongs to.

    Args:
        conn: Open connection.
        run_id: The component run.

    Returns:
        Its ``capability_run_id``.

    Raises:
        ValueError: If the run belongs to no walk.
    """
    walk = conn.execute(
        select(runs.c.capability_run_id).where(runs.c.run_id == run_id)
    ).scalar_one_or_none()
    if walk is None:
        raise ValueError(f"run {run_id} belongs to no walk")
    return uuid.UUID(str(walk))


def parse_date(text: str | None) -> date | None:
    """Read a ``YYYY``, ``YYYY-MM`` or ``YYYY-MM-DD`` date.

    A year or a month is read as its first day, so it can be stored in a date
    column; the stored event keeps the text as written.

    Args:
        text: The date as the model wrote it.

    Returns:
        The date, or ``None`` when the text is not one of the three forms or
        names no real day.
    """
    match = _DATE.match((text or "").strip())
    if match is None:
        return None
    year, month, day = match.group(1), match.group(2) or "01", match.group(3) or "01"
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def clean_events(events: Sequence[MeasureEvent]) -> tuple[list[dict[str, Any]], int]:
    """Keep the events whose date is well formed.

    Args:
        events: The model's events.

    Returns:
        ``(events, dropped)``: each kept event as ``{date, marks, confirmed}``,
        and the number not stored because the date was malformed.
    """
    kept: list[dict[str, Any]] = []
    for event in events:
        if parse_date(event.date) is None:
            continue
        item = {"date": event.date.strip(), "marks": event.marks, "confirmed": event.confirmed}
        if item not in kept:
            kept.append(item)
    return kept, len(events) - len(kept)


def resolve_sources(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    handles: Sequence[str],
    held: Collection[uuid.UUID] | None,
) -> tuple[list[str], int]:
    """Turn document handles into the task's document row ids.

    Args:
        conn: Open connection.
        task_id: The task.
        handles: The handles the model gave.
        held: The documents a handle may name, or ``None`` for any of the task's.

    Returns:
        ``(ids, unresolved)``: each resolved id once, as text, and the count of
        handles that named no document.
    """
    ids: list[str] = []
    unresolved = 0
    for handle in handles:
        tss_id = resolve_handle(conn, task_id=task_id, handle=str(handle), held=held)
        if tss_id is None:
            unresolved += 1
        elif str(tss_id) not in ids:
            ids.append(str(tss_id))
    return ids, unresolved


def measure_values(
    conn: Connection,
    row: MeasureRow,
    *,
    task_id: uuid.UUID,
    held: Collection[uuid.UUID] | None,
) -> tuple[dict[str, Any], int, int]:
    """The ``baseline_measure`` columns for one model row.

    Args:
        conn: Open connection.
        row: The model's row.
        task_id: The task.
        held: The documents a handle may name.

    Returns:
        ``(values, events_dropped, documents_unresolved)``.
    """
    events, dropped = clean_events(row.events)
    sources, unresolved = resolve_sources(
        conn, task_id=task_id, handles=row.documents, held=held
    )
    values = {
        "name": scrub_nul(row.name),
        "what_it_does": scrub_nul(row.what_it_does),
        "responsible_body": scrub_nul(row.responsible_body),
        "applies_in": scrub_nul(row.applies_in),
        "tier": scrub_nul(row.tier),
        "state": row.state,
        "events": events,
        "newest_support": parse_date(row.newest_support),
        "sources": sources,
    }
    return values, dropped, unresolved


def insert_measures(
    conn: Connection,
    rows: Sequence[MeasureRow],
    *,
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    held: Collection[uuid.UUID] | None,
) -> dict[str, int]:
    """Store model rows after every row already in the walk's ledger, in order.

    Args:
        conn: Open connection.
        rows: The rows, in the order they are to be shown.
        task_id: The task.
        capability_run_id: The walk.
        held: The documents a handle may name.

    Returns:
        ``stored``, ``events_dropped`` and ``documents_unresolved``.
    """
    # Each row is one microsecond after the last, so the stored order (and the
    # ids shown to a model) follows the model's order.
    latest = conn.execute(
        select(func.max(baseline_measure.c.created_at))
        .where(baseline_measure.c.task_id == task_id)
        .where(baseline_measure.c.capability_run_id == capability_run_id)
    ).scalar_one_or_none()
    start = max(datetime.now(UTC), (latest or datetime.min.replace(tzinfo=UTC)))
    totals = {"stored": 0, "events_dropped": 0, "documents_unresolved": 0}
    for index, row in enumerate(rows, start=1):
        values, dropped, unresolved = measure_values(conn, row, task_id=task_id, held=held)
        at = start + timedelta(microseconds=index)
        conn.execute(
            baseline_measure.insert().values(
                baseline_measure_id=uuid.uuid4(),
                task_id=task_id,
                capability_run_id=capability_run_id,
                origin="model",
                removed=False,
                created_at=at,
                updated_at=at,
                **values,
            )
        )
        totals["stored"] += 1
        totals["events_dropped"] += dropped
        totals["documents_unresolved"] += unresolved
    return totals


@dataclass(frozen=True)
class LedgerEntry:
    """One stored measure with the id a model sees for it in this walk.

    Attributes:
        label: ``M001``, ``M002`` ... in stored order.
        row: The ``baseline_measure`` row.
    """

    label: str
    row: Any


def ids_of_labels(measure_ids: dict[str, str], labels: Sequence[str]) -> list[str]:
    """Each labelled measure's id once, in order; a label of no measure is skipped.

    Args:
        measure_ids: Measure id by ledger label (``M001`` ...).
        labels: The labels a model gave, in any case, with or without spaces.

    Returns:
        The ids.
    """
    keys = (label.strip().upper() for label in labels)
    return list(dict.fromkeys(measure_ids[key] for key in keys if key in measure_ids))


def load_ledger(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    include_removed: bool = False,
) -> list[LedgerEntry]:
    """Read the walk's ledger in stored order, each row with its id for this walk.

    Args:
        conn: Open connection.
        task_id: The task.
        capability_run_id: The walk.
        include_removed: Also return removed rows (they keep their id).

    Returns:
        The entries, in order.
    """
    rows = conn.execute(
        select(baseline_measure)
        .where(baseline_measure.c.task_id == task_id)
        .where(baseline_measure.c.capability_run_id == capability_run_id)
        .order_by(baseline_measure.c.created_at, baseline_measure.c.baseline_measure_id)
    ).all()
    entries = [LedgerEntry(f"M{index:03d}", row) for index, row in enumerate(rows, start=1)]
    return [entry for entry in entries if include_removed or not entry.row.removed]


def ledger_json(entries: Sequence[LedgerEntry]) -> str:
    """The ledger as a model reads it: JSON text, each row with its id and handles.

    Args:
        entries: The entries to show.

    Returns:
        JSON text.
    """
    return json.dumps(
        [
            {
                "id": entry.label,
                "name": entry.row.name,
                "what_it_does": entry.row.what_it_does,
                "responsible_body": entry.row.responsible_body,
                "tier": entry.row.tier,
                "applies_in": entry.row.applies_in,
                "state": entry.row.state,
                "events": entry.row.events,
                "newest_support": (
                    entry.row.newest_support.isoformat() if entry.row.newest_support else None
                ),
                "documents": [document_handle(uuid.UUID(s)) for s in entry.row.sources],
            }
            for entry in entries
        ],
        ensure_ascii=False,
        indent=1,
    )


def _notes(
    conn: Connection, *, task_id: uuid.UUID, documents: Sequence[uuid.UUID]
) -> list[dict[str, Any]]:
    """Each document's measures notes and named schemes, for the part calls."""
    if not documents:
        return []
    reads = {
        row.task_source_snapshot_id: dict(row.content or {})
        for row in conn.execute(
            select(document_read.c.task_source_snapshot_id, document_read.c.content)
            .where(document_read.c.task_id == task_id)
            .where(document_read.c.purpose == "first_read")
            .where(document_read.c.task_source_snapshot_id.in_(list(documents)))
            .order_by(document_read.c.created_at)
        )
    }
    years = {
        row.task_source_snapshot_id: (row.metadata or {}).get("year")
        for row in conn.execute(
            select(task_source_snapshot.c.task_source_snapshot_id, source_snapshot.c.metadata)
            .join(
                source_snapshot,
                source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
            )
            .where(task_source_snapshot.c.task_id == task_id)
            .where(task_source_snapshot.c.task_source_snapshot_id.in_(list(documents)))
        )
    }
    items: list[dict[str, Any]] = []
    for tss_id in documents:
        content = reads.get(tss_id)
        if content is None:
            continue
        notes = [
            {
                "note": note.get("note"),
                "basis": note.get("basis"),
                "quote": note.get("quote"),
                "lines": f"{note.get('line_from')}-{note.get('line_to')}",
            }
            for note in content.get("notes", [])
            if isinstance(note, dict) and note.get("topic") == "measures"
        ]
        schemes = content.get("schemes") or []
        if notes or schemes:
            items.append(
                {
                    "id": document_handle(tss_id),
                    "year": years.get(tss_id),
                    "publisher_kind": content.get("publisher_kind"),
                    "notes": notes,
                    "schemes": schemes,
                }
            )
    return items


def _calls[W: BaseModel](
    backend: ReadsBackend,
    step: str,
    wire: type[W],
    jobs: Sequence[list[EasyInputMessageParam]],
    usage: UsageAccumulator,
    on_done: Callable[[int, W], None] | None = None,
) -> list[W]:
    """Run ledger calls side by side; any call that fails after its retry fails the step.

    ``on_done(index, answer)`` runs in the worker as soon as a call succeeds,
    so a finished answer can be kept before another call fails.
    """

    def one(index: int, messages: list[EasyInputMessageParam]) -> Any:
        outcome = call_with_retry(
            step,
            lambda: backend.structured(
                step=step,
                messages=messages,
                wire=wire,
                max_output_tokens=MEASURES_LEDGER_MAX_OUTPUT_TOKENS,
                prompt_version=MEASURES_LEDGER_PROMPT_VERSION,
            ),
            lambda answer: answer,
            event="measures_ledger",
        )
        if outcome.value is not None and on_done is not None:
            on_done(index, outcome.value)
        return outcome

    with ThreadPoolExecutor(max_workers=LEDGER_WIDTH, thread_name_prefix="ledger") as pool:
        futures = [
            tracing.submit_with_context(pool, one, index, job) for index, job in enumerate(jobs)
        ]
    # Leaving the pool waits for every call, so each finished part is kept
    # before the first failure is raised.
    outcomes = [future.result() for future in futures]
    results: list[W] = []
    for outcome in outcomes:
        for call_usage in outcome.usages:
            usage.add(call_usage)
        if outcome.value is None:
            raise RuntimeError(f"a {step} call failed after its retry")
        results.append(outcome.value)
    return results


def _row_id(index: int) -> str:
    return f"R{index + 1:03d}"


def merge_rows_json(rows: Sequence[MeasureRow]) -> str:
    """The part rows as the merge call reads them: compact, with ids, no documents.

    Args:
        rows: The part rows, in order; the n-th row gets id ``R`` + n (``R001`` ...).

    Returns:
        JSON text.
    """
    return json.dumps(
        [
            {
                "id": _row_id(index),
                "name": row.name,
                "what_it_does": row.what_it_does,
                "responsible_body": row.responsible_body,
                "tier": row.tier,
                "applies_in": row.applies_in,
                "state": row.state,
                "events": [event.model_dump() for event in row.events],
                "newest_support": row.newest_support,
            }
            for index, row in enumerate(rows)
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def apply_merge(
    rows: Sequence[MeasureRow], answer: MeasuresMergeWire
) -> tuple[list[MeasureRow], dict[str, int]]:
    """Apply the merge call's answer to the part rows it was sent.

    A join keeps one row, where its first member was, with the join's name,
    body, tier, state and ``unsure``; the union of the members' documents and
    dated events; and ``newest_support``, ``what_it_does`` and ``applies_in``
    from the member with the newest support. A dropped row is left out. A
    state fix changes one row's state. A row not named stays as it is. An id
    the call was not sent, or a row already named by an earlier join or drop,
    is ignored for that mention and counted. A join left with fewer than two
    rows it may claim is skipped, its row released, and counted.

    Args:
        rows: The rows sent, in order (ids as in :func:`merge_rows_json`).
        answer: The merge call's answer.

    Returns:
        ``(rows, counts)``: the merged rows in order, and ``joins``,
        ``rows_joined``, ``dropped``, ``state_fixes``, ``unknown_ids``,
        ``repeated_ids`` and ``short_joins``.
    """
    index_of = {_row_id(index): index for index in range(len(rows))}
    claimed: set[int] = set()
    counts = dict.fromkeys(
        (
            "joins",
            "rows_joined",
            "dropped",
            "state_fixes",
            "unknown_ids",
            "repeated_ids",
            "short_joins",
        ),
        0,
    )

    def claim(row_id: str) -> int | None:
        index = index_of.get(row_id.strip().upper())
        if index is None:
            counts["unknown_ids"] += 1
            return None
        if index in claimed:
            counts["repeated_ids"] += 1
            return None
        claimed.add(index)
        return index

    replaced: dict[int, MeasureRow] = {}
    for join in answer.joins:
        members = [index for index in map(claim, join.rows) if index is not None]
        if len(members) < 2:
            # Not a join: its row stays free for a later drop or state fix.
            claimed.difference_update(members)
            counts["short_joins"] += 1
            continue
        newest = max(
            (rows[index] for index in members),
            key=lambda row: parse_date(row.newest_support) or date.min,
        )
        events: list[MeasureEvent] = []
        documents: list[str] = []
        for index in members:
            events.extend(event for event in rows[index].events if event not in events)
            documents.extend(doc for doc in rows[index].documents if doc not in documents)
        replaced[min(members)] = MeasureRow(
            name=join.name,
            what_it_does=newest.what_it_does,
            responsible_body=join.responsible_body,
            tier=join.tier,
            applies_in=newest.applies_in,
            state=join.state,
            events=events,
            newest_support=newest.newest_support,
            documents=documents,
            unsure=join.unsure,
        )
        counts["joins"] += 1
        counts["rows_joined"] += len(members)
    # A dropped row is claimed and never replaced, so it is left out below.
    counts["dropped"] = sum(claim(drop.row) is not None for drop in answer.drops)
    fixes: dict[int, MeasureRow] = {}
    for fix in answer.state_fixes:
        fixed = claim(fix.row)
        if fixed is not None:
            fixes[fixed] = rows[fixed].model_copy(update={"state": fix.state})
            counts["state_fixes"] += 1
    merged: list[MeasureRow] = []
    for index, row in enumerate(rows):
        if index in replaced:
            merged.append(replaced[index])
        elif index in fixes:
            merged.append(fixes[index])
        elif index not in claimed:
            merged.append(row)
    return merged, counts


def _stored_parts(
    conn: Connection, *, task_id: uuid.UUID, capability_run_id: uuid.UUID
) -> dict[tuple[str, ...], list[MeasureRow]]:
    """The walk's stored part ledgers, by their batch's document handles."""
    rows = conn.execute(
        select(scoping_paper.c.meta)
        .where(scoping_paper.c.task_id == task_id)
        .where(scoping_paper.c.capability_run_id == capability_run_id)
        .where(scoping_paper.c.kind == LEDGER_PART_KIND)
        .order_by(scoping_paper.c.created_at)
    ).scalars()
    return {
        tuple(meta["documents"]): [MeasureRow.model_validate(row) for row in meta["measures"]]
        for meta in rows
        if meta.get("prompt_version") == MEASURES_LEDGER_PROMPT_VERSION
    }


def _store_part(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    documents: Sequence[str],
    rows: Sequence[MeasureRow],
) -> None:
    """Keep one finished part ledger, so a rerun of the step reuses it."""
    meta = {
        "prompt_version": MEASURES_LEDGER_PROMPT_VERSION,
        "documents": list(documents),
        "measures": [row.model_dump() for row in rows],
    }
    conn.execute(
        scoping_paper.insert().values(
            scoping_paper_id=uuid.uuid4(),
            task_id=task_id,
            capability_run_id=capability_run_id,
            option_assessment_id=None,
            kind=LEDGER_PART_KIND,
            content="",
            meta=scrub_nul_deep(meta),
            created_at=datetime.now(UTC),
        )
    )


@short_transactions
def measures_ledger_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory | None = None,
) -> dict[str, Any]:
    """Build and store the walk's measures ledger from the first-read notes.

    A walk whose ledger is already stored makes no call; a part stored by an
    earlier attempt of the step is reused, not asked for again. No database
    connection is held through a call: each part and then the ledger are
    written in short transactions of their own.

    Args:
        target: The step's database access (or one open connection).
        task_id: The scoping task.
        run_id: This component run.
        context: The walk's intent record (the scope).
        backend: The reads model seam.
        connect: Opens one short committed transaction for each finished
            part; ``None`` uses the step's own short writes.

    Returns:
        Counts: ``documents`` (with measures notes or schemes), ``parts``,
        ``parts_reused``, ``part_rows``, ``merge_calls``, the merge's
        ``joins``, ``rows_joined``, ``dropped``, ``state_fixes``,
        ``unknown_ids``, ``repeated_ids`` and ``short_joins``, ``measures``,
        ``events_dropped``, ``documents_unresolved``, and ``usage_totals``.

    Raises:
        RuntimeError: If a part or merge call fails after its retry.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    with io.read() as conn:
        walk = capability_run_of(conn, run_id)
        stored = load_ledger(
            conn, task_id=task_id, capability_run_id=walk, include_removed=True
        )
        if stored:
            log.info("measures_ledger.already_built", measures=len(stored))
            return {"measures": len(stored), "already_built": True}
        plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
        held = chosen_documents(
            conn, task_id=task_id, scope_id=context.scope_id, limit=BASELINE_READ_LIMIT
        )
        items = _notes(conn, task_id=task_id, documents=held)
        parts = _stored_parts(conn, task_id=task_id, capability_run_id=walk)
    today = date.today().isoformat()
    usage = UsageAccumulator()
    batches = [
        items[start : start + LEDGER_BATCH_DOCUMENTS]
        for start in range(0, len(items), LEDGER_BATCH_DOCUMENTS)
    ]
    keys = [tuple(str(item["id"]) for item in batch) for batch in batches]
    todo = [index for index, key in enumerate(keys) if key not in parts]
    lock = threading.Lock()

    def keep(index: int, answer: MeasuresLedgerWire) -> None:
        key = keys[todo[index]]

        def store(db: Connection) -> None:
            _store_part(
                db, task_id=task_id, capability_run_id=walk, documents=key, rows=answer.measures
            )

        with lock:
            if connect is not None:
                with connect() as db:
                    store(db)
            else:
                io.write_item(store)
            parts[key] = answer.measures

    _calls(
        backend,
        LEDGER_PART_STEP,
        MeasuresLedgerWire,
        [
            build_ledger_part_messages(
                question=plan.question,
                where=plan.where.text,
                today=today,
                notes_json=json.dumps(batches[index], ensure_ascii=False, indent=1),
            )
            for index in todo
        ],
        usage,
        on_done=keep,
    )
    part_rows = [row for key in keys for row in parts[key]]
    counts: dict[str, int] = {"merge_calls": 0}

    def merge(rows: list[MeasureRow]) -> list[MeasureRow]:
        if len(rows) > LEDGER_MERGE_MAX_ROWS:
            # shortcut: the halves merge one after the other; fine at this size.
            half = len(rows) // 2
            rows = merge(rows[:half]) + merge(rows[half:])
        (answer,) = _calls(
            backend,
            LEDGER_MERGE_STEP,
            MeasuresMergeWire,
            [
                build_ledger_merge_messages(
                    question=plan.question,
                    where=plan.where.text,
                    today=today,
                    rows_json=merge_rows_json(rows),
                )
            ],
            usage,
        )
        merged, applied = apply_merge(rows, answer)
        counts["merge_calls"] += 1
        for key, value in applied.items():
            counts[key] = counts.get(key, 0) + value
        return merged

    rows = merge(part_rows) if part_rows else []

    def save_measures(conn: Connection) -> dict[str, int]:
        totals = insert_measures(
            conn, rows, task_id=task_id, capability_run_id=walk, held=held
        )
        return totals

    totals = io.write_item(save_measures)
    summary = {
        "documents": len(items),
        "parts": len(batches),
        "parts_reused": len(batches) - len(todo),
        "part_rows": len(part_rows),
        **counts,
        "measures": totals["stored"],
        "events_dropped": totals["events_dropped"],
        "documents_unresolved": totals["documents_unresolved"],
        "usage_totals": usage.payload(),
    }
    log.info("measures_ledger.summary", **{k: v for k, v in summary.items() if k != "usage_totals"})
    return summary
