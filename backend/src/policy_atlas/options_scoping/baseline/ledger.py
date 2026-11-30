"""The ``measures_ledger`` step, and the stored ledger every later baseline step reads.

The ledger is built from the first-read notes of the baseline's documents
(notes on topic ``measures`` and each document's named schemes), in batches of
:data:`LEDGER_BATCH_DOCUMENTS`: one part call for each batch, side by side,
then one merge call. When the parts are too large for one merge call
(:data:`LEDGER_MERGE_MAX_CHARS`), they are merged in groups and the groups
merged again with the same prompt, until one ledger is left. Each row is stored
in ``baseline_measure`` with origin ``model``; its documents are stored as the
task's document row ids, and its dated events only when each date is
``YYYY``, ``YYYY-MM`` or ``YYYY-MM-DD``.

When a model sees the ledger, each row carries an id for this walk (``M001``,
``M002`` ...), in stored order (:func:`load_ledger`).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Collection, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import structlog
from openai.types.chat import ChatCompletionMessageParam
from sqlalchemy import func, select
from sqlalchemy.engine import Connection

from policy_atlas.core import tracing
from policy_atlas.core.prompt_fields import scrub_nul
from policy_atlas.core.schema import (
    baseline_measure,
    document_read,
    runs,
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

log = structlog.get_logger()

#: The route steps of the part and merge calls.
LEDGER_PART_STEP = "measures_ledger_part"
LEDGER_MERGE_STEP = "measures_ledger_merge"
#: Documents whose notes go into one part call.
LEDGER_BATCH_DOCUMENTS = 25
#: The most characters of parts one merge call is sent; more are merged in groups.
LEDGER_MERGE_MAX_CHARS = 120_000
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


def _calls(
    backend: ReadsBackend,
    step: str,
    jobs: Sequence[list[ChatCompletionMessageParam]],
    usage: UsageAccumulator,
) -> list[MeasuresLedgerWire]:
    """Run ledger calls side by side; any call that fails after its retry fails the step."""

    def one(messages: list[ChatCompletionMessageParam]) -> Any:
        return call_with_retry(
            step,
            lambda: backend.structured(
                step=step,
                messages=messages,
                wire=MeasuresLedgerWire,
                max_output_tokens=MEASURES_LEDGER_MAX_OUTPUT_TOKENS,
                prompt_version=MEASURES_LEDGER_PROMPT_VERSION,
            ),
            lambda wire: wire,
            event="measures_ledger",
        )

    with ThreadPoolExecutor(max_workers=LEDGER_WIDTH, thread_name_prefix="ledger") as pool:
        outcomes = [
            future.result()
            for future in [tracing.submit_with_context(pool, one, job) for job in jobs]
        ]
    results: list[MeasuresLedgerWire] = []
    for outcome in outcomes:
        for call_usage in outcome.usages:
            usage.add(call_usage)
        if outcome.value is None:
            raise RuntimeError(f"a {step} call failed after its retry")
        results.append(outcome.value)
    return results


def _merge_groups(ledgers: Sequence[list[MeasureRow]]) -> list[list[list[MeasureRow]]]:
    """Group ledgers for one merge round: as many as fit the budget, two at least."""
    groups: list[list[list[MeasureRow]]] = []
    size = 0
    for ledger in ledgers:
        chars = len(json.dumps([row.model_dump() for row in ledger], ensure_ascii=False))
        if groups and (len(groups[-1]) < 2 or size + chars <= LEDGER_MERGE_MAX_CHARS):
            groups[-1].append(ledger)
            size += chars
        else:
            groups.append([ledger])
            size = chars
    return groups


def measures_ledger_scope(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
) -> dict[str, Any]:
    """Build and store the walk's measures ledger from the first-read notes.

    A walk whose ledger is already stored makes no call.

    Args:
        conn: The component's connection; every write happens on it.
        task_id: The scoping task.
        run_id: This component run.
        context: The walk's intent record (the scope).
        backend: The reads model seam.

    Returns:
        Counts: ``documents`` (with measures notes or schemes), ``parts``,
        ``merge_calls``, ``measures``, ``events_dropped``,
        ``documents_unresolved``, and ``usage_totals``.

    Raises:
        RuntimeError: If a part or merge call fails after its retry.
    """
    walk = capability_run_of(conn, run_id)
    stored = load_ledger(conn, task_id=task_id, capability_run_id=walk, include_removed=True)
    if stored:
        log.info("measures_ledger.already_built", measures=len(stored))
        return {"measures": len(stored), "already_built": True}
    plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
    held = chosen_documents(
        conn, task_id=task_id, scope_id=context.scope_id, limit=BASELINE_READ_LIMIT
    )
    items = _notes(conn, task_id=task_id, documents=held)
    today = date.today().isoformat()
    usage = UsageAccumulator()
    batches = [
        items[start : start + LEDGER_BATCH_DOCUMENTS]
        for start in range(0, len(items), LEDGER_BATCH_DOCUMENTS)
    ]
    parts = _calls(
        backend,
        LEDGER_PART_STEP,
        [
            build_ledger_part_messages(
                question=plan.question,
                where=plan.where.text,
                today=today,
                notes_json=json.dumps(batch, ensure_ascii=False, indent=1),
            )
            for batch in batches
        ],
        usage,
    )
    ledgers = [part.measures for part in parts]
    merge_calls = 0
    # One part is already one ledger; several are merged, in groups when large.
    while len(ledgers) > 1:
        groups = _merge_groups(ledgers)
        to_merge = [group for group in groups if len(group) > 1]
        merged = _calls(
            backend,
            LEDGER_MERGE_STEP,
            [
                build_ledger_merge_messages(
                    question=plan.question,
                    where=plan.where.text,
                    today=today,
                    parts_json=json.dumps(
                        [[row.model_dump() for row in ledger] for ledger in group],
                        ensure_ascii=False,
                        indent=1,
                    ),
                )
                for group in to_merge
            ],
            usage,
        )
        merge_calls += len(to_merge)
        results = iter(merged)
        ledgers = [group[0] if len(group) == 1 else next(results).measures for group in groups]
    rows = ledgers[0] if ledgers else []
    totals = insert_measures(
        conn, rows, task_id=task_id, capability_run_id=walk, held=held
    )
    summary = {
        "documents": len(items),
        "parts": len(parts),
        "merge_calls": merge_calls,
        "measures": totals["stored"],
        "events_dropped": totals["events_dropped"],
        "documents_unresolved": totals["documents_unresolved"],
        "usage_totals": usage.payload(),
    }
    log.info("measures_ledger.summary", **{k: v for k, v in summary.items() if k != "usage_totals"})
    return summary
