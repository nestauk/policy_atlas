"""The ``scoping_report`` step: the report that sets the assessed options side by side.

After every option walk of an assessment run has ended (and in a report
rewrite, alone), one call on the top model writes an options paper through the
one writer pattern (:func:`~policy_atlas.options_scoping.reads.write.write_sections`).

**What it covers.** Every option that holds a shortlist place and has an
``assessed`` assessment at its current design version, in shortlist order
(:func:`report_scope`). With fewer than two, nothing is written.

**What the writer reads**, as values: the plan's question, place and
outcomes; the whole stored baseline, uncut
(:func:`~policy_atlas.options_scoping.baseline.text.baseline_full_text`);
for each covered option a short id (``O1``, ``O2`` ...), its design, its page
as text with each checked sentence's citations, and its six working papers;
the names of the shortlisted options whose assessment failed. Document
handles are task-wide, so the report's citations resolve as a page's do.

**What is checked beyond the writer's own checks:** the comparison's first row
is current policy, then exactly one row for each covered option in the given
order; ``next_steps`` has one entry for each covered option. An answer that
breaks this is malformed (one more attempt, then the step fails).

**What is stored:** one ``scoping_report`` row (the next generation):
``covers`` (``option_id``, ``design_version``, ``option_assessment_id``),
``scope_line`` (built here, not by the model: :func:`scope_line`),
``comparison`` (the wire's rows, each option's short id
replaced by its option id, each option row with its ``next_step``),
``artefact_id`` (titled with the writer's title, or the plan's question when
it gives none) and ``sections`` (as a page stores them). No rank, order or
score field, and no ``synthesis_result`` row: the report never displaces the
baseline as the task's latest artefact.

Whether the stored report is out of date is never stored: it is read against
the shortlisted options assessed now (:func:`out_of_date`).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import chain
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.engine import Connection, Row

from policy_atlas.core.prompt_fields import scrub_nul_deep
from policy_atlas.core.schema import scoping_report
from policy_atlas.evidence_search.synthesis.grounding_judge import GroundingJudgeBackend
from policy_atlas.options_scoping.assess.inputs import option_row, option_text
from policy_atlas.options_scoping.assess.page import papers_text
from policy_atlas.options_scoping.assess.report_prompt import (
    CURRENT_POLICY_ROW,
    SCOPING_REPORT_MAX_OUTPUT_TOKENS,
    SCOPING_REPORT_PROMPT_VERSION,
    SCOPING_REPORT_SECTIONS,
    ScopingReportWire,
    build_scoping_report_messages,
)
from policy_atlas.options_scoping.assess.store import (
    latest_assessments,
    shortlisted_options,
    stored_for_option,
)
from policy_atlas.options_scoping.baseline.ledger import capability_run_of
from policy_atlas.options_scoping.baseline.text import (
    baseline_full_text,
    block_ids,
    clean_text,
    fence,
    stored_baseline,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.reads.write import (
    SummaryJudge,
    cited_prose,
    flagged_sentences,
    write_sections,
)
from policy_atlas.options_scoping.suggest.suggest import walk_plan
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()

#: The route steps of the report writer and of its one repair call.
SCOPING_REPORT_STEP = "scoping_report"
SCOPING_REPORT_REPAIR_STEP = "scoping_report_repair"
SCOPING_REPORT_SUMMARY_REPAIR_STEP = "scoping_report_summary_repair"

#: The fewest options a report compares.
REPORT_MINIMUM = 2


@dataclass(frozen=True)
class ReportScope:
    """The shortlist as the report reads it.

    Attributes:
        shortlist: The options that hold a place, in shortlist order
            (``option_id``, ``name``, ``design_version``).
        covered: Each shortlisted option with an ``assessed`` assessment at
            its current design version, in shortlist order, with that
            assessment row.
        failed: The shortlisted options whose latest assessment at their
            current design version is ``failed``.
    """

    shortlist: list[Row[Any]]
    covered: list[tuple[Row[Any], Row[Any]]]
    failed: list[Row[Any]]

    @property
    def to_assess(self) -> int:
        """How many shortlisted options have no assessed assessment at their current design."""
        return len(self.shortlist) - len(self.covered)


def report_scope(conn: Connection, task_id: uuid.UUID) -> ReportScope:
    """Read which shortlisted options a report would cover now.

    Args:
        conn: Open connection.
        task_id: The task.

    Returns:
        The shortlist, the options covered and the options that failed.
    """
    places = shortlisted_options(conn, task_id)
    latest = latest_assessments(
        conn,
        task_id=task_id,
        design_versions={place.option_id: place.design_version for place in places},
    )
    covered: list[tuple[Row[Any], Row[Any]]] = []
    failed: list[Row[Any]] = []
    for place in places:
        row = latest.get(place.option_id)
        if row is None or row.design_version != place.design_version:
            continue
        if row.state == "assessed":
            covered.append((place, row))
        elif row.state == "failed":
            failed.append(place)
    return ReportScope(shortlist=places, covered=covered, failed=failed)


def out_of_date(
    covers: Sequence[Mapping[str, Any]], covered: Sequence[tuple[Row[Any], Row[Any]]]
) -> bool:
    """Whether a stored report no longer matches the shortlisted options assessed now.

    Shortlisted options with no assessed assessment at their current design
    (failed, never run, or stale) do not make the report out of date.

    Args:
        covers: The report's ``covers``.
        covered: The shortlisted options assessed at their current design
            now, each with that assessment row (:attr:`ReportScope.covered`).

    Returns:
        ``True`` when the (option, design version, assessment) the report
        covers differ from those assessed now: an option assessed since, an
        assessed option off the shortlist, or a covered option's design or
        assessment moved on.
    """
    stored = {
        (str(item["option_id"]), int(item["design_version"]), str(item["option_assessment_id"]))
        for item in covers
    }
    current = {
        (str(place.option_id), int(place.design_version), str(row.option_assessment_id))
        for place, row in covered
    }
    return stored != current


def scope_line(*, covered: int, where: str, failed: int) -> str:
    """The report's scope line: what it compares and what was not assessed.

    Args:
        covered: How many assessed options the report covers.
        where: The plan's place; empty for none.
        failed: How many shortlisted options could not be assessed.

    Returns:
        One or two sentences.
    """
    place = f" in {where}" if where else ""
    parts = [f"Compares {covered} options with current policy{place}."]
    if failed == 1:
        parts.append("1 shortlisted option could not be assessed.")
    elif failed > 1:
        parts.append(f"{failed} shortlisted options could not be assessed.")
    return " ".join(parts)


def latest_report(conn: Connection, task_id: uuid.UUID) -> Row[Any] | None:
    """Return the task's newest ``scoping_report`` row.

    Args:
        conn: Open connection.
        task_id: The task.

    Returns:
        The row of the highest generation, or ``None``.
    """
    return conn.execute(
        select(scoping_report)
        .where(scoping_report.c.task_id == task_id)
        .order_by(scoping_report.c.generation.desc())
        .limit(1)
    ).one_or_none()


def _written_cites(cites: Sequence[Mapping[str, Any]]) -> list[str]:
    return [f"{cite['document']} L{cite['line_from']}-{cite['line_to']}" for cite in cites]


def _option_block(
    conn: Connection, *, task_id: uuid.UUID, short_id: str, place: Row[Any], row: Row[Any]
) -> str:
    """One covered option as the writer reads it: design, page with citations, papers."""
    record = option_row(conn, task_id=task_id, option_id=place.option_id)
    stored = stored_for_option(
        conn, task_id=task_id, option_id=place.option_id, design_version=place.design_version
    )
    sections = [s for s in (row.sections or []) if isinstance(s.get("block_id"), str)]
    texts = cited_prose(conn, [uuid.UUID(s["block_id"]) for s in sections])
    parts = [
        f"WHAT IS ASSESSED: {clean_text(option_text(record))}",
        f"HEADLINE: {clean_text(row.headline)}",
        "RATINGS: " + json.dumps(row.ratings or {}, ensure_ascii=False),
    ]
    for section in sections:
        body = clean_text(texts.get(uuid.UUID(section["block_id"]), "")).strip()
        if section.get("table"):
            table = [
                {
                    **{key: value for key, value in item.items() if key != "cites"},
                    "cites": _written_cites(item.get("cites", [])),
                }
                for item in section["table"]
            ]
            body += "\n\nTABLE: " + json.dumps(table, ensure_ascii=False)
        parts.append(fence("section", {"title": str(section.get("heading") or "")}, body))
    parts.append("THE SIX WORKING PAPERS:\n\n" + clean_text(papers_text(stored.papers)))
    return fence("option", {"id": short_id, "name": record.name}, "\n\n".join(parts))


def _rows_check(short_ids: list[str]) -> Callable[[ScopingReportWire], bool]:
    """Current policy first, then one row for each option in order; one next step each."""

    def check(reply: ScopingReportWire) -> bool:
        rows = [row.option.strip() for row in reply.comparison]
        steps = sorted(step.option.strip() for step in reply.next_steps)
        return rows == [CURRENT_POLICY_ROW, *short_ids] and steps == sorted(short_ids)

    return check


@short_transactions
def scoping_report_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    judge: GroundingJudgeBackend,
    summary_judge: SummaryJudge,
) -> dict[str, Any]:
    """Write and store the report over the assessed shortlisted options.

    Args:
        target: The step's database access (or one open connection). The
            calls run holding no connection; the report and its artefact are
            written with the step's end, so a stopped step leaves neither.
        task_id: The task.
        run_id: This component run.
        context: The assessment run's intent record.
        backend: The reads model seam (writer and repair).
        judge: The built grounding judge.
        summary_judge: The built summary judge.

    Returns:
        ``written`` (0 or 1) and ``covered``; with fewer than two options also
        ``reason: "fewer_than_two"``; for a written report ``generation``,
        ``artefact_id``, ``section_count``, the write's counts and
        ``usage_totals``.

    Raises:
        WriteFailed: If no writer reply held the sections in order, the
            comparison rows and one next step for each option.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    with io.read() as conn:
        scope = report_scope(conn, task_id)
        if len(scope.covered) < REPORT_MINIMUM:
            log.info("scoping_report.skipped", task_id=str(task_id), covered=len(scope.covered))
            return {"written": 0, "covered": len(scope.covered), "reason": "fewer_than_two"}
        plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
        short_ids = [f"O{index}" for index in range(1, len(scope.covered) + 1)]
        baseline = stored_baseline(conn, task_id)
        earlier = block_ids(
            chain(
                baseline.blocks if baseline else [],
                *((row.sections or []) for _, row in scope.covered),
            )
        )
        messages = build_scoping_report_messages(
            question=plan.question,
            where=plan.where.text,
            today=date.today().isoformat(),
            outcomes_json=json.dumps([o.text for o in plan.outcomes], ensure_ascii=False),
            baseline_full=baseline_full_text(conn, task_id),
            options="\n\n".join(
                _option_block(conn, task_id=task_id, short_id=short_id, place=place, row=row)
                for short_id, (place, row) in zip(short_ids, scope.covered, strict=True)
            ),
            failed_json=json.dumps(
                [clean_text(place.name) for place in scope.failed], ensure_ascii=False
            ),
            flagged=[clean_text(text) for text in flagged_sentences(conn, earlier)],
        )
        walk_id = capability_run_of(conn, run_id)
        # One report walk of a task at a time, so the next number is read here.
        generation = (
            conn.execute(
                select(func.max(scoping_report.c.generation)).where(
                    scoping_report.c.task_id == task_id
                )
            ).scalar_one()
            or 0
        ) + 1
    result = write_sections(
        io,
        task_id=task_id,
        capability_run_id=walk_id,
        title=plan.question,
        title_of=lambda reply: reply.title,
        intent=plan.question,
        sections=SCOPING_REPORT_SECTIONS,
        messages=messages,
        wire=ScopingReportWire,
        step=SCOPING_REPORT_STEP,
        repair_step=SCOPING_REPORT_REPAIR_STEP,
        summary_repair_step=SCOPING_REPORT_SUMMARY_REPAIR_STEP,
        prompt_version=SCOPING_REPORT_PROMPT_VERSION,
        max_output_tokens=SCOPING_REPORT_MAX_OUTPUT_TOKENS,
        backend=backend,
        judge=judge,
        summary_judge=summary_judge,
        held=None,
        check=_rows_check(short_ids),
    )
    emission = result.emission
    option_ids = {
        short_id: str(place.option_id)
        for short_id, (place, _) in zip(short_ids, scope.covered, strict=True)
    }
    next_steps = {item.option.strip(): item.step for item in emission.next_steps}
    comparison: list[dict[str, Any]] = []
    for item in emission.comparison:
        entry = scrub_nul_deep(item.model_dump(mode="json"))
        key = item.option.strip()
        if key == CURRENT_POLICY_ROW:
            entry["option"] = CURRENT_POLICY_ROW
        else:
            entry["option"] = option_ids[key]
            entry["next_step"] = next_steps[key]
        comparison.append(entry)
    report_row = dict(
        scoping_report_id=uuid.uuid4(),
        task_id=task_id,
        generation=generation,
        covers=[
            {
                "option_id": str(place.option_id),
                "design_version": place.design_version,
                "option_assessment_id": str(row.option_assessment_id),
            }
            for place, row in scope.covered
        ],
        scope_line=scope_line(
            covered=len(scope.covered),
            where=clean_text(plan.where.text).strip(),
            failed=len(scope.failed),
        ),
        comparison=comparison,
        artefact_id=result.artefact_id,
        sections=[
            {
                **section.spec(),
                "heading": section.heading,
                "summary": section.summary,
            }
            for section in result.sections
        ],
        capability_run_id=walk_id,
        created_at=datetime.now(UTC),
    )

    def save(conn: Connection) -> None:
        conn.execute(scoping_report.insert().values(**report_row))

    io.at_end(save)
    summary = {
        "written": 1,
        "covered": len(scope.covered),
        "generation": generation,
        "artefact_id": str(result.artefact_id),
        "section_count": len(result.sections),
        "sentences": result.counts["sentences"],
        "quotes": result.counts["quotes"],
        "flagged": result.counts["flagged"],
        "repaired": result.counts["repaired"],
        "usage_totals": result.usage_totals,
    }
    log.info(
        "scoping_report.stored",
        task_id=str(task_id),
        generation=generation,
        covered=len(scope.covered),
        flagged=summary["flagged"],
    )
    return summary
