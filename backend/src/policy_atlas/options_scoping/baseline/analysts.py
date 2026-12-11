"""The ``baseline_analysts`` step: five working papers, then the ledger corrected by code.

The four first papers (``now``, ``drivers``, ``in_place``, ``outlook``) run side
by side; ``contested`` then runs with their text. ``now`` and ``outlook`` share a response
format and so a cached start: ``outlook`` starts when the first model turn of
``now`` has returned. Each analyst works with the
read tools over the baseline's documents (:mod:`~policy_atlas.options_scoping.reads.analyst`).
Each paper is stored as a ``scoping_paper`` row. Then, by code:

- the ``in_place`` paper's changes, joins, removals and additions are applied
  to the stored ledger (a removal sets ``removed``; a join keeps the first row
  and takes the union of the rows' documents and events, the others removed),
  and its powers are stored as ``baseline_power`` rows;
- the ``drivers`` paper's drivers are stored as ``baseline_driver`` rows.

Each paper is stored, with what code applies from it, as soon as its analyst
finishes, in a transaction of its own when the step is given ``connect``: one
failed analyst leaves the others' papers stored. A walk whose papers are
already stored makes only the missing ones, and applies the code part of a
stored paper whose application is not recorded. An analyst that fails after the
built retries fails the step.
"""

from __future__ import annotations

import functools
import json
import re
import threading
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime
from typing import Any, cast

import structlog
from sqlalchemy import cast as sa_cast
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection

