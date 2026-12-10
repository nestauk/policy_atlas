"""The ``page_write`` step: the option's page, from its papers, scheme ledger and chain.

One writer call through the shared writer pattern
(:func:`~policy_atlas.options_scoping.reads.write.write_sections`) with the
sections of :data:`~policy_atlas.options_scoping.assess.page_prompt.OPTION_PAGE_SECTIONS`.
Every step of the stored chain must have at least one paragraph of "What the
evidence shows" that names it, and no paragraph may name a step the chain does
not have: an answer that breaks this is malformed (one more attempt, then the
step fails).

The page is stored as one artefact with blocks. On the assessment row:
``headline`` (judged as a summary of the key findings, and left empty when it
fails), ``ratings``, ``artefact_id`` and ``sections``, each section as
the artefact read model reads a section spec (``title``, ``role``, ``key``,
``block_id``, ``summary_status``) with its ``heading`` and ``summary``; the
``evidence`` section also lists ``paragraphs`` (``index`` → ``step``), and the
``tried``, ``here`` and ``takes`` sections hold their table (``table``), each
row's cites resolved as a sentence's are. The page writes no
``synthesis_result`` row, so it never displaces the baseline as the task's
latest artefact.

A page stored by any generation of the same option and design version is used
again with no call. :func:`rewrite_page` writes the latest assessment's page
again from what is stored, with no search, read or analyst call.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import date
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.engine import Connection, Row

from policy_atlas.api.read_models.card_text import country_with_article
from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.prompt_fields import scrub_nul_deep
from policy_atlas.core.schema import option_assessment
from policy_atlas.evidence_search.synthesis.grounding_judge import GroundingJudgeBackend
from policy_atlas.options_scoping.assess.analyst_prompt import OPTION_PAPER_QUESTIONS
from policy_atlas.options_scoping.assess.inputs import (
    held_documents,
    ledger_json,
    option_row,
    option_text,
    status_text,
)
from policy_atlas.options_scoping.assess.page_prompt import (
    COMPARABLE_POLICIES_HEADING,
    OPTION_PAGE_MAX_OUTPUT_TOKENS,
    OPTION_PAGE_PROMPT_VERSION,
    OPTION_PAGE_SECTIONS,
    OptionPageWire,
    build_option_page_messages,
)
from policy_atlas.options_scoping.assess.store import (
    StoredForOption,
    assessment_for_step,
    latest_assessments,
    move_state,
    stored_for_option,
)
from policy_atlas.options_scoping.baseline.text import (
    baseline_full_text,
    block_ids,
    clean_text,
    stored_baseline,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.reads.write import (
    SummaryJudge,
    flagged_sentences,
    resolve_cites,
    write_sections,
)
from policy_atlas.options_scoping.suggest.suggest import walk_plan
from policy_atlas.runtime.scoping_plan import ScopingPlan
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()

#: The route steps of the page writer and of its one repair call.
PAGE_WRITE_STEP = "page_write"
PAGE_REPAIR_STEP = "page_write_repair"
PAGE_SUMMARY_REPAIR_STEP = "page_write_summary_repair"

#: Each table of the page and the key of the section it belongs to.
TABLE_SECTIONS: dict[str, str] = {"schemes": "tried", "conditions": "here", "takes": "takes"}

#: The page fields on the assessment row.
_PAGE_FIELDS = ("headline", "ratings", "artefact_id", "sections")


def page_chain(chain: dict[str, Any]) -> dict[str, Any]:
    """The chain as the writer reads it: boxes, steps with their ids and balances, the leap.

    Args:
        chain: ``option_assessment.chain``.

    Returns:
        ``boxes``, ``steps`` (each with ``id``, ``from``, ``to``, ``sentence``,
        ``known``, ``conditions``, ``balance``: the verdict in words with the
        documents counted for, mixed and against, and ``by_scheme``), ``leap``
        and ``leap_why``.
    """

    def count(link: dict[str, Any], supports: tuple[str, ...]) -> int:
        return sum(1 for p in link.get("placements", []) if p["support"] in supports)

    return {
        "boxes": [
            {"id": box["key"], "layer": box["layer"], "text": box["text"]}
            for box in chain.get("boxes", [])
        ],
        "steps": [
            {
                "id": link["key"],
                "from": link["source"],
                "to": link["target"],
                "sentence": link["sentence"],
                "known": link.get("known"),
                "conditions": link.get("conditions", []),
                "balance": {
                    "verdict": link["verdict"]["label"],
                    "documents": link["verdict"]["n_documents"],
                    "for": count(link, ("strong", "weak")),
                    "mixed": count(link, ("mixed",)),
                    "against": count(link, ("refutes",)),
                },
                "by_scheme": link.get("by_scheme"),
            }
            for link in chain.get("links", [])
        ],
        "leap": chain.get("critical_link"),
        "leap_why": chain.get("leap_why"),
    }


def _steps_check(step_ids: set[str]) -> Callable[[OptionPageWire], bool]:
    """Every step has a paragraph in "What the evidence shows", and no paragraph names another."""

    def check(reply: OptionPageWire) -> bool:
        evidence = next((s for s in reply.sections if s.key == "evidence"), None)
        if evidence is None:
            return False
        named = {
            p.step for p in evidence.paragraphs if p.step is not None and (p.sentences or p.bullets)
        }
        return named == step_ids

    return check


def papers_text(papers: dict[str, Row[Any]]) -> str:
    """An option's working papers as one text, each under its question.

    Args:
        papers: The newest ``scoping_paper`` row of each kind.

    Returns:
        The papers in the order of the questions.
    """
    return "\n\n".join(
        f"QUESTION: {question}\n\n{papers[kind].content}"
        for kind, question in OPTION_PAPER_QUESTIONS.items()
        if kind in papers
    )


def _write_page(
    io: StepIO,
    *,
    task_id: uuid.UUID,
    row: Row[Any],
    stored: StoredForOption,
    plan: ScopingPlan,
    scope_id: uuid.UUID,
    backend: ReadsBackend,
    judge: GroundingJudgeBackend,
    summary_judge: SummaryJudge,
) -> dict[str, Any]:
    """Write the page of one assessment row from what is stored; it is stored with the step's end.

    Reads on short connections and calls holding none, so no connection is
    held through the writer's calls.
    """
    missing = sorted(set(OPTION_PAPER_QUESTIONS) - set(stored.papers))
    if missing or stored.chain is None:
        raise RuntimeError(f"the page needs every paper and the chain; missing papers {missing}")
    chain = stored.chain
    where = plan.where.text
    sections = [
        (key, heading.replace("{where}", country_with_article(where)))
        for key, heading in OPTION_PAGE_SECTIONS
    ]
    with io.read() as conn:
        option_record = option_row(conn, task_id=task_id, option_id=row.option_id)
        held = held_documents(conn, task_id=task_id, scope_id=scope_id)
        baseline = stored_baseline(conn, task_id)
        baseline_blocks = block_ids(baseline.blocks if baseline else [])
        baseline_text = baseline_full_text(conn, task_id, cited=False)
        flagged = [clean_text(text) for text in flagged_sentences(conn, baseline_blocks)]
    messages = build_option_page_messages(
        question=plan.question,
        where=where,
        today=date.today().isoformat(),
        option=option_text(option_record),
        status=status_text(option_record),
        baseline=baseline_text,
        ledger_json=ledger_json(stored.scheme_ledger),
        chain_json=json.dumps(page_chain(chain), ensure_ascii=False, indent=1),
        papers=papers_text(stored.papers),
        flagged=flagged,
    )
    result = write_sections(
        io,
        task_id=task_id,
        capability_run_id=row.capability_run_id,
        title=option_record.name,
        intent=plan.question,
        sections=sections,
        messages=messages,
        wire=OptionPageWire,
        step=PAGE_WRITE_STEP,
        repair_step=PAGE_REPAIR_STEP,
        summary_repair_step=PAGE_SUMMARY_REPAIR_STEP,
        prompt_version=OPTION_PAGE_PROMPT_VERSION,
        max_output_tokens=OPTION_PAGE_MAX_OUTPUT_TOKENS,
        backend=backend,
        judge=judge,
        summary_judge=summary_judge,
        held=held,
        check=_steps_check({link["key"] for link in chain.get("links", [])}),
        headline_of=lambda reply: reply.headline,
    )
    emission = result.emission
    with io.read() as conn:
        tables = {
            key: [
                {
                    **scrub_nul_deep(item.model_dump(mode="json", exclude={"cites"})),
                    "cites": resolve_cites(conn, task_id=task_id, cites=item.cites, held=held),
                }
                for item in getattr(emission, name)
            ]
            for name, key in TABLE_SECTIONS.items()
        }
    stored_sections: list[dict[str, Any]] = []
    for section in result.sections:
        heading = section.heading
        if section.key == "tried" and emission.tried_heading == "comparable":
            heading = COMPARABLE_POLICIES_HEADING
        entry: dict[str, Any] = {
            **section.spec(),
            "title": heading,
            "heading": heading,
            "summary": section.summary,
        }
        if section.key == "evidence":
            entry["paragraphs"] = [
                {"index": index, "step": step}
                for index, step in enumerate(section.paragraph_steps)
            ]
        if section.key in tables:
            entry["table"] = tables[section.key]
        stored_sections.append(entry)
    page = {
        # Judged as a summary of the key findings; one that failed is not shown.
        "headline": result.headline,
        "ratings": scrub_nul_deep(emission.ratings.model_dump(mode="json")),
        "artefact_id": result.artefact_id,
        "sections": stored_sections,
    }
    io.at_end(
        lambda conn: _set_page(
            conn, task_id=task_id, option_assessment_id=row.option_assessment_id, page=page
        )
    )
    summary = {
        "artefact_id": str(result.artefact_id),
        "section_count": len(result.sections),
        "made": 1,
        "sentences": result.counts["sentences"],
        "quotes": result.counts["quotes"],
        "flagged": result.counts["flagged"],
        "repaired": result.counts["repaired"],
        "headline_failed": result.counts["headline_failed"],
        "usage_totals": result.usage_totals,
    }
    log.info("page_write.stored", artefact_id=summary["artefact_id"], flagged=summary["flagged"])
    return summary


def _set_page(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    option_assessment_id: uuid.UUID,
    page: dict[str, Any],
) -> None:
    conn.execute(
        option_assessment.update()
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_assessment_id == option_assessment_id)
        .values(**page)
    )


@short_transactions
def page_write_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
    judge: GroundingJudgeBackend,
    summary_judge: SummaryJudge,
) -> dict[str, Any]:
    """Move the assessment to ``writing``, then write and store the option's page.

    Args:
        target: The step's database access (or one open connection). The page
            and its artefact are written with the step's end, so a failed or
            stopped step leaves no artefact behind.
        task_id: The task.
        run_id: This component run.
        context: The option walk's intent record; it names the assessment row.
        backend: The reads model seam (writer and repair).
        connect: Opens one short committed transaction (the state move).
        judge: The built grounding judge.
        summary_judge: The built summary judge.

    Returns:
        ``artefact_id``, ``section_count``, ``made`` (0 when a stored page was
        used), and for a new page the write's counts and ``usage_totals``.

    Raises:
        RuntimeError: If a paper or the chain is missing.
        WriteFailed: If no writer reply held the page's sections in order with
            a paragraph for every step of the chain.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    with io.read() as conn:
        row = assessment_for_step(conn, task_id=task_id, context=context)
    move_state(
        connect, task_id=task_id, option_assessment_id=row.option_assessment_id, state="writing"
    )
    with io.read() as conn:
        stored = stored_for_option(
            conn, task_id=task_id, option_id=row.option_id, design_version=row.design_version
        )
        earlier = (
            conn.execute(
                select(*(option_assessment.c[name] for name in _PAGE_FIELDS))
                .where(option_assessment.c.task_id == task_id)
                .where(option_assessment.c.artefact_id == stored.artefact_id)
                .limit(1)
            ).one()
            if stored.artefact_id is not None
            else None
        )
        plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
    if earlier is not None:
        page = earlier._asdict()
        io.at_end(
            lambda conn: _set_page(
                conn, task_id=task_id, option_assessment_id=row.option_assessment_id, page=page
            )
        )
        return {
            "artefact_id": str(stored.artefact_id),
            "section_count": len(earlier.sections or []),
            "made": 0,
        }
    return _write_page(
        io,
        task_id=task_id,
        row=row,
        stored=stored,
        plan=plan,
        scope_id=context.scope_id,
        backend=backend,
        judge=judge,
        summary_judge=summary_judge,
    )


