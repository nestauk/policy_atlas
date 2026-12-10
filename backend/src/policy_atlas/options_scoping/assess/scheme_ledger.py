"""The ``scheme_ledger`` step: one call groups the option's documents into schemes.

The call gets one record for each held document that has a first read: its
handle, its card and kind, what the screen said it is about (the option, a
relative, or neither) and the schemes its first read names, with place, start
and state. The answer is stored on ``option_assessment.scheme_ledger``. A
handle in the answer that names no held document is dropped and counted. A
ledger stored by any generation of the same option and design version is used
again with no call, and stored on this generation's row too.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Collection
from typing import Any

import structlog
from sqlalchemy.engine import Connection

from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.prompt_fields import scrub_nul_deep
from policy_atlas.core.usage import UsageAccumulator
from policy_atlas.options_scoping.assess.inputs import (
    first_reads,
    held_documents,
    option_row,
    option_text,
    search_plan_parts,
)
from policy_atlas.options_scoping.assess.scheme_ledger_prompt import (
    SCHEME_LEDGER_MAX_OUTPUT_TOKENS,
    SCHEME_LEDGER_PROMPT_VERSION,
    SchemeLedgerWire,
    build_scheme_ledger_messages,
)
from policy_atlas.options_scoping.assess.store import (
    assessment_for_step,
    move_state,
    set_assessment,
    stored_for_option,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.model_calls import call_with_retry
from policy_atlas.options_scoping.reads.handles import document_handle
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()

#: The route step of the scheme ledger call.
SCHEME_LEDGER_STEP = "scheme_ledger"


def known_handles(handles: list[str], held: Collection[str]) -> tuple[list[str], int]:
    """Keep the handles that name a held document, each once.

    Args:
        handles: The handles a model answer gives.
        held: The held documents' handles, upper case.

    Returns:
        ``(kept, dropped)``: the kept handles, upper case, and how many were dropped.
    """
    kept: list[str] = []
    dropped = 0
    for handle in handles:
        value = handle.strip().upper()
        if value not in held:
            dropped += 1
        elif value not in kept:
            kept.append(value)
    return kept, dropped


@short_transactions
def scheme_ledger_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Move the option's assessment to ``analysing`` and store its scheme ledger.

    Args:
        target: The step's database access (or one open connection). The
            call runs holding no connection; the ledger commits with the step's end.
        task_id: The task.
        run_id: This component run.
        context: The option walk's intent record; it names the assessment row.
        backend: The reads model seam.
        connect: Opens one short committed transaction (the state move).

    Returns:
        ``schemes``, ``named_not_held``, ``records`` (documents sent),
        ``dropped_handles``, ``made`` and ``usage_totals``.

    Raises:
        RuntimeError: If the call fails after its retry.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    with io.read() as conn:
        row = assessment_for_step(conn, task_id=task_id, context=context)
    move_state(
        connect, task_id=task_id, option_assessment_id=row.option_assessment_id, state="analysing"
    )
    with io.read() as conn:
        stored = stored_for_option(
            conn, task_id=task_id, option_id=row.option_id, design_version=row.design_version
        )
        held = held_documents(conn, task_id=task_id, scope_id=context.scope_id)
        reads = first_reads(conn, task_id=task_id, ids=held)
        option = option_row(conn, task_id=task_id, option_id=row.option_id)
    usage = UsageAccumulator()
    records: list[dict[str, Any]] = []
    if stored.scheme_ledger is not None:
        ledger = dict(stored.scheme_ledger)
    else:
        screened = (row.basis or {}).get("documents", {})
        records = [
            {
                "id": document_handle(tss_id),
                "card": reads[tss_id].get("card"),
                "kind": reads[tss_id].get("kind"),
                "about": screened.get(str(tss_id), {}).get("about"),
                "schemes": [
                    {key: scheme.get(key) for key in ("name", "place", "start", "state")}
                    for scheme in reads[tss_id].get("schemes", [])
                ],
            }
            for tss_id in held
            if tss_id in reads
        ]
        mechanism, relatives_json = search_plan_parts(row.search_plan)
        messages = build_scheme_ledger_messages(
            option=option_text(option),
            mechanism=mechanism,
            relatives_json=relatives_json,
            records_json=json.dumps(records, ensure_ascii=False, indent=1),
        )
        outcome = call_with_retry(
            SCHEME_LEDGER_STEP,
            lambda: backend.structured(
                step=SCHEME_LEDGER_STEP,
                messages=messages,
                wire=SchemeLedgerWire,
                max_output_tokens=SCHEME_LEDGER_MAX_OUTPUT_TOKENS,
                prompt_version=SCHEME_LEDGER_PROMPT_VERSION,
            ),
            lambda wire: wire,
            event="scheme_ledger",
        )
        for call_usage in outcome.usages:
            usage.add(call_usage)
        if outcome.value is None:
            raise RuntimeError("the scheme ledger call failed after its retry")
        handles = {record["id"] for record in records}
        dropped = 0
        ledger = {
            "prompt_version": SCHEME_LEDGER_PROMPT_VERSION,
            **scrub_nul_deep(outcome.value.model_dump(mode="json")),
        }
        for scheme in ledger["schemes"]:
            scheme["documents"], lost = known_handles(scheme["documents"], handles)
            dropped += lost
        for named in ledger["named_not_held"]:
            named["named_in"], lost = known_handles(named["named_in"], handles)
            dropped += lost
        ledger["dropped_handles"] = dropped
    io.at_end(
        lambda conn: set_assessment(
            conn, task_id=task_id, option_assessment_id=row.option_assessment_id,
            scheme_ledger=ledger,
        )
    )
    summary = {
        "schemes": len(ledger.get("schemes", [])),
        "named_not_held": len(ledger.get("named_not_held", [])),
        "records": len(records),
        "dropped_handles": ledger.get("dropped_handles", 0),
        "made": int(stored.scheme_ledger is None),
        "usage_totals": usage.payload(),
    }
    log.info(
        "scheme_ledger.summary", **{k: v for k, v in summary.items() if k != "usage_totals"}
    )
    return summary
