"""The ``option_map`` step: one call maps the option's documents for the analysts.

The call gets one catalogue entry for each held document: the read tools'
catalogue (handle, title, year, publisher kind, text held, card) with, from
its first read and the screen, its kind, what it is about, the schemes it
names and the topics its notes cover. The answer is stored on
``option_assessment.map``. A handle in the answer that names no held document
is dropped and counted. A map stored by any generation of the same option and
design version is used again with no call, and stored on this generation's row too.
"""

from __future__ import annotations

import json
import uuid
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
)
from policy_atlas.options_scoping.assess.map_prompt import (
    OPTION_MAP_MAX_OUTPUT_TOKENS,
    OPTION_MAP_PROMPT_VERSION,
    OptionMapWire,
    build_option_map_messages,
)
from policy_atlas.options_scoping.assess.scheme_ledger import known_handles
from policy_atlas.options_scoping.assess.store import (
    assessment_for_step,
    set_assessment,
    stored_for_option,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.model_calls import call_with_retry
from policy_atlas.options_scoping.reads.handles import document_handle
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.reads.tools import DocumentTools
from policy_atlas.options_scoping.suggest.suggest import walk_plan
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()

#: The route step of the map call.
OPTION_MAP_STEP = "option_map"


def option_catalogue(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    held: list[uuid.UUID],
    screened: dict[str, Any],
) -> list[dict[str, Any]]:
    """One entry for each held document, as the map call reads it.

    Args:
        conn: Open connection.
        task_id: The task.
        held: The option's held documents.
        screened: ``basis.documents``: the screen's decision on each.

    Returns:
        The read tools' catalogue entries (the handle as ``id``) with ``kind``, ``about``,
        ``schemes`` (names) and ``topics`` added, in handle order.
    """
    tools = DocumentTools(
        db=conn,
        task_id=task_id,
        held=frozenset(held),
        purpose="analyst",
        step=OPTION_MAP_STEP,
        prompt_version=OPTION_MAP_PROMPT_VERSION,
    )
    reads = first_reads(conn, task_id=task_id, ids=held)
    by_handle = {document_handle(tss_id): tss_id for tss_id in held}
    entries = []
    for entry in tools.catalogue()["documents"]:
        tss_id = by_handle[entry["document"]]
        read = reads.get(tss_id, {})
        entries.append(
            {
                "id": entry.pop("document"),
                **entry,
                "kind": read.get("kind"),
                "about": screened.get(str(tss_id), {}).get("about"),
                "schemes": [scheme.get("name") for scheme in read.get("schemes", [])],
                "topics": sorted({note.get("topic") for note in read.get("notes", [])} - {None}),
            }
        )
    return entries


@short_transactions
def option_map_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Write the map of the option's documents and store it.

    Args:
        target: The step's database access (or one open connection). The
            call runs holding no connection; the map commits with the step's end.
        task_id: The task.
        run_id: This component run.
        context: The option walk's intent record; it names the assessment row.
        backend: The reads model seam.
        connect: Opens one short committed transaction (unused: the state
            stays ``analysing``).

    Returns:
        ``themes``, ``core``, ``documents`` (entries sent), ``dropped_handles``,
        ``made`` and ``usage_totals``.

    Raises:
        RuntimeError: If the call fails after its retry.
    """
    del connect
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    usage = UsageAccumulator()
    catalogue: list[dict[str, Any]] = []
    with io.read() as conn:
        row = assessment_for_step(conn, task_id=task_id, context=context)
        stored = stored_for_option(
            conn, task_id=task_id, option_id=row.option_id, design_version=row.design_version
        )
        if stored.map is None:
            plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
            held = held_documents(conn, task_id=task_id, scope_id=context.scope_id)
            catalogue = option_catalogue(
                conn, task_id=task_id, held=held, screened=(row.basis or {}).get("documents", {})
            )
            messages = build_option_map_messages(
                question=plan.question,
                where=plan.where.text,
                option=option_text(option_row(conn, task_id=task_id, option_id=row.option_id)),
                catalogue_json=json.dumps(catalogue, ensure_ascii=False, indent=1),
            )
    if stored.map is not None:
        mapped = dict(stored.map)
    else:
        outcome = call_with_retry(
            OPTION_MAP_STEP,
            lambda: backend.structured(
                step=OPTION_MAP_STEP,
                messages=messages,
                wire=OptionMapWire,
                max_output_tokens=OPTION_MAP_MAX_OUTPUT_TOKENS,
                prompt_version=OPTION_MAP_PROMPT_VERSION,
            ),
            lambda wire: wire,
            event="option_map",
        )
        for call_usage in outcome.usages:
            usage.add(call_usage)
        if outcome.value is None:
            raise RuntimeError("the option map call failed after its retry")
        handles = {entry["id"] for entry in catalogue}
        dropped = 0
        mapped = {
            "prompt_version": OPTION_MAP_PROMPT_VERSION,
            **scrub_nul_deep(outcome.value.model_dump(mode="json")),
        }
        for question in mapped["questions"]:
            for theme in question["themes"]:
                theme["documents"], lost = known_handles(theme["documents"], handles)
                dropped += lost
        core = []
        for item in mapped["core"]:
            kept, lost = known_handles([item["id"]], handles)
            dropped += lost
            if kept:
                core.append({**item, "id": kept[0]})
        mapped["core"] = core
        mapped["dropped_handles"] = dropped
    io.at_end(
        lambda conn: set_assessment(
            conn, task_id=task_id, option_assessment_id=row.option_assessment_id, map=mapped
        )
    )
    summary = {
        "themes": sum(len(question["themes"]) for question in mapped.get("questions", [])),
        "core": len(mapped.get("core", [])),
        "documents": len(catalogue),
        "dropped_handles": mapped.get("dropped_handles", 0),
        "made": int(stored.map is None),
        "usage_totals": usage.payload(),
    }
    log.info("option_map.summary", **{k: v for k, v in summary.items() if k != "usage_totals"})
    return summary
