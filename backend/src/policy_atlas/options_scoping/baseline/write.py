"""The ``baseline_write`` step: one writer, from the papers, the drivers and the ledger.

The writer runs through the shared writer pattern
(:func:`~policy_atlas.options_scoping.reads.write.write_sections`) with the
sections of :data:`~policy_atlas.options_scoping.baseline.write_prompt.BASELINE_SECTIONS`.
Its ``driver_links`` fill each stored driver's measures. The section list is
stored in a ``synthesis_result`` row, as Evidence search's report is, so
``GET /tasks/{id}/artefact`` and the baseline check-in find the baseline.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core.schema import baseline_driver, synthesis_result
from policy_atlas.evidence_search.synthesis.grounding_judge import (
    JUDGE_PROMPT_VERSION,
    GroundingJudgeBackend,
)
from policy_atlas.options_scoping.baseline.analyst_prompt import (
    BASELINE_FIRST_PAPERS,
    BASELINE_LAST_PAPER,
)
from policy_atlas.options_scoping.baseline.analysts import papers_text, stored_papers
from policy_atlas.options_scoping.baseline.ledger import (
    capability_run_of,
    ids_of_labels,
    ledger_json,
    load_ledger,
)
from policy_atlas.options_scoping.baseline.write_prompt import (
    BASELINE_SECTIONS,
    BASELINE_WRITE_MAX_OUTPUT_TOKENS,
    BASELINE_WRITE_PROMPT_VERSION,
    BaselineWire,
    build_baseline_write_messages,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.first_read import chosen_documents
from policy_atlas.options_scoping.reads.handles import document_handle
from policy_atlas.options_scoping.reads.limits import BASELINE_READ_LIMIT
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.reads.repair_prompt import (
    SUMMARY_REPAIR_PROMPT_VERSION,
    WRITTEN_REPAIR_PROMPT_VERSION,
)
from policy_atlas.options_scoping.reads.write import SummaryJudge, write_sections
from policy_atlas.options_scoping.suggest.suggest import walk_plan
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()

#: The route steps of the writer and of its sentence and summary repair calls.
BASELINE_WRITE_STEP = "baseline_write"
BASELINE_REPAIR_STEP = "baseline_write_repair"
BASELINE_SUMMARY_REPAIR_STEP = "baseline_write_summary_repair"
#: The baseline artefact's title when the plan has no short name.
BASELINE_ARTEFACT_TITLE = "Current policy and where it is heading"
#: What kind of artefact this is, as the artefact read model reports it.
BASELINE_TEMPLATE = "baseline"


@short_transactions
def baseline_write_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    judge: GroundingJudgeBackend,
    summary_judge: SummaryJudge,
) -> dict[str, Any]:
    """Write and store the baseline from the walk's stored papers, drivers and ledger.

    Args:
        target: The step's database access (or one open connection). The
            calls run holding no connection; the artefact, the drivers'
            measures and the ``synthesis_result`` are written with the step's end.
        task_id: The scoping task.
        run_id: This component run.
        context: The walk's intent record (the scope).
        backend: The reads model seam (writer and repair).
        judge: The built grounding judge.
        summary_judge: The built summary judge.

    Returns:
        ``artefact_id``, ``section_count``, the write's counts, ``drivers_linked``
        and ``usage_totals``.

    Raises:
        RuntimeError: If a paper is missing.
        WriteFailed: If no writer reply held the baseline's sections in order.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    with io.read() as conn:
        walk = capability_run_of(conn, run_id)
        plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
        papers = stored_papers(conn, task_id=task_id, capability_run_id=walk)
        kinds = (*BASELINE_FIRST_PAPERS, BASELINE_LAST_PAPER)
        missing = [kind for kind in kinds if kind not in papers]
        if missing:
            raise RuntimeError(f"the baseline papers {missing} are not stored")
        drivers = conn.execute(
            select(baseline_driver)
            .where(baseline_driver.c.task_id == task_id)
            .where(baseline_driver.c.capability_run_id == walk)
            .order_by(baseline_driver.c.position)
        ).all()
        entries = load_ledger(conn, task_id=task_id, capability_run_id=walk)
        held = chosen_documents(
            conn, task_id=task_id, scope_id=context.scope_id, limit=BASELINE_READ_LIMIT
        )
    messages = build_baseline_write_messages(
        question=plan.question,
        where=plan.where.text,
        today=date.today().isoformat(),
        papers=papers_text({kind: str(papers[kind].content) for kind in kinds}, kinds),
        drivers_json=json.dumps(
            [
                {
                    "name": driver.name,
                    "evidence": driver.evidence,
                    "size": driver.size,
                    "documents": [document_handle(uuid.UUID(s)) for s in driver.sources],
                }
                for driver in drivers
            ],
            ensure_ascii=False,
            indent=1,
        ),
        ledger_json=ledger_json(entries),
    )
    result = write_sections(
        io,
        task_id=task_id,
        capability_run_id=walk,
        title=plan.title.strip() or BASELINE_ARTEFACT_TITLE,
        intent=plan.question,
        sections=BASELINE_SECTIONS,
        messages=messages,
        wire=BaselineWire,
        step=BASELINE_WRITE_STEP,
        repair_step=BASELINE_REPAIR_STEP,
        summary_repair_step=BASELINE_SUMMARY_REPAIR_STEP,
        prompt_version=BASELINE_WRITE_PROMPT_VERSION,
        max_output_tokens=BASELINE_WRITE_MAX_OUTPUT_TOKENS,
        backend=backend,
        judge=judge,
        summary_judge=summary_judge,
        held=held,
    )

    measure_ids = {entry.label: str(entry.row.baseline_measure_id) for entry in entries}
    by_name = {driver.name: driver.baseline_driver_id for driver in drivers}
    links: list[tuple[uuid.UUID, list[str]]] = []
    for link in result.emission.driver_links:
        driver_id = by_name.get(link.driver)
        if driver_id is not None:
            links.append((driver_id, ids_of_labels(measure_ids, link.measures)))
    linked = len(links)

    counts = {
        **result.counts,
        "section_count": len(result.sections),
        "template": BASELINE_TEMPLATE,
    }
    result_row = dict(
        synthesis_result_id=uuid.uuid4(),
        task_id=task_id,
        evidence_scope_id=context.scope_id,
        run_id=run_id,
        artefact_id=result.artefact_id,
        synthesis_provenance={
            "prompt_versions": {
                "writer": BASELINE_WRITE_PROMPT_VERSION,
                "repair": WRITTEN_REPAIR_PROMPT_VERSION,
                "summary_repair": SUMMARY_REPAIR_PROMPT_VERSION,
                "judge": JUDGE_PROMPT_VERSION,
            },
            "steps": {
                "writer": BASELINE_WRITE_STEP,
                "repair": BASELINE_REPAIR_STEP,
                "summary_repair": BASELINE_SUMMARY_REPAIR_STEP,
            },
            "backend_modes": {"writer": getattr(backend, "mode", "unknown")},
        },
        blocks=[section.spec() for section in result.sections],
        counts=counts,
        flags={"flagged_sentences": result.counts["flagged"]},
        created_at=datetime.now(UTC),
    )

    def save(conn: Connection) -> None:
        for driver_id, ids in links:
            conn.execute(
                baseline_driver.update()
                .where(baseline_driver.c.baseline_driver_id == driver_id)
                .values(measures=ids)
            )
        conn.execute(synthesis_result.insert().values(**result_row))

    io.at_end(save)
    summary = {
        "artefact_id": str(result.artefact_id),
        "section_count": len(result.sections),
        "sentences": result.counts["sentences"],
        "quotes": result.counts["quotes"],
        "flagged": result.counts["flagged"],
        "repaired": result.counts["repaired"],
        "drivers_linked": linked,
        "usage_totals": result.usage_totals,
    }
    log.info(
        "baseline_write.stored", artefact_id=summary["artefact_id"], flagged=summary["flagged"]
    )
    return summary
