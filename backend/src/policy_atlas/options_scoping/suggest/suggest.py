"""The ``suggest`` component: the longlist walk's entrants.

ADR 0039: the longlist walk's second step (after
``inherit``, non-spine) makes **one** judgment-model call over the plan, the
baseline's short form and each linked Evidence search report
(``longlist_suggest_v1``), and mints the **entrants** as option rows:

- each suggestion, ``origin="suggested"`` (source ``model``) or
  ``origin="from_evidence_search"`` (source ``linked_report``, the report
  section named), up to :data:`SUGGEST_BOUND`;
- each of the plan's own options (*Options you already have in mind*),
  ``origin="added_by_you"``, with the design ``option_design_v1`` proposed
  back when the plan version was approved, minted with an *added by you*
  shortlist place (``shortlist_state="added_by_you"``).

The report is context for the model, never a source of records: nothing
here writes a profile record, a membership or anything else from report
text ("the source would be the AI written synthesis").

**Rebuild**: the model is shown every option already on the task
(``existing_options``) and told not to propose one again; in code, a
suggestion whose name or description matches an existing option's
(case-insensitive, whitespace collapsed) is dropped, so a rebuild mints only
genuinely new suggestions — the existing options stay as they are (ids,
state, design) and reach the longlist as its seeds. The plan's own options
are matched by ``(origin, name)``: an existing row is kept and is an entrant
again; no duplicate is minted.

**Where the report section lives.** The ``option`` table has no provenance
column, and the design column holds a strict :class:`OptionDesign`; the
section is therefore recorded in this run's ``component.completed`` summary
under ``report_sections`` (``{option_id: heading}``), which the row's
``created_by_run_id`` finds for a row this run minted. No schema change.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import structlog
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core.prompt_fields import scrub_nul
from policy_atlas.core.schema import (
    capability_run,
    evidence_scope,
    option,
    runs,
    task_plan,
)
from policy_atlas.options_scoping.baseline.text import baseline_short_form
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.design import DESIGN_TEXT_MAX, OptionDesign
from policy_atlas.options_scoping.suggest.suggest_prompt import (
    SUGGEST_BOUND,
    LinkedReportContext,
    SuggestedOptionWire,
    SuggestPlanContext,
    SuggestResponse,
)
from policy_atlas.options_scoping.text import fold_text
from policy_atlas.runtime.capability_registry import OPTIONS_SCOPING, validate_plan
from policy_atlas.runtime.inherit import linked_reports
from policy_atlas.runtime.scoping_plan import ScopingPlan, YourOption
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()

EntrantOrigin = Literal["added_by_you", "from_evidence_search", "suggested"]

#: Entrant order in ``entrants``: the user's own, then the report's, then the
#: model's — the order the option-search cap keeps (the user's and the
#: report's are never dropped).
ENTRANT_ORDER: tuple[EntrantOrigin, ...] = ("added_by_you", "from_evidence_search", "suggested")


class SuggestBackend(Protocol):
    """The judgment-model seam the ``suggest`` step calls.

    Satisfied by :class:`~policy_atlas.runtime.agent_backend.OpenAIAgentBackend`
    (live) and :class:`~policy_atlas.runtime.agent_backend.StubAgentBackend`.
    """

    def suggest_options(
        self,
        *,
        plan: SuggestPlanContext,
        baseline: str,
        linked_reports: list[LinkedReportContext],
        bound: int = SUGGEST_BOUND,
        session_id: uuid.UUID | None = None,
    ) -> SuggestResponse:
        """Return the model's suggested options.

        Args:
            plan: The plan fields the step reads.
            baseline: The baseline's short form, one fenced block for each part.
            linked_reports: One entry per linked report, in link order.
            bound: The suggestion bound.
            session_id: Optional Langfuse session id (the task id).

        Returns:
            The parsed suggestions.
        """
        ...


@dataclass(frozen=True)
class _Entrant:
    origin: EntrantOrigin
    design: OptionDesign
    report_section: str | None = None


def walk_plan(
    conn: Connection, *, task_id: uuid.UUID, run_id: uuid.UUID, scope_id: uuid.UUID
) -> tuple[ScopingPlan, int]:
    """Read the scoping plan the walk runs on, with its version.

    The walk's own plan version (``capability_run.plan_id`` through the run
    row), else the intent record's ``plan_id``.

    Args:
        conn: Open connection.
        task_id: The scoping task.
        run_id: This component run.
        scope_id: The walk's intent record.

    Returns:
        ``(plan, version)``: the validated plan and its plan version.

    Raises:
        ValueError: If no plan version can be found for the walk.
    """
    plan_id = conn.execute(
        select(capability_run.c.plan_id)
        .select_from(
            runs.join(
                capability_run,
                (capability_run.c.capability_run_id == runs.c.capability_run_id)
                & (capability_run.c.task_id == runs.c.task_id),
            )
        )
        .where(runs.c.run_id == run_id, runs.c.task_id == task_id)
    ).scalar_one_or_none()
    if plan_id is None:
        plan_id = conn.execute(
            select(evidence_scope.c.plan_id).where(
                evidence_scope.c.evidence_scope_id == scope_id,
                evidence_scope.c.task_id == task_id,
            )
        ).scalar_one_or_none()
    row = (
        conn.execute(
            select(task_plan.c.payload, task_plan.c.version).where(
                task_plan.c.plan_id == plan_id, task_plan.c.task_id == task_id
            )
        ).one_or_none()
        if plan_id is not None
        else None
    )
    if row is None or row.payload is None:
        raise ValueError("suggest: no plan version found for the walk")
    plan = validate_plan(OPTIONS_SCOPING, row.payload)
    if not isinstance(plan, ScopingPlan):  # pragma: no cover - the registry's model
        raise ValueError("suggest: the walk's plan is not a scoping plan")
    return plan, int(row.version)


def suggest_plan_context(
    plan: ScopingPlan, existing_options: list[dict[str, str]] | None = None
) -> SuggestPlanContext:
    """Project the plan onto the fields the suggest prompt reads.

    Args:
        plan: The scoping plan.
        existing_options: The task's option rows already on the longlist
            (``{"name", "description"}`` each), which the model must not
            propose again; empty on a first build.

    Returns:
        The question, intended change, target unit, outcomes, the boundary
        constraints' texts (the screen's requirements; a consideration never
        reaches suggest), Your context's texts, the user's own options as
        ``{text, design}`` data and the existing options.
    """
    return SuggestPlanContext(
        question=plan.question,
        intended_change=plan.intended_change.text,
        target_unit=plan.target_unit.text,
        outcomes=[outcome.text for outcome in plan.outcomes],
        requirements=[c.text for c in plan.constraints if c.kind == "boundary"],
        your_context=[entry.text for entry in plan.your_context],
        your_options=[
            {
                "text": own.text,
                "design": own.design.model_dump(mode="json") if own.design else None,
            }
            for own in plan.your_options
        ],
        existing_options=list(existing_options or []),
    )


def _own_option_design(own: YourOption) -> tuple[OptionDesign, bool]:
    """Return the design an own option enters with, and whether it fell back.

    The design is normally present: ``ensure_option_designs`` runs when a plan
    version is approved. A failed proposal leaves it ``None``; the step does
    not call the model again for it —
    the option still becomes an entrant, on a design read straight from the
    user's words (name, description and one feature: the words; nothing
    assumed), so its option search searches on the words.
    """
    if own.design is not None:
        return own.design, False
    words = " ".join(own.text.split())[:DESIGN_TEXT_MAX]
    return (
        OptionDesign(name=words, description=words, design_features=[words], assumed=[]),
        True,
    )


def _headings(reports: list[LinkedReportContext]) -> dict[str, str]:
    """Each linked report's section headings, keyed by a normalised form."""
    headings: dict[str, str] = {}
    for report in reports:
        for line in report.report_markdown.splitlines():
            if line.startswith("## ") and line[3:].strip():
                heading = line[3:].strip()
                headings.setdefault(fold_text(heading), heading)
    return headings


