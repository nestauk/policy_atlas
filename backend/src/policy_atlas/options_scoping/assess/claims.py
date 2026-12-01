"""The ``option_claims`` step: the option's chain, its claims and the balance of each.

The chain is Theory of change's own graph (``theory_of_change/graph.py``),
built from the stored ``happened`` paper: one box for each chain box, one link
for each step (its sentence and at most two conditions, by that capability's
own rule), one success pathway over the steps in order, and the leap as the
critical link. It is checked by that capability's ``check_graph`` as drawn,
and its stricter form by its ``link_problem`` (each step's layers) and
``pathway_problem`` (layer order, from the input to the impact). Any problem
gets one repair call; a chain that still fails the as-drawn check fails the
step, and one left with only form problems is stored with them recorded.

Then each step's documents (the held ones its ``documents`` name, best screen
worth first, at most :data:`PLACEMENT_DOCUMENT_LIMIT`) are placed against it,
one call for each step, side by side under ``READ_SLOTS``. A placement's quote
must be found in its document by the shared ``QuoteMatcher``, else it is
removed and counted (a ``not_about`` placement needs none). The balance of a
step is Theory of change's ``link_verdict``, called unchanged, with each
document's stored appraisal. Beside it, a count by scheme: the schemes whose
documents support, are mixed, or refute, and the documents on no scheme.

Everything is stored on ``option_assessment.chain`` through ``chain_to_json``.
A chain stored by any generation of the same option and design version is
used again with no call.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core import tracing
from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.prompt_fields import scrub_nul_deep
from policy_atlas.core.schema import (
    option_assessment,
    source_appraisal_result,
    source_classification_result,
    source_snapshot,
    task_source_snapshot,
)
from policy_atlas.core.usage import UsageAccumulator, UsageResult
from policy_atlas.evidence_search.extract.quote_verify import QuoteMatcher, build_basis
from policy_atlas.options_scoping.assess.chain_repair_prompt import (
    OPTION_CHAIN_REPAIR_MAX_OUTPUT_TOKENS,
    OPTION_CHAIN_REPAIR_PROMPT_VERSION,
    OptionChainRepairWire,
    build_option_chain_repair_messages,
)
from policy_atlas.options_scoping.assess.inputs import (
    first_reads,
    held_documents,
    option_row,
    option_text,
)
from policy_atlas.options_scoping.assess.placement_prompt import (
    OPTION_PLACEMENT_MAX_OUTPUT_TOKENS,
    OPTION_PLACEMENT_PROMPT_VERSION,
    OptionPlacementWire,
    build_option_placement_messages,
)
from policy_atlas.options_scoping.assess.store import assessment_for_step, stored_for_option
from policy_atlas.options_scoping.baseline.ledger import resolve_sources
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.model_calls import CallOutcome, call_with_retry
from policy_atlas.options_scoping.reads.handles import document_handle
from policy_atlas.options_scoping.reads.limits import FIRST_READ_WIDTH, READ_SLOTS
from policy_atlas.options_scoping.reads.lines import DocumentText, load_documents
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.theory_of_change.check.grade import (
    VERDICT_LABELS,
    DocAppraisal,
    Judgement,
    link_verdict,
    trusted_publisher,
)
from policy_atlas.theory_of_change.check.shared import MODELLING_TYPE
from policy_atlas.theory_of_change.graph import (
    Box,
    Graph,
    Link,
    Pathway,
    chain_to_json,
    check_graph,
    link_problem,
    pathway_problem,
    trim_conditions,
)

log = structlog.get_logger()

#: The route steps of the one chain repair and of each step's placement call.
OPTION_CHAIN_REPAIR_STEP = "option_chain_repair"
OPTION_PLACEMENT_STEP = "option_placement"

#: The most documents placed against one step, best screen worth first.
PLACEMENT_DOCUMENT_LIMIT = 12

#: The key of the chain's one pathway.
_PATHWAY = "p1"

#: The support words that count for and against a step in the count by scheme.
_FOR = frozenset({"strong", "weak"})
_AGAINST = frozenset({"refutes"})


@dataclass(frozen=True)
class _Drawn:
    """The chain as the analyst (or the repair) gave it."""

    boxes: list[dict[str, Any]]
    links: list[dict[str, Any]]
    leap: str


def _graph(chain: _Drawn) -> Graph:
    conditions = trim_conditions([list(link.get("conditions") or []) for link in chain.links])
    return Graph(
        boxes={
            str(box["ref"]): Box(
                key=str(box["ref"]), layer=str(box["layer"]), text=str(box["text"])
            )
            for box in chain.boxes
        },
        links={
            str(link["ref"]): Link(
                key=str(link["ref"]),
                source=str(link["source"]),
                target=str(link["target"]),
                sentence=str(link.get("sentence") or ""),
                conditions=kept,
            )
            for link, kept in zip(chain.links, conditions, strict=True)
        },
        pathways=[
            Pathway(key=_PATHWAY, kind="success", links=[str(link["ref"]) for link in chain.links])
        ],
    )


def _problems(graph: Graph, leap: str) -> tuple[list[str], list[str]]:
    """``(as-drawn problems, stricter form problems)``, by Theory of change's own checks."""
    drawn = check_graph(graph, as_drawn=True)
    if leap not in graph.links:
        drawn.append(f"the leap {leap} is not a step")
    form: list[str] = []
    for link in graph.links.values():
        source, target = graph.boxes.get(link.source), graph.boxes.get(link.target)
        if source is not None and target is not None:
            reason = link_problem(source.layer, target.layer)
            if reason:
                form.append(f"step {link.key}: {reason}")
    if graph.pathways and graph.pathways[0].links:
        reason = pathway_problem(graph, graph.pathways[0])
        if reason and reason not in drawn:
            form.append(reason)
    return drawn, form