def rewrite_page(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    option_id: uuid.UUID,
    backend: ReadsBackend,
    judge: GroundingJudgeBackend,
    summary_judge: SummaryJudge,
) -> dict[str, Any]:
    """Write the page of an option's latest assessment again, from what is stored.

    Clears the row's page fields and runs the writer over the stored papers,
    scheme ledger and chain: no search, screen, read or analyst call. The old
    page's artefact stays stored, unreferenced by the row.

    Args:
        conn: Open connection; every write joins its transaction (it is held
            through the writer's calls: this is not a walk step).
        task_id: The task.
        option_id: The option.
        backend: The reads model seam (writer and repair).
        judge: The built grounding judge.
        summary_judge: The built summary judge.

    Returns:
        The write's summary, as :func:`page_write_scope` returns it.

    Raises:
        ValueError: If the option has no assessment that ran a walk.
    """
    design_version = option_row(conn, task_id=task_id, option_id=option_id).design_version
    row = latest_assessments(
        conn, task_id=task_id, design_versions={option_id: design_version}
    ).get(option_id)
    if row is None or row.evidence_scope_id is None:
        raise ValueError("the option has no assessment to rewrite")
    conn.execute(
        option_assessment.update()
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_assessment_id == row.option_assessment_id)
        .values(**dict.fromkeys(_PAGE_FIELDS))
    )
    # No component run here: the plan is the one the assessment's intent record names.
    plan, _ = walk_plan(
        conn, task_id=task_id, run_id=uuid.UUID(int=0), scope_id=row.evidence_scope_id
    )
    return _write_page(
        StepIO.over_connection(conn, task_id=task_id, run_id=uuid.UUID(int=0)),
        task_id=task_id,
        row=row,
        stored=stored_for_option(
            conn, task_id=task_id, option_id=option_id, design_version=design_version
        ),
        plan=plan,
        scope_id=row.evidence_scope_id,
        backend=backend,
        judge=judge,
        summary_judge=summary_judge,
    )