def _suggested_entrant(
    wire: SuggestedOptionWire,
    *,
    headings: dict[str, str],
    has_reports: bool,
) -> _Entrant | None:
    """Turn one suggestion into an entrant, or ``None`` when it is unusable."""
    try:
        design = OptionDesign(
            name=scrub_nul(wire.name),
            description=scrub_nul(wire.description),
            design_features=[scrub_nul(item) for item in wire.design_features if item.strip()],
            outcomes_served=[
                scrub_nul(item) for item in wire.outcomes_served if item.strip()
            ],
            assumed=[],
        )
    except ValidationError:
        log.warning("suggest.suggestion_invalid")
        return None
    if wire.source == "model":
        return _Entrant(origin="suggested", design=design)
    if not has_reports:
        # Nothing was linked, so nothing can be "from your evidence search".
        log.warning("suggest.report_source_without_report")
        return _Entrant(origin="suggested", design=design)
    section = headings.get(fold_text(wire.report_section or ""))
    if section is None:
        log.warning("suggest.report_section_unmatched")
    return _Entrant(origin="from_evidence_search", design=design, report_section=section)


def _mint(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    option_id: uuid.UUID,
    entrant: _Entrant,
) -> None:
    """Insert one entrant's option row."""
    now = datetime.now(UTC)
    conn.execute(
        option.insert().values(
            option_id=option_id,
            task_id=task_id,
            name=entrant.design.name,
            description=entrant.design.description,
            design=entrant.design.model_dump(mode="json"),
            design_version=entrant.design.version,
            outcomes=list(entrant.design.outcomes_served),
            origin=entrant.origin,
            state="included",
            # An option the user named at planning holds its place from the start.
            shortlist_state="added_by_you" if entrant.origin == "added_by_you" else None,
            secondary_lever_types=[],
            created_by_run_id=run_id,
            created_at=now,
            updated_at=now,
        )
    )


