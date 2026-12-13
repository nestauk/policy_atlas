"""In-app feedback: read the output that a rating is about.

A rating (a thumbs-up or a thumbs-down) is a label for an eval. A label is of
use only when it names the text that the user saw, and the trace of the step
that wrote it. Each function here reads one type of output for the feedback
route: it checks that the output is an output of the task, and it returns the
"pin" (what fixes the version of the output), the run and the trace.

The feedback route's table of rules by target type (``RATING_RULES`` in
:mod:`policy_atlas.api.routers.feedback`) names the function of each type.
"""

from __future__ import annotations

import uuid
from typing import Any, NamedTuple

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.api.contract.feedback import RatingIn
from policy_atlas.api.routers.access import NOT_FOUND_DETAIL, own_chat_leg
from policy_atlas.core.feedback import step_observation
from policy_atlas.core.hashing import content_hash
from policy_atlas.core.schema import (
    artefact,
    block,
    chat_turn,
    conversation,
    event_log,
    implementation_context_finding,
    intervention_outcome_finding,
    option_assessment,
    runs,
    scoping_report,
    source_extraction_record,
    synthesis_result,
    task,
    toc_link,
)
from policy_atlas.runtime.capability_registry import EVIDENCE_SEARCH, OPTIONS_SCOPING
from policy_atlas.theory_of_change.review import latest_report_event, report_version
from policy_atlas.theory_of_change.store import TOC_CHANGED_EVENT

#: The keys of a section's entry in ``synthesis_result.blocks`` that the read
#: model joins blocks by (``api/read_models/repository.py``): blocks with the
#: same four values are one section of the report.
SECTION_KEYS = ("title", "role", "focus", "nav_label")
#: The two finding tables that the Findings view reads, by the profile name
#: that the read model gives each one.
FINDING_TABLES = {"iof": intervention_outcome_finding, "icf": implementation_context_finding}


class Rated(NamedTuple):
    """What the server read about the output of one rating.

    Attributes:
        target_id: The stored target id.
        pin: The payload fields that say which version of the output the user
            saw.
        capability_run_id: The run that the output came from, or ``None``.
        component: The pipeline step that wrote the output, for the trace join.
        trace_id: The trace, when the reader knows it. Then ``component`` is
            not used.
        metadata: Fields for the score metadata. No free text.
        observation_id: The writing step's observation in ``trace_id``, when
            the trace has one (``core.feedback.step_observation``).
    """

    target_id: str
    pin: dict[str, Any]
    capability_run_id: uuid.UUID | None
    component: str | None = None
    trace_id: str | None = None
    metadata: dict[str, Any] = {}
    observation_id: str | None = None


def _not_found() -> HTTPException:
    """Return the generic 404 that an unreadable or absent output gets."""
    return HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)


def rated_chat_answer(conn: Connection, body: RatingIn, user_id: str) -> Rated:
    """Read the chat answer of a rating. The trace is the turn's own trace.

    A chat turn has no component run: its trace id is in its stored payload,
    beside the model and the prompt version that wrote the answer.

    Args:
        conn: Open database connection.
        body: The rating. Its target is the ``chat_turn`` row.
        user_id: The caller. A chat is readable by the person who made it only.

    Returns:
        The pin: the hash of the answer, the model and the prompt version.

    Raises:
        HTTPException: 404 when the turn is not a completed turn of a chat of
            the caller on this task.
    """
    turn = conn.execute(
        select(chat_turn.c.answer, chat_turn.c.answer_payload, chat_turn.c.capability_run_id)
        .select_from(
            chat_turn.join(conversation, conversation.c.id == chat_turn.c.conversation_id).join(
                task, task.c.task_id == conversation.c.task_id
            )
        )
        .where(
            chat_turn.c.id == body.target_id,
            conversation.c.task_id == body.task_id,
            chat_turn.c.status == "completed",
            own_chat_leg(user_id),
        )
    ).first()
    if turn is None:
        raise _not_found()
    written = turn.answer_payload or {}
    return Rated(
        target_id=str(body.target_id),
        pin={
            "task_id": str(body.task_id),
            "content_hash": content_hash(turn.answer or ""),
            "model_id": written.get("model_id"),
            "prompt_version": written.get("prompt_version"),
        },
        capability_run_id=turn.capability_run_id,
        trace_id=written.get("trace_id"),
        observation_id=written.get("trace_observation_id"),
    )


