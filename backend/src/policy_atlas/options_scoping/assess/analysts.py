"""The ``option_analysts`` step: six working papers on one option.

``status``, ``happened``, ``views`` and ``takes`` run side by side; then
``here`` and ``impact`` run side by side, each given the first four papers'
text under their questions. In each wave, the papers that share a response
format share a cached start: the first starts at once and the others when its
first model turn has returned (``happened`` has a format of its own). Each
analyst is the shared tool loop
(:func:`~policy_atlas.options_scoping.reads.analyst.run_analyst`) over the
documents of the option's scope that passed its screen, with the four read
tools (the catalogue among them).

Each finished paper is stored at once, in a transaction of its own, as a
``scoping_paper`` row naming the assessment: its Markdown as ``content``; its
other emission fields (for ``happened`` also the chain: ``boxes``,
``links``, ``leap``, ``leap_why``) and the analyst's counts as ``meta``. A paper of a kind
stored by any generation of the same option and design version is not
written again. An analyst that fails after the built retries fails the step,
and the others' papers stay stored.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

import structlog
from sqlalchemy.engine import Connection

from policy_atlas.core import tracing
from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.usage import UsageAccumulator
from policy_atlas.options_scoping.assess.analyst_prompt import (
    OPTION_ANALYST_PROMPT_VERSION,
    OPTION_FIRST_PAPERS,
    OPTION_LAST_PAPERS,
    OPTION_PAPER_QUESTIONS,
    OptionPaperKind,
    build_option_analyst_brief,
    option_paper_wire,
)
from policy_atlas.options_scoping.assess.inputs import (
    held_documents,
    ledger_json,
    option_row,
    option_text,
    search_plan_parts,
    status_text,
)
from policy_atlas.options_scoping.assess.store import (
    assessment_for_step,
    stored_for_option,
)
from policy_atlas.options_scoping.baseline.analysts import store_paper
from policy_atlas.options_scoping.baseline.ledger import capability_run_of
from policy_atlas.options_scoping.baseline.text import baseline_full_text
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.analyst import (
    AnalystResult,
    Gate,
    leader_gates,
    run_analyst,
)
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.reads.tools import DocumentTools
from policy_atlas.options_scoping.suggest.suggest import walk_plan
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()

#: The route step of every option analyst's turns.
OPTION_ANALYST_STEP = "option_analyst"

_SCHEME_KINDS = (
    ("option", "of the option itself"),
    ("near_relative", "near relatives"),
    ("analogue", "analogues"),
)


def counts_line(documents: Sequence[Mapping[str, Any]], ledger: Mapping[str, Any] | None) -> str:
    """The analysts' line of counts: documents held, read in full, abstract only, schemes.

    Args:
        documents: The read tools' catalogue entries.
        ledger: The stored scheme ledger.

    Returns:
        One plain line.
    """
    full = sum(1 for document in documents if document["text"] == "full text")
    kinds = Counter(scheme.get("kind") for scheme in (ledger or {}).get("schemes", []))
    schemes = ", ".join(f"{kinds.get(kind, 0)} {words}" for kind, words in _SCHEME_KINDS)
    return (
        f"{len(documents)} documents held: {full} read in full, "
        f"{len(documents) - full} abstract only. Schemes: {schemes}."
    )


def papers_text(papers: Mapping[str, str]) -> str:
    """The first four papers as the last two analysts read them: each under its question.

    Args:
        papers: Each paper's Markdown by kind.

    Returns:
        The papers' text, in the order of the first four.
    """
    return "\n\n".join(
        f"QUESTION: {OPTION_PAPER_QUESTIONS[kind]}\n\n{papers[kind]}"
        for kind in OPTION_FIRST_PAPERS
        if kind in papers
    )


def core_notes(tools: DocumentTools, option_map: Mapping[str, Any] | None) -> str:
    """The notes of each core document the option map marks, as the analysts' tool returns them.

    Args:
        tools: The analysts' read tools.
        option_map: The stored option map.

    Returns:
        One line for each core document that is held: its ``document_notes``
        result as the JSON text a tool result is sent as; empty when the map
        marks none.
    """
    results = [tools.document_notes(entry["id"]) for entry in (option_map or {}).get("core", [])]
    return "\n".join(
        json.dumps(result, ensure_ascii=False, sort_keys=True)
        for result in results
        if "error" not in result
    )


@short_transactions
def option_analysts_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Write the option's six working papers, storing each as it is finished.

    Args:
        target: The step's database access (or one open connection); it
            only reads, in a short transaction before the analysts start.
        task_id: The task.
        run_id: This component run.
        context: The option walk's intent record; it names the assessment row.
        backend: The reads model seam.
        connect: Opens one short committed transaction: each line read and
            each finished paper commits on its own, so it outlasts a failure
            of the step.

    Returns:
        ``papers`` (stored for the option), ``written`` (made now),
        ``tool_calls``, ``ran_out`` (papers whose tool calls ran out) and
        ``usage_totals``.

    Raises:
        RuntimeError: If an analyst fails after the built retries.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    with io.read() as conn:
        row = assessment_for_step(conn, task_id=task_id, context=context)
        walk = capability_run_of(conn, run_id)
        stored = stored_for_option(
            conn, task_id=task_id, option_id=row.option_id, design_version=row.design_version
        )
        plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
        option = option_row(conn, task_id=task_id, option_id=row.option_id)
        held = frozenset(held_documents(conn, task_id=task_id, scope_id=context.scope_id))
        baseline = baseline_full_text(conn, task_id, cited=False)
    mechanism, _ = search_plan_parts(row.search_plan)
    tools = DocumentTools(
        db=connect,
        task_id=task_id,
        held=held,
        purpose="analyst",
        step=OPTION_ANALYST_STEP,
        prompt_version=OPTION_ANALYST_PROMPT_VERSION,
        capability_run_id=walk,
    )
    inputs = {
        "question": plan.question,
        "where": plan.where.text,
        "today": date.today().isoformat(),
        "option": option_text(option),
        "mechanism": mechanism,
        "status": status_text(option),
        "baseline": baseline,
        "counts": counts_line(tools.catalogue()["documents"], row.scheme_ledger),
        "ledger_json": ledger_json(row.scheme_ledger),
        "map_json": json.dumps(row.map or {}, ensure_ascii=False, indent=1),
        "core_notes": core_notes(tools, row.map),
    }
    texts: dict[str, str] = {kind: paper.content for kind, paper in stored.papers.items()}
    made: dict[str, AnalystResult] = {}
    lock = threading.Lock()

    def analyse(kind: OptionPaperKind, other_papers: str, gate: Gate) -> None:
        result = run_analyst(
            step=OPTION_ANALYST_STEP,
            brief=build_option_analyst_brief(kind=kind, other_papers=other_papers, **inputs),
            wire=option_paper_wire(kind),
            tools=tools,
            backend=backend,
            prompt_version=OPTION_ANALYST_PROMPT_VERSION,
            gate=gate,
        )
        # Stored the moment it is finished.
        with connect() as db:
            store_paper(
                db,
                task_id=task_id,
                capability_run_id=walk,
                kind=kind,
                result=result,
                option_assessment_id=row.option_assessment_id,
            )
        with lock:
            made[kind] = result
            texts[kind] = result.paper.paper_markdown

    def run_side_by_side(kinds: Sequence[OptionPaperKind], other_papers: str) -> None:
        todo = [kind for kind in kinds if kind not in texts]
        if not todo:
            return
        # Papers of one response format share a cached start: the others wait
        # for the first one's first turn.
        gates = leader_gates(todo, option_paper_wire)
        # Leaving the pool waits for every analyst, so each finished paper is
        # stored before the first failure is raised.
        with ThreadPoolExecutor(max_workers=len(todo), thread_name_prefix="analyst") as pool:
            futures = [
                tracing.submit_with_context(pool, analyse, kind, other_papers, gates[kind])
                for kind in todo
            ]
        for future in futures:
            future.result()

    run_side_by_side(OPTION_FIRST_PAPERS, "")
    run_side_by_side(OPTION_LAST_PAPERS, papers_text(texts))

    usage = UsageAccumulator()
    for result in made.values():
        usage.add_payload(result.usage_totals)
    summary = {
        "papers": len(texts),
        "written": len(made),
        "tool_calls": sum(result.tool_calls for result in made.values()),
        "ran_out": sum(1 for result in made.values() if result.tool_calls_ran_out),
        "usage_totals": usage.payload(),
    }
    log.info(
        "option_analysts.summary",
        **{key: value for key, value in summary.items() if key != "usage_totals"},
    )
    return summary