def _repair(
    backend: ReadsBackend, *, option: str, chain: _Drawn, problems: list[str]
) -> CallOutcome[OptionChainRepairWire]:
    messages = build_option_chain_repair_messages(
        option=option,
        chain_json=json.dumps(
            {"boxes": chain.boxes, "links": chain.links, "leap": chain.leap},
            ensure_ascii=False,
            indent=1,
        ),
        problems_json=json.dumps(problems, ensure_ascii=False, indent=1),
    )
    return call_with_retry(
        OPTION_CHAIN_REPAIR_STEP,
        lambda: backend.structured(
            step=OPTION_CHAIN_REPAIR_STEP,
            messages=messages,
            wire=OptionChainRepairWire,
            max_output_tokens=OPTION_CHAIN_REPAIR_MAX_OUTPUT_TOKENS,
            prompt_version=OPTION_CHAIN_REPAIR_PROMPT_VERSION,
        ),
        lambda wire: wire,
        event="option_chain_repair",
    )


def task_appraisals(
    conn: Connection, *, task_id: uuid.UUID, ids: Sequence[uuid.UUID]
) -> dict[str, DocAppraisal]:
    """Each document's appraisal, from the rows the shared appraise and classify steps wrote.

    The same values Theory of change builds for a judged document
    (``check/shared.py::appraisals_for``), read from any scope of the task (the
    option walk's own ``classify`` and ``appraise`` steps, or an earlier walk
    of the task): the newest appraisal score, the
    newest evidence type (a modelling study), and whether a web page's
    publisher is trusted.

    Args:
        conn: Open connection.
        task_id: The task.
        ids: The documents.

    Returns:
        Document id (text) → its appraisal; a document never appraised has
        ``score=None``.
    """
    if not ids:
        return {}
    scores = {
        row.task_source_snapshot_id: row.quality_score
        for row in conn.execute(
            select(
                source_appraisal_result.c.task_source_snapshot_id,
                source_appraisal_result.c.quality_score,
            )
            .where(source_appraisal_result.c.task_id == task_id)
            .where(source_appraisal_result.c.task_source_snapshot_id.in_(list(ids)))
            .order_by(source_appraisal_result.c.appraised_at)
        )
    }
    types = {
        row.task_source_snapshot_id: row.primary_evidence_type
        for row in conn.execute(
            select(
                source_classification_result.c.task_source_snapshot_id,
                source_classification_result.c.primary_evidence_type,
            )
            .where(source_classification_result.c.task_id == task_id)
            .where(source_classification_result.c.task_source_snapshot_id.in_(list(ids)))
            .order_by(source_classification_result.c.classified_at)
        )
    }
    web = {
        row.task_source_snapshot_id: trusted_publisher(row.source_locator)
        for row in conn.execute(
            select(task_source_snapshot.c.task_source_snapshot_id, source_snapshot.c.source_locator)
            .join(
                source_snapshot,
                source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
            )
            .where(task_source_snapshot.c.task_id == task_id)
            .where(task_source_snapshot.c.task_source_snapshot_id.in_(list(ids)))
            .where(source_snapshot.c.metadata["backend"].astext == "web")
        )
    }
    return {
        str(tss): DocAppraisal(
            score=scores.get(tss),
            web=tss in web,
            modelling=types.get(tss) == MODELLING_TYPE,
            trusted=web.get(tss, False),
        )
        for tss in ids
    }


