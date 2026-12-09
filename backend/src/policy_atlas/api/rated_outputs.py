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
from policy_atlas.core.hashing import content_hash
from policy_atlas.core.schema import (
    artefact,
    block,
    chat_turn,
    conversation,
    scoping_report,
    synthesis_result,
    task,
)
from policy_atlas.runtime.capability_registry import EVIDENCE_SEARCH, OPTIONS_SCOPING

#: The keys of a section's entry in ``synthesis_result.blocks`` that the read
#: model joins blocks by (``api/read_models/repository.py``): blocks with the
#: same four values are one section of the report.
SECTION_KEYS = ("title", "role", "focus", "nav_label")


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
    """

    target_id: str
    pin: dict[str, Any]
    capability_run_id: uuid.UUID | None
    component: str | None = None
    trace_id: str | None = None
    metadata: dict[str, Any] = {}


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