def rated_section(conn: Connection, body: RatingIn, user_id: str) -> Rated:
    """Read the report section of a rating. The trace is the writing step's.

    A section is a section of an Evidence search report or of an Options
    scoping comparison report. The read model can join several blocks under
    one heading, so the target is the first block of the section and the pin
    lists every block with its hash.

    Args:
        conn: Open database connection.
        body: The rating. Its target is a block of the section.
        user_id: The caller. Not used: the route has checked the task.

    Returns:
        The pin: the blocks and their hashes, the report, and for an Evidence
        search report the models and the prompt versions.

    Raises:
        HTTPException: 404 when the block is not in a report of the task. A
            baseline, an assessment page and a theory of change have no
            section that takes a rating.
    """
    found = conn.execute(
        select(block.c.artefact_id, artefact.c.capability_run_id, task.c.capability)
        .select_from(
            block.join(artefact, artefact.c.artefact_id == block.c.artefact_id).join(
                task, task.c.task_id == artefact.c.task_id
            )
        )
        .where(block.c.block_id == body.target_id, artefact.c.task_id == body.task_id)
    ).first()
    if found is None:
        raise _not_found()
    target = str(body.target_id)
    written: dict[str, Any] = {}
    if found.capability == EVIDENCE_SEARCH:
        component = "synthesise"
        report = conn.execute(
            select(synthesis_result.c.blocks, synthesis_result.c.synthesis_provenance).where(
                synthesis_result.c.artefact_id == found.artefact_id
            )
        ).first()
        specs = [spec for spec in (report.blocks if report else []) if isinstance(spec, dict)]
        own = next((spec for spec in specs if spec.get("block_id") == target), None)
        if report is None or own is None:
            raise _not_found()
        section = [
            spec["block_id"]
            for spec in specs
            if all(spec.get(key) == own.get(key) for key in SECTION_KEYS)
        ]
        name = {"section_role": own.get("role")}
        written = {
            key: report.synthesis_provenance.get(key) for key in ("models", "prompt_versions")
        }
    elif found.capability == OPTIONS_SCOPING:
        component = "scoping_report"
        sections = conn.execute(
            select(scoping_report.c.sections).where(
                scoping_report.c.task_id == body.task_id,
                scoping_report.c.artefact_id == found.artefact_id,
            )
        ).scalar_one_or_none()
        own = next((spec for spec in sections or [] if spec.get("block_id") == target), None)
        if own is None:
            raise _not_found()
        section = [target]
        name = {"section_key": own.get("key")}
    else:
        raise _not_found()
    hashes = {
        row.block_id: row.content_hash
        for row in conn.execute(
            select(block.c.block_id, block.c.content_hash).where(
                block.c.block_id.in_([uuid.UUID(block_id) for block_id in section])
            )
        )
    }
    return Rated(
        target_id=section[0],
        pin={
            "task_id": str(body.task_id),
            "artefact_id": str(found.artefact_id),
            "blocks": [
                {"block_id": block_id, "content_hash": hashes.get(uuid.UUID(block_id))}
                for block_id in section
            ],
            **name,
            **written,
        },
        capability_run_id=found.capability_run_id,
        component=component,
        metadata=name,
    )