def _quote_lines(document: DocumentText | None, quote: str | None) -> tuple[int, int] | None:
    """The line range a quote is found on in the document, or ``None`` when it is not found."""
    if document is None or not quote or not quote.strip():
        return None
    # Each line is its own segment, so the match's spans name the lines it touches.
    match = QuoteMatcher(
        build_basis([(str(line.number), line.text) for line in document.lines])
    ).find(quote)
    numbers = [int(span.chunk_id) for span in match.spans if span.chunk_id is not None]
    if match.status == "failed" or not numbers:
        return None
    return min(numbers), max(numbers)


def by_scheme(
    placements: Sequence[Mapping[str, Any]], ledger: Mapping[str, Any] | None
) -> dict[str, int]:
    """Count a step's placements by scheme: one scheme counts once, however many documents.

    A scheme supports when every placed document of it supports the step
    (strong or weak), refutes when every one refutes, and is mixed otherwise.

    Args:
        placements: The step's stored placements (``document``, ``support``).
        ledger: The stored scheme ledger (each scheme's ``documents`` are handles).

    Returns:
        ``supporting``, ``mixed``, ``refuting`` (schemes) and ``no_scheme``
        (placed documents on no scheme).
    """
    placed = {p["document"]: p["support"] for p in placements if p["support"] != "not_about"}
    counts = {"supporting": 0, "mixed": 0, "refuting": 0, "no_scheme": 0}
    on_a_scheme: set[str] = set()
    for scheme in (ledger or {}).get("schemes", []):
        handles = [h for h in scheme.get("documents", []) if h in placed]
        on_a_scheme.update(handles)
        supports = [placed[h] for h in handles]
        if not supports:
            continue
        if all(s in _FOR for s in supports):
            counts["supporting"] += 1
        elif all(s in _AGAINST for s in supports):
            counts["refuting"] += 1
        else:
            counts["mixed"] += 1
    counts["no_scheme"] = len(set(placed) - on_a_scheme)
    return counts


def placement_judgement(placement: Mapping[str, Any]) -> Judgement:
    """A stored placement as Theory of change's ``Judgement``.

    Args:
        placement: One stored placement.

    Returns:
        Its document, support, relevance and model robustness.
    """
    return Judgement(
        document_id=placement["document_id"],
        support=placement["support"],
        relevance=int(placement["relevance"]),
        robust_model=placement["robust_model"],
    )