from policy_atlas.core import tracing
from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.prompt_fields import scrub_nul, scrub_nul_deep
from policy_atlas.core.schema import (
    baseline_driver,
    baseline_measure,
    baseline_power,
    scoping_paper,
)
from policy_atlas.core.usage import UsageAccumulator
from policy_atlas.options_scoping.baseline.analyst_prompt import (
    BASELINE_ANALYST_PROMPT_VERSION,
    BASELINE_FIRST_PAPERS,
    BASELINE_LAST_PAPER,
    BASELINE_PAPER_QUESTIONS,
    BaselinePaperKind,
    DriversPaperWire,
    InPlacePaperWire,
    baseline_paper_wire,
    build_baseline_analyst_brief,
)
from policy_atlas.options_scoping.baseline.ledger import (
    LedgerEntry,
    capability_run_of,
    insert_measures,
    ledger_json,
    load_ledger,
    measure_values,
    resolve_sources,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.analyst import (
    AnalystResult,
    Gate,
    leader_gates,
    run_analyst,
)
from policy_atlas.options_scoping.reads.analyst_prompt import AnalystBrief, AnalystPaperWire
from policy_atlas.options_scoping.reads.first_read import chosen_documents
from policy_atlas.options_scoping.reads.limits import BASELINE_READ_LIMIT
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.reads.tools import DocumentTools
from policy_atlas.options_scoping.suggest.suggest import walk_plan
from policy_atlas.runtime.step_io import StepIO, as_step_io, item_writes, short_transactions

log = structlog.get_logger()

#: The route step of every baseline analyst's turns.
BASELINE_ANALYST_STEP = "baseline_analyst"

#: Set in a stored paper's ``meta`` once code has applied it to the ledger,
#: drivers or powers, so that a rerun applies it exactly once.
APPLIED_KEY = "applied"


def stored_papers(
    conn: Connection, *, task_id: uuid.UUID, capability_run_id: uuid.UUID
) -> dict[str, Any]:
    """The walk's baseline papers by kind (no option's papers, no stored part ledgers).

    Args:
        conn: Open connection.
        task_id: The task.
        capability_run_id: The walk.

    Returns:
        Each stored ``scoping_paper`` row by its kind.
    """
    rows = conn.execute(
        select(scoping_paper)
        .where(scoping_paper.c.task_id == task_id)
        .where(scoping_paper.c.capability_run_id == capability_run_id)
        .where(scoping_paper.c.option_assessment_id.is_(None))
        .where(scoping_paper.c.kind.in_((*BASELINE_FIRST_PAPERS, BASELINE_LAST_PAPER)))
        .order_by(scoping_paper.c.created_at)
    ).all()
    return {row.kind: row for row in rows}


def papers_text(papers: Mapping[str, str], kinds: Sequence[str]) -> str:
    """The papers as a later model reads them: each under its question.

    Args:
        papers: Each paper's Markdown by kind.
        kinds: The kinds to include, in order.

    Returns:
        The papers' text.
    """
    return "\n\n".join(
        f"QUESTION: {BASELINE_PAPER_QUESTIONS[cast(BaselinePaperKind, kind)]}\n\n{papers[kind]}"
        for kind in kinds
    )


#: The end of a card's first sentence: a stop followed by a space and a capital,
#: a digit or an opening quote or bracket.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def first_sentence(card: str | None) -> str | None:
    """A document's card cut to its first sentence.

    Args:
        card: The card from the document's first read, or ``None``.

    Returns:
        The first sentence, or the whole card when no sentence end is found.
    """
    if card is None:
        return None
    # shortcut: an abbreviation such as "e.g. UK" ends the sentence early; fine for a map line.
    return _SENTENCE_END.split(card.strip(), maxsplit=1)[0]


def _catalogue_lines(tools: DocumentTools) -> tuple[str, str]:
    """The counts line and one compact line for each held document, in handle order."""
    documents = tools.catalogue()["documents"]
    full = sum(1 for document in documents if document["text"] == "full text")
    counts = (
        f"{len(documents)} documents held: {full} full text, "
        f"{len(documents) - full} abstract only."
    )
    lines = "\n".join(
        json.dumps(
            {
                "document": document["document"],
                "year": document["year"],
                "publisher_kind": document["publisher_kind"],
                "text": document["text"],
                "card": first_sentence(document["card"]),
            },
            ensure_ascii=False,
        )
        for document in documents
    )
    return counts, lines


def brief_ledger(entries: Sequence[LedgerEntry], kind: BaselinePaperKind) -> str:
    """The ledger an analyst's brief carries.

    The ``in_place`` analyst corrects the ledger, so it gets every field; the
    others get one line per row: id, name, tier, state and newest support.

    Args:
        entries: The walk's ledger.
        kind: Which paper.

    Returns:
        JSON text.
    """
    if kind == "in_place":
        return ledger_json(entries)
    return "\n".join(
        json.dumps(
            {
                "id": entry.label,
                "name": entry.row.name,
                "tier": entry.row.tier,
                "state": entry.row.state,
                "newest_support": (
                    entry.row.newest_support.isoformat() if entry.row.newest_support else None
                ),
            },
            ensure_ascii=False,
        )
        for entry in entries
    )


def store_paper(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    kind: str,
    result: AnalystResult,
    option_assessment_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Store one finished working paper.

    Args:
        conn: Open connection; the insert joins its transaction.
        task_id: The task.
        capability_run_id: The walk that wrote it.
        kind: The paper's kind.
        result: The analyst's result.
        option_assessment_id: The option assessment it belongs to, if any.

    Returns:
        The new ``scoping_paper_id``.
    """
    meta = scrub_nul_deep(result.meta())
    paper_id = uuid.uuid4()
    conn.execute(
        scoping_paper.insert().values(
            scoping_paper_id=paper_id,
            task_id=task_id,
            capability_run_id=capability_run_id,
            option_assessment_id=option_assessment_id,
            kind=kind,
            content=scrub_nul(result.paper.paper_markdown),
            meta=meta,
            created_at=datetime.now(UTC),
        )
    )
    return paper_id


def apply_ledger_corrections(
    conn: Connection,
    paper: InPlacePaperWire,
    *,
    entries: Sequence[LedgerEntry],
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    held: Collection[uuid.UUID] | None,
) -> dict[str, int]:
    """Apply the ``in_place`` paper's corrections to the stored ledger.

    Changes first, then joins, removals and additions. A row id the ledger
    does not hold is skipped and counted.

    Args:
        conn: Open connection.
        paper: The ``in_place`` paper.
        entries: The ledger the analyst was shown, with its row ids.
        task_id: The task.
        capability_run_id: The walk.
        held: The documents a handle may name.

    Returns:
        ``changed``, ``joined`` (rows folded into another), ``removed``,
        ``added`` and ``unknown_rows``.
    """
    by_label = {entry.label: entry.row.baseline_measure_id for entry in entries}
    counts = {"changed": 0, "joined": 0, "removed": 0, "added": 0, "unknown_rows": 0}
    now = datetime.now(UTC)

    def known(label: str) -> uuid.UUID | None:
        measure_id = by_label.get(label.strip().upper())
        if measure_id is None:
            counts["unknown_rows"] += 1
        return measure_id

    def update(measure_id: uuid.UUID, **values: Any) -> None:
        conn.execute(
            baseline_measure.update()
            .where(baseline_measure.c.baseline_measure_id == measure_id)
            .values(updated_at=now, **values)
        )

    for change in paper.changes:
        measure_id = known(change.row)
        if measure_id is None:
            continue
        if change.replace_with is not None:
            values, _, _ = measure_values(
                conn, change.replace_with, task_id=task_id, held=held
            )
            update(measure_id, **values)
        elif change.state is not None:
            update(measure_id, state=change.state)
        else:
            continue
        counts["changed"] += 1
    for join in paper.joins:
        ids = [measure_id for label in join.rows if (measure_id := known(label)) is not None]
        ids = list(dict.fromkeys(ids))
        if len(ids) < 2:
            continue
        rows = {
            row.baseline_measure_id: row
            for row in conn.execute(
                select(baseline_measure).where(baseline_measure.c.baseline_measure_id.in_(ids))
            )
        }
        sources: list[str] = []
        events: list[dict[str, Any]] = []
        newest: list[date] = []
        for measure_id in ids:
            row = rows[measure_id]
            sources.extend(s for s in row.sources if s not in sources)
            events.extend(e for e in row.events if e not in events)
            if row.newest_support is not None:
                newest.append(row.newest_support)
        update(
            ids[0],
            sources=sources,
            events=events,
            newest_support=max(newest) if newest else None,
        )
        for measure_id in ids[1:]:
            update(measure_id, removed=True)
        counts["joined"] += len(ids) - 1
    for removal in paper.removals:
        measure_id = known(removal.row)
        if measure_id is not None:
            update(measure_id, removed=True)
            counts["removed"] += 1
    counts["added"] = insert_measures(
        conn, paper.additions, task_id=task_id, capability_run_id=capability_run_id, held=held
    )["stored"]
    return counts


def _store_powers(
    conn: Connection,
    paper: InPlacePaperWire,
    *,
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    held: Collection[uuid.UUID] | None,
) -> int:
    now = datetime.now(UTC)
    for position, power in enumerate(paper.powers):
        sources, _ = resolve_sources(conn, task_id=task_id, handles=power.documents, held=held)
        conn.execute(
            baseline_power.insert().values(
                baseline_power_id=uuid.uuid4(),
                task_id=task_id,
                capability_run_id=capability_run_id,
                level=scrub_nul(power.level),
                body=scrub_nul(power.body),
                powers=scrub_nul(power.powers),
                sources=sources,
                position=position,
                created_at=now,
            )
        )
    return len(paper.powers)


def _store_drivers(
    conn: Connection,
    paper: DriversPaperWire,
    *,
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    held: Collection[uuid.UUID] | None,
) -> int:
    now = datetime.now(UTC)
    for position, driver in enumerate(paper.drivers):
        sources, _ = resolve_sources(conn, task_id=task_id, handles=driver.documents, held=held)
        conn.execute(
            baseline_driver.insert().values(
                baseline_driver_id=uuid.uuid4(),
                task_id=task_id,
                capability_run_id=capability_run_id,
                name=scrub_nul(driver.name),
                evidence=scrub_nul(driver.evidence),
                size=scrub_nul(driver.size) if driver.size is not None else None,
                measures=[],
                sources=sources,
                position=position,
                created_at=now,
            )
        )
    return len(paper.drivers)


def _apply_paper(
    conn: Connection,
    *,
    paper_id: uuid.UUID,
    kind: str,
    paper: AnalystPaperWire,
    entries: Sequence[LedgerEntry],
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID,
    held: Collection[uuid.UUID],
) -> dict[str, Any]:
    """Apply what code takes from one stored paper, and record that it did.

    The ``in_place`` paper corrects the ledger and lists the powers; the
    ``drivers`` paper lists the drivers; the others apply nothing.

    Returns:
        ``corrections`` (the ledger counts), ``powers`` and ``drivers``.
    """
    applied: dict[str, Any] = {"corrections": {}, "powers": 0, "drivers": 0}
    if isinstance(paper, InPlacePaperWire):
        applied["corrections"] = apply_ledger_corrections(
            conn,
            paper,
            entries=entries,
            task_id=task_id,
            capability_run_id=capability_run_id,
            held=held,
        )
        applied["powers"] = _store_powers(
            conn, paper, task_id=task_id, capability_run_id=capability_run_id, held=held
        )
    elif isinstance(paper, DriversPaperWire):
        applied["drivers"] = _store_drivers(
            conn, paper, task_id=task_id, capability_run_id=capability_run_id, held=held
        )
    conn.execute(
        scoping_paper.update()
        .where(scoping_paper.c.scoping_paper_id == paper_id)
        .values(meta=scoping_paper.c.meta.op("||")(sa_cast({APPLIED_KEY: True}, JSONB)))
    )
    log.info("baseline_analysts.applied", kind=kind)
    return applied


def _stored_paper_wire(row: Any) -> AnalystPaperWire:
    """Rebuild a stored paper's emission from its row (the text and ``meta``)."""
    wire = baseline_paper_wire(cast(BaselinePaperKind, row.kind))
    meta = dict(row.meta or {})
    fields = {name: meta[name] for name in wire.model_fields if name in meta}
    return wire.model_validate({**fields, "paper_markdown": row.content})


@short_transactions
def baseline_analysts_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory | None = None,
) -> dict[str, Any]:
    """Write the baseline's five working papers and store what they correct and list.

    No database connection is held while an analyst works: the analysts'
    line reads and each finished paper (with what code applies from it)
    commit in short transactions of their own, so they outlast a failure of
    the step, and a rerun applies and writes only what is missing.

    Args:
        target: The step's database access (or one open connection).
        task_id: The scoping task.
        run_id: This component run.
        context: The walk's intent record (the scope).
        backend: The reads model seam.
        connect: Opens one short committed transaction; ``None`` uses the
            step's own short writes.

    Returns:
        Counts: ``papers`` (stored for the walk), ``written`` (made now),
        ``tool_calls``, ``ran_out`` (papers whose tool calls ran out), the
        ledger corrections, ``drivers``, ``powers``, and ``usage_totals``.

    Raises:
        RuntimeError: If an analyst fails after the built retries.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    tool_connect: Callable[[], AbstractContextManager[Connection]] = (
        connect if connect is not None else io.ingest_connect
    )
    write = item_writes(connect) if connect is not None else io.write_item
    with io.read() as conn:
        walk = capability_run_of(conn, run_id)
        plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
        held = chosen_documents(
            conn, task_id=task_id, scope_id=context.scope_id, limit=BASELINE_READ_LIMIT
        )
        stored = stored_papers(conn, task_id=task_id, capability_run_id=walk)
        entries = load_ledger(conn, task_id=task_id, capability_run_id=walk)
    tools = DocumentTools(
        db=tool_connect,
        task_id=task_id,
        held=frozenset(held),
        purpose="analyst",
        step=BASELINE_ANALYST_STEP,
        prompt_version=BASELINE_ANALYST_PROMPT_VERSION,
        capability_run_id=walk,
    )
    counts_line, catalogue = _catalogue_lines(tools)
    today = date.today().isoformat()
    lock = threading.Lock()
    usage = UsageAccumulator()
    made: dict[str, AnalystResult] = {}
    corrections: dict[str, int] = {}
    powers = drivers = 0

    def apply(
        kind: str, paper_id: uuid.UUID, paper: AnalystPaperWire, db: Connection
    ) -> dict[str, Any]:
        return _apply_paper(
            db,
            paper_id=paper_id,
            kind=kind,
            paper=paper,
            entries=entries,
            task_id=task_id,
            capability_run_id=walk,
            held=held,
        )

    def count(applied: dict[str, Any]) -> None:
        nonlocal corrections, powers, drivers
        corrections = applied["corrections"] or corrections
        powers += applied["powers"]
        drivers += applied["drivers"]

    # A stored paper whose code part was never applied is applied now, once.
    for kind, row in stored.items():
        if not (row.meta or {}).get(APPLIED_KEY):
            with lock:
                count(
                    write(
                        functools.partial(
                            apply, kind, row.scoping_paper_id, _stored_paper_wire(row)
                        )
                    )
                )

    def brief(kind: BaselinePaperKind, other_papers: str = "") -> AnalystBrief:
        return build_baseline_analyst_brief(
            kind=kind,
            question=plan.question,
            where=plan.where.text,
            today=today,
            counts=counts_line,
            ledger_json=brief_ledger(entries, kind),
            catalogue=catalogue,
            other_papers=other_papers,
        )

    def analyse(
        kind: BaselinePaperKind, text: AnalystBrief, gate: Gate = (None, None)
    ) -> AnalystResult:
        result = run_analyst(
            step=BASELINE_ANALYST_STEP,
            brief=text,
            wire=baseline_paper_wire(kind),
            tools=tools,
            backend=backend,
            prompt_version=BASELINE_ANALYST_PROMPT_VERSION,
            # Tools with their own connections need no shared one serialised.
            lock=lock if connect is None else None,
            gate=gate,
        )
        # Stored, with its code part, the moment it is finished.

        def save(db: Connection) -> dict[str, Any]:
            paper_id = store_paper(
                db, task_id=task_id, capability_run_id=walk, kind=kind, result=result
            )
            return apply(kind, paper_id, result.paper, db)

        with lock:
            count(write(save))
            made[kind] = result
        return result

    first = [kind for kind in BASELINE_FIRST_PAPERS if kind not in stored]
    if first:
        # Papers of one response format share a cached start (``now`` and
        # ``outlook``): the second waits for the first one's first turn.
        gates = leader_gates(first, baseline_paper_wire)
        # Leaving the pool waits for every analyst, so each finished paper is
        # stored before the first failure is raised.
        with ThreadPoolExecutor(max_workers=len(first), thread_name_prefix="analyst") as pool:
            futures = [
                tracing.submit_with_context(pool, analyse, kind, brief(kind), gates[kind])
                for kind in first
            ]
        for future in futures:
            future.result()
    if BASELINE_LAST_PAPER not in stored:
        texts: dict[str, str] = {
            kind: stored[kind].content for kind in BASELINE_FIRST_PAPERS if kind in stored
        }
        texts.update({kind: made_result.paper.paper_markdown for kind, made_result in made.items()})
        # Briefed with the ledger as the in_place paper corrected it, as a rerun would be.
        with io.read() as conn:
            entries = load_ledger(conn, task_id=task_id, capability_run_id=walk)
        analyse(
            BASELINE_LAST_PAPER,
            brief(BASELINE_LAST_PAPER, papers_text(texts, BASELINE_FIRST_PAPERS)),
        )

    for result in made.values():
        usage.add_payload(result.usage_totals)
    summary = {
        "papers": len(stored) + len(made),
        "written": len(made),
        "tool_calls": sum(result.tool_calls for result in made.values()),
        "ran_out": sum(1 for result in made.values() if result.tool_calls_ran_out),
        **{f"ledger_{key}": value for key, value in corrections.items()},
        "drivers": drivers,
        "powers": powers,
        "usage_totals": usage.payload(),
    }
    log.info(
        "baseline_analysts.summary",
        **{key: value for key, value in summary.items() if key != "usage_totals"},
    )
    return summary