def rated_finding(conn: Connection, body: RatingIn, user_id: str) -> Rated:
    """Read the finding of a rating. The trace is the extract step's.

    A finding names its extraction record, and the record names the component
    run that made it. That run can belong to an earlier walk of the task: an
    extraction record is used again by later walks.

    Args:
        conn: Open database connection.
        body: The rating. Its target is a row of one of the two finding tables.
        user_id: The caller. Not used: the route has checked the task.

    Returns:
        The pin: the finding table, the extraction record and its fingerprint
        (the fingerprint covers the prompt, the model and the schema). A
        finding has no hash: the extract step writes it one time.

    Raises:
        HTTPException: 404 when the task has no finding with this id.
    """
    for profile, table in FINDING_TABLES.items():
        found = conn.execute(
            select(
                source_extraction_record.c.extraction_record_id,
                source_extraction_record.c.extraction_fingerprint,
                runs.c.capability_run_id,
                runs.c.trace_id,
                runs.c.run_id,
            )
            .select_from(
                table.join(
                    source_extraction_record,
                    source_extraction_record.c.extraction_record_id == table.c.extraction_record_id,
                ).join(runs, runs.c.run_id == source_extraction_record.c.run_id)
            )
            .where(table.c.finding_id == body.target_id, table.c.task_id == body.task_id)
        ).first()
        if found is not None:
            return Rated(
                target_id=str(body.target_id),
                pin={
                    "task_id": str(body.task_id),
                    "profile": profile,
                    "extraction_record_id": str(found.extraction_record_id),
                    "extraction_fingerprint": found.extraction_fingerprint,
                },
                capability_run_id=found.capability_run_id,
                trace_id=found.trace_id,
                metadata={"profile": profile},
                observation_id=step_observation(
                    found.trace_id, found.capability_run_id, found.run_id
                ),
            )
    raise _not_found()


def evidence_version(evidence_sentence: str | None, counted_hash: str | None) -> str | None:
    """Name the version of a link's evidence that a reader sees.

    A check writes a link's evidence sentence over the old one, and the link
    has no column that says which check wrote it. This value changes when the
    sentence changes, or when the set of judgements that count changes
    (``toc_link.counted_hash``). It is computed on read and not stored.

    Args:
        evidence_sentence: The link's evidence sentence.
        counted_hash: The hash of the link wording whose judgements count.

    Returns:
        The version, or ``None`` for a link that no check has given evidence.
    """
    if evidence_sentence is None:
        return None
    return content_hash(f"{counted_hash or ''}\n{evidence_sentence}")


def rated_toc_link(conn: Connection, body: RatingIn, user_id: str) -> Rated:
    """Read the theory-of-change link of a rating. The trace is the summarise step's.

    The stored target id is the link id and the version of its evidence. So a
    rating of the old evidence is not replaced by a rating after a new check:
    it stays a label on the old trace, and the link with new evidence has no
    rating. The trace is the run of the newest ``toc_summarise`` event that
    changed the link.

    Args:
        conn: Open database connection.
        body: The rating. Its target is the link.
        user_id: The caller. Not used: the route has checked the task.

    Returns:
        The pin: the link, its evidence version, the hash of the judgements
        that count, and the link's revision.

    Raises:
        HTTPException: 404 when the link is not a link of the task, or when no
            check has given it evidence.
    """
    link = conn.execute(
        select(toc_link.c.evidence_sentence, toc_link.c.counted_hash, toc_link.c.revision).where(
            toc_link.c.link_id == body.target_id, toc_link.c.task_id == body.task_id
        )
    ).first()
    version = evidence_version(link.evidence_sentence, link.counted_hash) if link else None
    if link is None or version is None:
        raise _not_found()
    link_id = str(body.target_id)
    wrote = conn.execute(
        select(runs.c.capability_run_id, runs.c.trace_id, runs.c.run_id)
        .select_from(event_log.join(runs, runs.c.run_id == event_log.c.run_id))
        .where(
            event_log.c.task_id == body.task_id,
            event_log.c.event_type == TOC_CHANGED_EVENT,
            event_log.c.payload["step"].astext == "toc_summarise",
            event_log.c.payload["before"].contains([{"row": {"link_id": link_id}}]),
        )
        .order_by(event_log.c.sequence.desc())
        .limit(1)
    ).first()
    return Rated(
        target_id=f"{link_id}:{version}",
        pin={
            "task_id": str(body.task_id),
            "link_id": link_id,
            "evidence_version": version,
            "counted_hash": link.counted_hash,
            "revision": link.revision,
        },
        capability_run_id=wrote.capability_run_id if wrote else None,
        trace_id=wrote.trace_id if wrote else None,
        observation_id=(
            step_observation(wrote.trace_id, wrote.capability_run_id, wrote.run_id)
            if wrote
            else None
        ),
    )