def verdict_of(placements: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """A step's balance: ``link_verdict`` over its stored placements and their appraisals.

    Args:
        placements: The step's stored placements, each with the ``appraisal`` used.

    Returns:
        ``verdict``, ``label``, ``near_threshold``, ``total_weight``,
        ``mean_support``, ``refute_share`` and ``n_documents``.
    """
    result = link_verdict(
        [placement_judgement(p) for p in placements],
        {p["document_id"]: DocAppraisal(**p["appraisal"]) for p in placements},
    )
    return {**asdict(result), "label": VERDICT_LABELS[result.verdict]}


def option_claims_scope(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Build, check and store the option's chain, its placements and each step's balance.

    Args:
        conn: The step's connection; the chain commits with the step.
        task_id: The task.
        run_id: This component run.
        context: The option walk's intent record; it names the assessment row.
        backend: The reads model seam.
        connect: Unused: the state stays ``analysing``.

    Returns:
        ``claims`` (steps), ``made`` (0 when a stored chain was used),
        ``repaired``, ``form_problems``, ``placements``, ``quotes_removed``,
        ``unknown_documents`` and ``usage_totals``.

    Raises:
        RuntimeError: If no ``happened`` paper is stored, a placement call
            fails after its retry, or the chain still fails its as-drawn check
            after the repair.
    """
    del run_id, connect
    row = assessment_for_step(conn, task_id=task_id, context=context)
    stored = stored_for_option(
        conn, task_id=task_id, option_id=row.option_id, design_version=row.design_version
    )
    if stored.chain is not None:
        _store(
            conn, task_id=task_id, option_assessment_id=row.option_assessment_id, chain=stored.chain
        )
        return {"claims": len(stored.chain.get("links", [])), "made": 0}
    paper = stored.papers.get("happened")
    if paper is None:
        raise RuntimeError("the happened paper is not stored")
    meta = paper.meta or {}
    option = option_text(option_row(conn, task_id=task_id, option_id=row.option_id))
    usage = UsageAccumulator()

    drawn_chain = _Drawn(
        boxes=list(meta.get("boxes") or []),
        links=list(meta.get("links") or []),
        leap=str(meta.get("leap") or ""),
    )
    graph = _graph(drawn_chain)
    drawn, form = _problems(graph, drawn_chain.leap)
    repaired = False
    if drawn or form:
        outcome = _repair(backend, option=option, chain=drawn_chain, problems=drawn + form)
        for call_usage in outcome.usages:
            usage.add(call_usage)
        if outcome.value is not None:
            answer = scrub_nul_deep(outcome.value.model_dump(mode="json"))
            drawn_chain = _Drawn(boxes=answer["boxes"], links=answer["links"], leap=answer["leap"])
            graph = _graph(drawn_chain)
            drawn, form = _problems(graph, drawn_chain.leap)
            repaired = True
    if drawn:
        raise RuntimeError("the option's chain fails its check: " + "; ".join(drawn))

    held = set(held_documents(conn, task_id=task_id, scope_id=context.scope_id))
    screen = (row.basis or {}).get("documents", {})
    unknown = 0
    per_link: dict[str, list[uuid.UUID]] = {}
    for link in drawn_chain.links:
        resolved, unresolved = resolve_sources(
            conn, task_id=task_id, handles=link.get("documents") or [], held=held
        )
        unknown += unresolved
        ids = [uuid.UUID(tss) for tss in resolved]
        ids.sort(key=lambda tss: -(screen.get(str(tss), {}).get("worth") or 0))
        per_link[str(link["ref"])] = ids[:PLACEMENT_DOCUMENT_LIMIT]
    every = list(dict.fromkeys(tss for ids in per_link.values() for tss in ids))
    reads = first_reads(conn, task_id=task_id, ids=every)
    texts = load_documents(conn, task_id=task_id, task_source_snapshot_ids=every)
    appraisals = task_appraisals(conn, task_id=task_id, ids=every)

    def entry(tss: uuid.UUID) -> dict[str, Any]:
        read = reads.get(tss, {})
        return {
            "id": document_handle(tss),
            "card": read.get("card"),
            "kind": read.get("publisher_kind"),
            "about": screen.get(str(tss), {}).get("about"),
            "notes": read.get("notes", []),
        }

    def place(link: Link) -> CallOutcome[OptionPlacementWire]:
        step = {
            "id": link.key,
            "sentence": link.sentence,
            "from": graph.boxes[link.source].text,
            "to": graph.boxes[link.target].text,
            "conditions": link.conditions,
        }
        messages = build_option_placement_messages(
            option=option,
            step=json.dumps(step, ensure_ascii=False),
            documents_json=json.dumps(
                [entry(tss) for tss in per_link[link.key]], ensure_ascii=False, indent=1
            ),
        )

        def once() -> UsageResult[OptionPlacementWire]:
            with READ_SLOTS:
                return backend.structured(
                    step=OPTION_PLACEMENT_STEP,
                    messages=messages,
                    wire=OptionPlacementWire,
                    max_output_tokens=OPTION_PLACEMENT_MAX_OUTPUT_TOKENS,
                    prompt_version=OPTION_PLACEMENT_PROMPT_VERSION,
                )

        return call_with_retry(
            OPTION_PLACEMENT_STEP, once, lambda wire: wire, event="option_placement"
        )

    to_place = [link for link in graph.links.values() if per_link.get(link.key)]
    outcomes: dict[str, CallOutcome[OptionPlacementWire]] = {}
    if to_place:
        with ThreadPoolExecutor(
            max_workers=min(FIRST_READ_WIDTH, len(to_place)), thread_name_prefix="placement"
        ) as pool:
            futures = {
                link.key: tracing.submit_with_context(pool, place, link) for link in to_place
            }
        outcomes = {key: future.result() for key, future in futures.items()}

    quotes_removed = placed = 0
    extras: dict[str, dict[str, object]] = {}
    known = {str(link["ref"]): link for link in drawn_chain.links}
    for step in graph.links.values():
        placed_by = outcomes.get(step.key)
        answered = []
        if placed_by is not None:
            for call_usage in placed_by.usages:
                usage.add(call_usage)
            if placed_by.value is None:
                raise RuntimeError(f"the placement call for step {step.key} failed")
            answered = placed_by.value.placements
        by_handle = {document_handle(tss): tss for tss in per_link.get(step.key, [])}
        placements: list[dict[str, Any]] = []
        for item in answered:
            tss = by_handle.get(item.document.strip().upper())
            if tss is None or any(p["document_id"] == str(tss) for p in placements):
                continue
            lines = None
            if item.support != "not_about":
                lines = _quote_lines(texts.get(tss), item.quote)
                if lines is None:
                    quotes_removed += 1
                    continue
            placements.append(
                scrub_nul_deep(
                    {
                        "document_id": str(tss),
                        "document": document_handle(tss),
                        "support": item.support,
                        "quote": item.quote,
                        "line_from": lines[0] if lines else None,
                        "line_to": lines[1] if lines else None,
                        "relevance": item.relevance,
                        "relevance_reason": item.relevance_reason,
                        "robust_model": item.robust_model,
                        "appraisal": asdict(appraisals[str(tss)]),
                    }
                )
            )
        placed += len(placements)
        extras[step.key] = {
            "known": str(known[step.key].get("known") or ""),
            "documents": [document_handle(tss) for tss in per_link.get(step.key, [])],
            "placements": placements,
            "verdict": verdict_of(placements),
            "by_scheme": by_scheme(placements, row.scheme_ledger),
        }

    counts = {
        "placements": placed,
        "quotes_removed": quotes_removed,
        "unknown_documents": unknown,
        "form_problems": len(form),
        "repaired": repaired,
    }
    chain = chain_to_json(
        graph,
        critical_link=drawn_chain.leap,
        link_extras=extras,
        leap_why=str(meta.get("leap_why") or ""),
        form_problems=form,
        counts=counts,
    )
    _store(conn, task_id=task_id, option_assessment_id=row.option_assessment_id, chain=chain)
    summary = {"claims": len(graph.links), "made": 1, **counts, "usage_totals": usage.payload()}
    log.info("option_claims.stored", **{k: v for k, v in summary.items() if k != "usage_totals"})
    return summary


def _store(
    conn: Connection, *, task_id: uuid.UUID, option_assessment_id: uuid.UUID, chain: Any
) -> None:
    conn.execute(
        option_assessment.update()
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_assessment_id == option_assessment_id)
        .values(chain=chain)
    )