@short_transactions
def suggest_options(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: SuggestBackend,
) -> dict[str, Any]:
    """Suggest options and mint the longlist walk's entrants.

    Reads in one short transaction, makes the one model call holding no
    database connection, then saves. The plan's own options are saved
    **before** the call: a failed call fails the step (non-spine, so the walk
    degrades) but the user's own options still stand as ``added_by_you`` rows
    for the option searches. The suggestions are saved with the step's end, so
    a step stopped part-way leaves none of them behind.

    Args:
        target: The step's database access (or one open connection).
        task_id: The scoping task.
        run_id: This ``suggest`` run (``option.created_by_run_id``).
        context: The walk's intent record.
        backend: The judgment-model seam.

    Returns:
        The component summary: ``suggested``, ``from_report`` and
        ``added_by_you`` (entrants of each origin this run), ``minted`` and
        ``kept`` (new rows and rows a rebuild kept), ``dropped`` (unusable,
        repeated or over-bound suggestions), ``own_without_design`` (own
        options that entered on their words), ``entrants`` (option ids as
        strings: the user's first, then the report's, then the model's) and
        ``report_sections`` (``{option_id: heading}`` for the report's; a
        heading the model named but no linked report carries is ``None``).
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    with io.read() as conn:
        plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
        # Every option already on the task, every origin, in creation order: on a
        # rebuild the model is shown them and must not propose one again; a
        # suggestion repeating one by name or description is dropped in code too.
        prior_rows = conn.execute(
            select(option.c.option_id, option.c.origin, option.c.name, option.c.description)
            .where(option.c.task_id == task_id)
            .order_by(option.c.created_at, option.c.option_id)
        ).all()
        reports = [
            LinkedReportContext(title=title, report_markdown=markdown)
            for title, markdown in linked_reports(conn, task_id)
        ]
        baseline = baseline_short_form(conn, task_id)
    existing: dict[tuple[str, str], uuid.UUID] = {
        (row.origin, row.name): row.option_id
        for row in prior_rows
        if row.origin in ENTRANT_ORDER
    }
    existing_options = [
        {"name": row.name, "description": row.description} for row in prior_rows
    ]
    prior_descriptions = {fold_text(row.description) for row in prior_rows}
    counts = dict.fromkeys(ENTRANT_ORDER, 0)
    minted = 0
    minted_ids: dict[EntrantOrigin, list[str]] = {origin: [] for origin in ENTRANT_ORDER}
    report_sections: dict[str, str | None] = {}

    def _enter(entrant: _Entrant, new_rows: list[tuple[uuid.UUID, _Entrant]]) -> None:
        nonlocal minted
        key = (entrant.origin, entrant.design.name)
        option_id = existing.get(key)
        if option_id is None:
            option_id = existing[key] = uuid.uuid4()
            new_rows.append((option_id, entrant))
            minted += 1
        counts[entrant.origin] += 1
        minted_ids[entrant.origin].append(str(option_id))
        if entrant.origin == "from_evidence_search":
            report_sections[str(option_id)] = entrant.report_section

    def _save(new_rows: list[tuple[uuid.UUID, _Entrant]]) -> Callable[[Connection], None]:
        def save(conn: Connection) -> None:
            for option_id, entrant in new_rows:
                _mint(conn, task_id=task_id, run_id=run_id, option_id=option_id, entrant=entrant)

        return save

    taken: set[str] = {fold_text(row.name) for row in prior_rows}
    own_taken: set[str] = set()
    fallback_designs = 0
    own_rows: list[tuple[uuid.UUID, _Entrant]] = []
    for own in plan.your_options:
        design, fell_back = _own_option_design(own)
        if fold_text(design.name) in own_taken:
            continue
        own_taken.add(fold_text(design.name))
        taken.add(fold_text(design.name))
        fallback_designs += int(fell_back)
        _enter(_Entrant(origin="added_by_you", design=design), own_rows)
    if fallback_designs:
        log.warning("suggest.own_option_without_design", count=fallback_designs)
    if own_rows:
        with io.write() as conn:
            _save(own_rows)(conn)

    response = backend.suggest_options(
        plan=suggest_plan_context(plan, existing_options),
        baseline=baseline,
        linked_reports=reports,
        bound=SUGGEST_BOUND,
        session_id=task_id,
    )

    headings = _headings(reports)
    dropped = max(len(response.options) - SUGGEST_BOUND, 0)
    suggested_rows: list[tuple[uuid.UUID, _Entrant]] = []
    for wire in response.options[:SUGGEST_BOUND]:
        entrant = _suggested_entrant(wire, headings=headings, has_reports=bool(reports))
        if (
            entrant is None
            or fold_text(entrant.design.name) in taken
            or fold_text(entrant.design.description) in prior_descriptions
        ):
            dropped += 1
            continue
        taken.add(fold_text(entrant.design.name))
        prior_descriptions.add(fold_text(entrant.design.description))
        _enter(entrant, suggested_rows)
    io.at_end(_save(suggested_rows))

    log.info(
        "suggest.entrants",
        task_id=str(task_id),
        suggested=counts["suggested"],
        from_report=counts["from_evidence_search"],
        added_by_you=counts["added_by_you"],
        minted=minted,
        dropped=dropped,
    )
    entrants = [option_id for origin in ENTRANT_ORDER for option_id in minted_ids[origin]]
    return {
        "suggested": counts["suggested"],
        "from_report": counts["from_evidence_search"],
        "added_by_you": counts["added_by_you"],
        "minted": minted,
        "kept": len(entrants) - minted,
        "dropped": dropped,
        "own_without_design": fallback_designs,
        "entrants": entrants,
        "report_sections": report_sections,
    }
