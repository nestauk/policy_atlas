"""The ``longlist_status`` step: each option against the baseline's measures.

One call (``longlist_status_v3``) marks every option of the task that has no
status yet: its status for the home government, the other places it is in
force (``option.status_also_in``), one sentence on what choosing it could still
add (``option.would_be_new``) and the basis of the mark (``option.status_basis``:
where, date, phrase, home government and the matched measures). The model sees
the stored powers, the stored measures that are not removed (ids ``M001`` ...,
a user's change marked) and the options (ids ``O001`` ...). An id in the answer
that names no given option is dropped; an answer that leaves an option out is
asked for once more, and an option the last answer leaves out stays unmarked
and counted. A failed call marks nothing and is logged and counted: the status
never fails the longlist, and it never blocks shortlisting.

The verb *add* calls :func:`mark_status` for its one option.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import date
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core.prompt_fields import scrub_nul
from policy_atlas.core.schema import baseline_power, option
from policy_atlas.core.usage import UsageAccumulator
from policy_atlas.options_scoping.baseline.ledger import ids_of_labels, load_ledger, parse_date
from policy_atlas.options_scoping.baseline.short_form import (
    measure_changed_by_user,
    stored_baseline,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.model_calls import call_with_retry
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.status.longlist_status_prompt import (
    LONGLIST_STATUS_MAX_OUTPUT_TOKENS,
    LONGLIST_STATUS_PROMPT_VERSION,
    LonglistStatusWire,
    build_longlist_status_messages,
)
from policy_atlas.options_scoping.suggest.suggest import walk_plan
from policy_atlas.runtime.scoping_plan import ScopingPlan

log = structlog.get_logger()

#: The route step of the status call.
LONGLIST_STATUS_STEP = "longlist_status"


def _optional(text: str | None) -> str | None:
    cleaned = scrub_nul(text or "").strip()
    return cleaned or None


def mark_status(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    plan: ScopingPlan,
    backend: ReadsBackend,
    option_ids: Sequence[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Mark the task's options that have no status, against the stored baseline.

    Args:
        conn: Open connection; the marks are written on it.
        task_id: The scoping task.
        plan: The plan the question and the place are read from.
        backend: The reads model seam.
        option_ids: Only these options; ``None`` for every option on the list.

    Returns:
        Counts: ``options`` (sent), ``marked``, ``dropped`` (answer ids that
        named no given option, or named one twice), ``unmarked`` (options the
        answer left out, or every option sent when the call failed), ``failed``
        (1 when the call failed after its retry), ``no_baseline`` (1 when the task has none), and
        ``usage_totals``.
    """
    counts: dict[str, Any] = {
        "options": 0, "marked": 0, "unmarked": 0, "dropped": 0, "failed": 0, "no_baseline": 0
    }
    baseline = stored_baseline(conn, task_id)
    if baseline is None:
        log.warning("longlist_status.no_baseline", task_id=str(task_id))
        return {**counts, "no_baseline": 1}
    query = (
        select(option.c.option_id, option.c.name, option.c.description)
        .where(option.c.task_id == task_id)
        .where(option.c.merged_into_option_id.is_(None))
        .where(option.c.status.is_(None))
        .order_by(option.c.created_at, option.c.option_id)
    )
    if option_ids is not None:
        query = query.where(option.c.option_id.in_(list(option_ids)))
    rows = conn.execute(query).all()
    if not rows:
        return counts
    labels = {f"O{index:03d}": row.option_id for index, row in enumerate(rows, start=1)}
    entries = load_ledger(conn, task_id=task_id, capability_run_id=baseline.walk_id)
    measure_ids = {entry.label: str(entry.row.baseline_measure_id) for entry in entries}
    powers = conn.execute(
        select(baseline_power.c.level, baseline_power.c.body, baseline_power.c.powers)
        .where(baseline_power.c.task_id == task_id)
        .where(baseline_power.c.capability_run_id == baseline.walk_id)
        .order_by(baseline_power.c.position)
    ).all()
    messages = build_longlist_status_messages(
        question=plan.question,
        where=plan.where.text,
        today=date.today().isoformat(),
        powers_json=json.dumps(
            [{"level": p.level, "body": p.body, "powers": p.powers} for p in powers],
            ensure_ascii=False,
            indent=1,
        ),
        measures_json=json.dumps(
            [
                {
                    "id": entry.label,
                    "name": entry.row.name,
                    "what_it_does": entry.row.what_it_does,
                    "responsible_body": entry.row.responsible_body,
                    "applies_in": entry.row.applies_in,
                    "state": entry.row.state,
                    "events": entry.row.events,
                    "changed_by_user": measure_changed_by_user(entry.row),
                }
                for entry in entries
            ],
            ensure_ascii=False,
            indent=1,
        ),
        options_json=json.dumps(
            [
                {"id": label, "name": row.name, "description": row.description}
                for label, row in zip(labels, rows, strict=True)
            ],
            ensure_ascii=False,
            indent=1,
        ),
    )
    counts["options"] = len(rows)
    usage = UsageAccumulator()
    outcome = call_with_retry(
        LONGLIST_STATUS_STEP,
        lambda: backend.structured(
            step=LONGLIST_STATUS_STEP,
            messages=messages,
            wire=LonglistStatusWire,
            max_output_tokens=LONGLIST_STATUS_MAX_OUTPUT_TOKENS,
            prompt_version=LONGLIST_STATUS_PROMPT_VERSION,
        ),
        # An answer that leaves an option out is asked for once more.
        lambda wire: (
            wire if set(labels) <= {item.id.strip().upper() for item in wire.options} else None
        ),
        final_check=lambda wire: wire,
        event="longlist_status",
    )
    for call_usage in outcome.usages:
        usage.add(call_usage)
    counts["usage_totals"] = usage.payload()
    if outcome.value is None:
        log.warning("longlist_status.failed", task_id=str(task_id), options=len(rows))
        return {**counts, "failed": 1, "unmarked": len(rows)}
    seen: set[str] = set()
    for item in outcome.value.options:
        label = item.id.strip().upper()
        if label not in labels or label in seen:
            counts["dropped"] += 1
            continue
        seen.add(label)
        when = _optional(item.date)
        basis = {
            "where": _optional(item.where),
            "date": when if parse_date(when) is not None else None,
            "phrase": _optional(item.phrase),
            "home_government": scrub_nul(item.home_government).strip(),
            "measures": ids_of_labels(measure_ids, item.matched_measures),
        }
        conn.execute(
            option.update()
            .where(option.c.option_id == labels[label])
            .where(option.c.status.is_(None))
            .values(
                status=item.status,
                status_also_in=[
                    scrub_nul(place).strip() for place in item.also_in_place_in if place.strip()
                ],
                would_be_new=scrub_nul(item.would_be_new).strip(),
                status_basis=basis,
            )
        )
        counts["marked"] += 1
    counts["unmarked"] = len(rows) - counts["marked"]
    log.info(
        "longlist_status.marked",
        **{k: v for k, v in counts.items() if k != "usage_totals"},
    )
    return counts


def longlist_status_scope(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
) -> dict[str, Any]:
    """Mark every option of the longlist that has no status (a non-spine step).

    Args:
        conn: The component's connection.
        task_id: The scoping task.
        run_id: This component run.
        context: The walk's intent record.
        backend: The reads model seam.

    Returns:
        The counts of :func:`mark_status`.
    """
    plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
    return mark_status(conn, task_id=task_id, plan=plan, backend=backend)
