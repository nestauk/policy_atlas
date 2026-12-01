"""The ``option_screen`` step: which of the documents the option's searches found it holds.

Every document the walk's searches found (acquired, or already held by the
task and seen again) is screened for this option, its title and abstract in
batches of :data:`~policy_atlas.options_scoping.assess.limits.OPTION_SCREEN_BATCH`,
side by side under the shared ``READ_SLOTS``. A document with no abstract is
screened on its title.

Each decision is stored twice:

- as an ordinary stage-1 screening row on the walk's intent record, so the
  built ``classify``, ``appraise``, ``ingest_full_text`` and ``first_read``
  read the kept documents as relevant; the decision confidence of a kept
  document is the model's ``worth`` over 3, so "best screen result first"
  orders by it;
- on the assessment, in ``basis.documents``, keyed by ``task_source_snapshot_id``:
  ``keep``, ``about`` (option, relative or neither), ``worth``, ``why``,
  ``lane`` (the first lane, in lane order, whose search returned the
  document) and ``screened`` (``False`` when its batch failed).

A retracted document is excluded as the built screen excludes it, with no
call: an ``excluded_retracted`` screening row, and ``keep: false`` with
``retracted: true`` on the assessment.

A batch whose call fails, or that leaves a document out, is tried once more;
if it still fails its documents are kept (an analyst can ignore a document, not
find a dropped one) and counted. A decision stored by any generation of the
same option and design version is used again with no call.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core import tracing
from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.prompt_fields import scrub_nul
from policy_atlas.core.schema import (
    event_log,
    source_screening_result,
    source_snapshot,
    task_source_snapshot,
)
from policy_atlas.core.usage import UsageAccumulator, UsageResult
from policy_atlas.evidence_search.assess.screen import _is_retracted
from policy_atlas.options_scoping.assess.inputs import (
    merge_basis,
    option_row,
    option_scopes,
    option_text,
    refresh_basis_counts,
    scope_documents,
    search_plan_parts,
)
from policy_atlas.options_scoping.assess.limits import OPTION_SCREEN_BATCH
from policy_atlas.options_scoping.assess.screen_prompt import (
    OPTION_SCREEN_MAX_OUTPUT_TOKENS,
    OPTION_SCREEN_PROMPT_VERSION,
    OptionScreenWire,
    ScreenDecision,
    build_option_screen_messages,
)
from policy_atlas.options_scoping.assess.search_plan_prompt import LANES
from policy_atlas.options_scoping.assess.store import assessment_for_step, stored_for_option
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.model_calls import CallOutcome, call_with_retry
from policy_atlas.options_scoping.reads.handles import document_handle
from policy_atlas.options_scoping.reads.limits import FIRST_READ_WIDTH, READ_SLOTS
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.suggest.suggest import walk_plan

log = structlog.get_logger()

#: The route step of the option screen call.
OPTION_SCREEN_STEP = "option_screen"

#: The decision confidence of a document kept because its batch failed.
FAIL_OPEN_CONFIDENCE = 0.5

#: The top of the screen's ``worth`` scale.
WORTH_MAX = 3


def _metadata(
    conn: Connection, *, task_id: uuid.UUID, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    if not ids:
        return {}
    rows = conn.execute(
        select(task_source_snapshot.c.task_source_snapshot_id, source_snapshot.c.metadata)
        .join(
            source_snapshot,
            source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
        )
        .where(task_source_snapshot.c.task_id == task_id)
        .where(task_source_snapshot.c.task_source_snapshot_id.in_(list(ids)))
    ).all()
    return {row.task_source_snapshot_id: dict(row.metadata or {}) for row in rows}


def document_lanes(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    search_plan: Mapping[str, Any] | None,
    metadata: Mapping[uuid.UUID, Mapping[str, Any]],
) -> dict[uuid.UUID, str | None]:
    """The lane that found each document, read back from the walk's search events.

    Each ``search.executed`` event names its query and the record ids it
    returned; the stored plan names each query's lane. A document found by
    several lanes takes the first in lane order.

    Args:
        conn: Open connection.
        task_id: The task.
        scope_id: The option walk's intent record.
        search_plan: ``option_assessment.search_plan``.
        metadata: Each document's snapshot metadata.

    Returns:
        Document row → its lane, or ``None`` when no planned search of the
        walk returned it.
    """
    lane_of: dict[tuple[str, str], str] = {}
    for name in LANES:
        for lane in (search_plan or {}).get("lanes", []):
            if lane.get("lane") != name:
                continue
            for search in lane.get("searches", []):
                query = search.get("search", {})
                key = (str(query.get("source")), str(query.get("query")).strip())
                lane_of.setdefault(key, name)
    found_by: dict[str, set[str]] = {}
    for payload in conn.execute(
        select(event_log.c.payload)
        .where(event_log.c.task_id == task_id)
        .where(event_log.c.event_type == "search.executed")
        .where(
            event_log.c.payload["evidence_scope_id"].astext.in_(
                option_scopes(conn, task_id=task_id, scope_id=scope_id)
            )
        )
        .order_by(event_log.c.sequence)
    ).scalars():
        lane = lane_of.get((str(payload.get("backend")), str(payload.get("query")).strip()))
        if lane is None:
            continue
        for record_id in payload.get("record_ids") or []:
            found_by.setdefault(str(record_id), set()).add(lane)
    lanes: dict[uuid.UUID, str | None] = {}
    for tss_id, meta in metadata.items():
        hits = found_by.get(str(meta.get("backend_record_id")), set())
        lanes[tss_id] = next((name for name in LANES if name in hits), None)
    return lanes


def _abstract(meta: Mapping[str, Any]) -> str | None:
    value = meta.get("abstract")
    return value if isinstance(value, str) and value.strip() else None


def _document_entry(
    tss_id: uuid.UUID, meta: Mapping[str, Any], lane: str | None
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": document_handle(tss_id),
        "title": meta.get("title"),
        "year": meta.get("year"),
        "publisher": meta.get("publisher_org"),
    }
    abstract = _abstract(meta)
    if abstract is not None:
        entry["abstract"] = abstract
    entry["lane"] = lane
    return entry


def _screen_batch(
    backend: ReadsBackend, messages: list[Any], handles: set[str]
) -> CallOutcome[dict[str, ScreenDecision]]:
    def once() -> UsageResult[OptionScreenWire]:
        with READ_SLOTS:
            return backend.structured(
                step=OPTION_SCREEN_STEP,
                messages=messages,
                wire=OptionScreenWire,
                max_output_tokens=OPTION_SCREEN_MAX_OUTPUT_TOKENS,
                prompt_version=OPTION_SCREEN_PROMPT_VERSION,
            )

    def every_document(wire: OptionScreenWire) -> dict[str, ScreenDecision] | None:
        by_handle = {decision.id.strip().upper(): decision for decision in wire.decisions}
        return by_handle if handles <= by_handle.keys() else None

    return call_with_retry(OPTION_SCREEN_STEP, once, every_document, event="option_screen")


def _screened_here(
    conn: Connection, *, scope_id: uuid.UUID, ids: Sequence[uuid.UUID]
) -> set[uuid.UUID]:
    if not ids:
        return set()
    return set(
        conn.execute(
            select(source_screening_result.c.task_source_snapshot_id)
            .where(source_screening_result.c.evidence_scope_id == scope_id)
            .where(source_screening_result.c.task_source_snapshot_id.in_(list(ids)))
            .where(source_screening_result.c.status != "failed")
            .where(source_screening_result.c.screen_stage == 1)
        ).scalars()
    )


def _confidence(decision: Mapping[str, Any]) -> float:
    worth = decision.get("worth")
    if not decision.get("screened") or worth is None:
        return FAIL_OPEN_CONFIDENCE
    share = float(worth) / WORTH_MAX
    return share if decision["keep"] else 1.0 - share


def option_screen_scope(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Screen every document the option's searches found, and store each decision.

    Args:
        conn: The step's connection; its writes commit with the step.
        task_id: The task.
        run_id: This component run.
        context: The option walk's intent record; it names the assessment row.
        backend: The reads model seam.
        connect: Opens one short committed transaction (unused: the state
            stays ``searching``).

    Returns:
        ``screened`` (decided by a call now), ``relevant`` (kept),
        ``dropped``, ``reused`` (decisions of an earlier generation),
        ``failed_batches``, ``kept_unscreened`` (kept because their batch
        failed) and ``usage_totals``.
    """
    del connect
    row = assessment_for_step(conn, task_id=task_id, context=context)
    stored = stored_for_option(
        conn, task_id=task_id, option_id=row.option_id, design_version=row.design_version
    )
    plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
    option_words = option_text(option_row(conn, task_id=task_id, option_id=row.option_id))
    mechanism, relatives_json = search_plan_parts(row.search_plan)
    found = scope_documents(conn, task_id=task_id, scope_id=context.scope_id)
    done = _screened_here(conn, scope_id=context.scope_id, ids=found)
    todo = [tss_id for tss_id in found if tss_id not in done]
    metadata = _metadata(conn, task_id=task_id, ids=todo)
    lanes = document_lanes(
        conn,
        task_id=task_id,
        scope_id=context.scope_id,
        search_plan=row.search_plan,
        metadata=metadata,
    )

    decisions: dict[uuid.UUID, dict[str, Any]] = {}
    # A retracted document is excluded as the built screen excludes it: no call.
    retracted = {tss_id for tss_id in todo if _is_retracted(metadata.get(tss_id, {}))}
    for tss_id in retracted:
        decisions[tss_id] = {
            "keep": False,
            "about": None,
            "worth": None,
            "why": None,
            "screened": False,
            "retracted": True,
            "lane": lanes.get(tss_id),
        }
    for tss_id in todo:
        earlier = stored.documents.get(str(tss_id))
        if tss_id in retracted:
            continue
        if earlier is not None:
            decisions[tss_id] = {**earlier, "lane": lanes.get(tss_id) or earlier.get("lane")}
    reused = len(decisions) - len(retracted)
    to_call = [tss_id for tss_id in todo if tss_id not in decisions]
    batches = [
        to_call[start : start + OPTION_SCREEN_BATCH]
        for start in range(0, len(to_call), OPTION_SCREEN_BATCH)
    ]

    def screen(batch: list[uuid.UUID]) -> CallOutcome[dict[str, ScreenDecision]]:
        documents = [
            _document_entry(tss_id, metadata.get(tss_id, {}), lanes.get(tss_id))
            for tss_id in batch
        ]
        messages = build_option_screen_messages(
            question=plan.question,
            where=plan.where.text,
            option=option_words,
            mechanism=mechanism,
            relatives_json=relatives_json,
            documents_json=json.dumps(documents, ensure_ascii=False, indent=1),
        )
        return _screen_batch(backend, messages, {document_handle(tss_id) for tss_id in batch})

    usage = UsageAccumulator()
    failed_batches = kept_unscreened = 0
    if batches:
        with ThreadPoolExecutor(
            max_workers=min(FIRST_READ_WIDTH, len(batches)), thread_name_prefix="option-screen"
        ) as pool:
            futures = [tracing.submit_with_context(pool, screen, batch) for batch in batches]
        for batch, future in zip(batches, futures, strict=True):
            outcome = future.result()
            for call_usage in outcome.usages:
                usage.add(call_usage)
            answered = outcome.value or {}
            if outcome.value is None:
                failed_batches += 1
                kept_unscreened += len(batch)
                log.warning("option_screen.batch_failed", documents=len(batch))
            for tss_id in batch:
                answer = answered.get(document_handle(tss_id))
                decisions[tss_id] = (
                    {"keep": True, "about": None, "worth": None, "why": None, "screened": False}
                    if answer is None
                    else {
                        "keep": answer.keep,
                        "about": answer.about,
                        "worth": answer.worth,
                        "why": scrub_nul(answer.why),
                        "screened": True,
                    }
                ) | {"lane": lanes.get(tss_id)}

    now = datetime.now(UTC)
    for tss_id in todo:
        decision = decisions[tss_id]
        conn.execute(
            source_screening_result.insert().values(
                source_screening_result_id=uuid.uuid4(),
                evidence_scope_id=context.scope_id,
                task_source_snapshot_id=tss_id,
                task_id=task_id,
                screened_by_run_id=run_id,
                status=(
                    "excluded_retracted"
                    if decision.get("retracted")
                    else "relevant"
                    if decision["keep"]
                    else "not_relevant"
                ),
                screen_basis=(
                    "title_abstract"
                    if _abstract(metadata.get(tss_id, {})) is not None
                    else "title_only"
                ),
                screen_decision_confidence=(
                    1.0 if decision.get("retracted") else _confidence(decision)
                ),
                screen_stage=1,
                screen_generation=0,
                screened_at=now,
            )
        )
    documents = dict((row.basis or {}).get("documents", {}))
    documents.update({str(tss_id): decisions[tss_id] for tss_id in todo})
    merge_basis(
        conn, task_id=task_id, option_assessment_id=row.option_assessment_id, documents=documents
    )
    refresh_basis_counts(
        conn,
        task_id=task_id,
        option_assessment_id=row.option_assessment_id,
        scope_id=context.scope_id,
    )
    kept = sum(1 for tss_id in todo if decisions[tss_id]["keep"])
    summary = {
        "screened": len(to_call),
        "relevant": kept,
        "dropped": len(todo) - kept,
        "reused": reused,
        "failed_batches": failed_batches,
        "kept_unscreened": kept_unscreened,
        "excluded_retracted": len(retracted),
        "usage_totals": usage.payload(),
    }
    log.info(
        "option_screen.summary", **{k: v for k, v in summary.items() if k != "usage_totals"}
    )
    return summary