def rated_toc_section(conn: Connection, body: RatingIn, user_id: str) -> Rated:
    """Read the theory-of-change report section of a rating. The trace is the report step's.

    The report is one stored document, so the target is the task and
    ``section_key`` names the section. The stored target id is the task, the
    section and the version of the report. So a rating of an old report is
    not replaced by a rating after a new check, as for a link.

    Args:
        conn: Open database connection.
        body: The rating. Its target is the task, with a section key.
        user_id: The caller. Not used: the route has checked the task.

    Returns:
        The pin: the task, the section and the report version.

    Raises:
        HTTPException: 404 when the target is not the task, or when no check
            has written a report.
    """
    event = latest_report_event(conn, body.task_id)
    payload = event.payload if event is not None else None
    report = payload.get("report") if isinstance(payload, dict) else None
    if event is None or body.target_id != body.task_id or not isinstance(report, dict):
        raise _not_found()
    version = report_version(report)
    wrote = conn.execute(
        select(runs.c.capability_run_id, runs.c.trace_id, runs.c.run_id).where(
            runs.c.run_id == event.run_id
        )
    ).first()
    return Rated(
        target_id=f"{body.task_id}:{body.section_key}:{version}",
        pin={
            "task_id": str(body.task_id),
            "section_key": body.section_key,
            "report_version": version,
        },
        capability_run_id=wrote.capability_run_id if wrote else None,
        trace_id=wrote.trace_id if wrote else None,
        observation_id=(
            step_observation(wrote.trace_id, wrote.capability_run_id, wrote.run_id)
            if wrote
            else None
        ),
    )


def rated_assessment(conn: Connection, body: RatingIn, user_id: str) -> Rated:
    """Read the options-scoping assessment of a rating. The trace is the page step's.

    The walk is the walk of the page's artefact, not the walk of the
    assessment row: a later walk can copy an earlier page with no model call,
    and its ``page_write`` trace then has no writer in it.

    Args:
        conn: Open database connection.
        body: The rating. Its target is the ``option_assessment`` row.
        user_id: The caller. Not used: the route has checked the task.

    Returns:
        The pin: the page's artefact, the generation, the design version, and
        the blocks of the page with their hashes.

    Raises:
        HTTPException: 404 when the task has no assessed page with this id.
    """
    page = conn.execute(
        select(
            option_assessment.c.artefact_id,
            option_assessment.c.generation,
            option_assessment.c.design_version,
            artefact.c.capability_run_id,
        )
        .select_from(
            option_assessment.join(
                artefact, artefact.c.artefact_id == option_assessment.c.artefact_id
            )
        )
        .where(
            option_assessment.c.option_assessment_id == body.target_id,
            option_assessment.c.task_id == body.task_id,
            option_assessment.c.state == "assessed",
        )
    ).first()
    if page is None:
        raise _not_found()
    blocks = conn.execute(
        select(block.c.block_id, block.c.content_hash)
        .where(block.c.artefact_id == page.artefact_id)
        .order_by(block.c.created_at, block.c.block_id)
    ).all()
    return Rated(
        target_id=str(body.target_id),
        pin={
            "task_id": str(body.task_id),
            "artefact_id": str(page.artefact_id),
            "generation": page.generation,
            "design_version": page.design_version,
            "blocks": [
                {"block_id": str(row.block_id), "content_hash": row.content_hash} for row in blocks
            ],
        },
        capability_run_id=page.capability_run_id,
        component="page_write",
    )
