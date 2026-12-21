"""What an option's steps read: the option as text, its status, its documents and its basis.

Every function reads stored rows; nothing is kept in the process between
steps. The option's documents are the ones its walks' searches found (acquired
or seen again on the intent record of any generation of the same option and
design version, so a rerun that searches nothing again still finds them); the
documents it holds are the ones of those that passed its own walk's screen.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from datetime import date
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.engine import Connection, Row

from policy_atlas.core.schema import (
    document_read,
    event_log,
    option,
    option_assessment,
    task_source_snapshot,
)
from policy_atlas.options_scoping.assess.limits import OPTION_DOCUMENT_LIMIT
from policy_atlas.options_scoping.design import OptionDesign
from policy_atlas.options_scoping.reads.first_read import chosen_documents
from policy_atlas.options_scoping.shortlist.cards import option_cards

#: What the status sentence says when the option has not been marked.
NOT_CHECKED = "Not yet checked against current policy."

_STATUS_WORDS: dict[str, str] = {
    "in_place": "It is already in place here",
    "in_place_in_part": "It is in place here in part",
    "announced": "It has been announced here and is not yet in force",
    "ended": "It was in place here and has ended",
    "none_found": "Nothing like it was found in place here",
}


def option_row(conn: Connection, *, task_id: uuid.UUID, option_id: uuid.UUID) -> Row[Any]:
    """Return the option's row.

    Args:
        conn: Open connection.
        task_id: The task.
        option_id: The option.

    Returns:
        The ``option`` row.
    """
    return conn.execute(
        select(option).where(option.c.task_id == task_id).where(option.c.option_id == option_id)
    ).one()


def option_text(row: Row[Any]) -> str:
    """The option's name and design as one paragraph, as the option search reads it.

    Args:
        row: The ``option`` row.

    Returns:
        The design's intent text; the name and description when the stored
        design does not validate.
    """
    try:
        return OptionDesign.model_validate(row.design).as_intent()
    except ValidationError:
        return f"{row.name}. {row.description}"


def ledger_json(ledger: Mapping[str, Any] | None) -> str:
    """The scheme ledger's three lists as the prompts read them.

    Args:
        ledger: The stored scheme ledger, or ``None``.

    Returns:
        ``schemes``, ``named_not_held`` and ``unsure`` as indented JSON.
    """
    ledger = ledger or {}
    return json.dumps(
        {key: ledger.get(key, []) for key in ("schemes", "named_not_held", "unsure")},
        ensure_ascii=False,
        indent=1,
    )


def status_text(row: Row[Any]) -> str:
    """How the option relates to what is in place, in plain sentences built from its status.

    Args:
        row: The ``option`` row.

    Returns:
        The sentences, or :data:`NOT_CHECKED` when the option has no status.
    """
    if row.status is None:
        return NOT_CHECKED
    basis = row.status_basis or {}
    lead = _STATUS_WORDS[row.status]
    if basis.get("home_government"):
        lead += f", for {basis['home_government']}"
    sentences = [f"{lead}."]
    if basis.get("phrase"):
        sentences.append(f"What exists: {basis['phrase']}.")
    if basis.get("where"):
        sentences.append(f"Where: {basis['where']}.")
    if basis.get("date"):
        sentences.append(f"Date: {basis['date']}.")
    if row.status_also_in:
        sentences.append(f"Also in place in: {', '.join(row.status_also_in)}.")
    if row.would_be_new:
        sentences.append(f"What would be new: {row.would_be_new}")
    return " ".join(sentences)


def longlist_findings(conn: Connection, *, task_id: uuid.UUID, option_id: uuid.UUID) -> str:
    """What the longlist recorded about the option: its card, as text.

    Args:
        conn: Open connection.
        task_id: The task.
        option_id: The option.

    Returns:
        The card's text, or a plain line when the read model finds no card.
    """
    cards = option_cards(
        conn, task_id=task_id, option_ids=[option_id], today_year=date.today().year
    )
    card = cards.get(option_id)
    return card.render() if card is not None else "The longlist recorded nothing on this option."


def option_scopes(conn: Connection, *, task_id: uuid.UUID, scope_id: uuid.UUID) -> list[str]:
    """The intent records of every generation of the option an option walk assesses.

    Args:
        conn: Open connection.
        task_id: The task.
        scope_id: The option walk's intent record.

    Returns:
        The intent record ids, as text, of every assessment of the same option
        and design version that opened a walk, this one included; only
        ``scope_id`` when no assessment names it.
    """
    owner = conn.execute(
        select(option_assessment.c.option_id, option_assessment.c.design_version)
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.evidence_scope_id == scope_id)
    ).one_or_none()
    if owner is None:
        return [str(scope_id)]
    scopes = conn.execute(
        select(option_assessment.c.evidence_scope_id)
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_id == owner.option_id)
        .where(option_assessment.c.design_version == owner.design_version)
        .where(option_assessment.c.evidence_scope_id.is_not(None))
    ).scalars()
    return sorted({str(scope) for scope in scopes} | {str(scope_id)})


def scope_documents(
    conn: Connection, *, task_id: uuid.UUID, scope_id: uuid.UUID
) -> list[uuid.UUID]:
    """The documents the option's searches found: acquired, or already held and seen again.

    Read from the walk's own intent record and those of the option's earlier
    generations (:func:`option_scopes`).

    Args:
        conn: Open connection.
        task_id: The task.
        scope_id: The option walk's intent record.

    Returns:
        The task's document rows, each once, in the order they were found.
    """
    found: list[uuid.UUID] = []
    for raw in conn.execute(
        select(event_log.c.payload["task_source_snapshot_id"].astext)
        .where(event_log.c.task_id == task_id)
        .where(event_log.c.event_type.in_(["source.acquired", "source.seen_again"]))
        .where(
            event_log.c.payload["evidence_scope_id"].astext.in_(
                option_scopes(conn, task_id=task_id, scope_id=scope_id)
            )
        )
        .order_by(event_log.c.sequence)
    ).scalars():
        tss_id = uuid.UUID(raw)
        if tss_id not in found:
            found.append(tss_id)
    return found


def held_documents(
    conn: Connection, *, task_id: uuid.UUID, scope_id: uuid.UUID
) -> list[uuid.UUID]:
    """The documents the option holds: those of its scope that passed its screen, to the limit.

    Args:
        conn: Open connection.
        task_id: The task.
        scope_id: The option walk's intent record.

    Returns:
        The task's document rows, in the first read's order.
    """
    return chosen_documents(conn, task_id=task_id, scope_id=scope_id, limit=OPTION_DOCUMENT_LIMIT)


def first_reads(
    conn: Connection, *, task_id: uuid.UUID, ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Each document's stored first read (its ``content``).

    Args:
        conn: Open connection.
        task_id: The task.
        ids: The documents.

    Returns:
        Document row → its first read's content; documents with none are left out.
    """
    if not ids:
        return {}
    rows = conn.execute(
        select(document_read.c.task_source_snapshot_id, document_read.c.content)
        .where(document_read.c.task_id == task_id)
        .where(document_read.c.purpose == "first_read")
        .where(document_read.c.task_source_snapshot_id.in_(ids))
        .order_by(document_read.c.created_at)
    ).all()
    return {row.task_source_snapshot_id: dict(row.content or {}) for row in rows}


def search_plan_parts(search_plan: Any) -> tuple[str, str]:
    """The mechanism sentence and the relatives (as JSON text) of a stored search plan.

    Args:
        search_plan: ``option_assessment.search_plan``.

    Returns:
        ``(mechanism, relatives_json)``.
    """
    plan = search_plan if isinstance(search_plan, dict) else {}
    return (
        str(plan.get("mechanism") or "not stated"),
        json.dumps(plan.get("relatives", []), ensure_ascii=False),
    )


def merge_basis(
    conn: Connection, *, task_id: uuid.UUID, option_assessment_id: uuid.UUID, **values: Any
) -> dict[str, Any]:
    """Merge keys into an assessment's ``basis`` and return the whole basis.

    Args:
        conn: Open connection; the write joins its transaction.
        task_id: The task.
        option_assessment_id: The row.
        **values: The keys to set.

    Returns:
        The basis as stored.
    """
    current = conn.execute(
        select(option_assessment.c.basis)
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_assessment_id == option_assessment_id)
    ).scalar_one()
    basis = {**(current or {}), **values}
    conn.execute(
        option_assessment.update()
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_assessment_id == option_assessment_id)
        .values(basis=basis)
    )
    return basis


def refresh_basis_counts(
    conn: Connection, *, task_id: uuid.UUID, option_assessment_id: uuid.UUID, scope_id: uuid.UUID
) -> dict[str, Any]:
    """Count the basis from stored rows and store it on the assessment.

    Args:
        conn: Open connection; the write joins its transaction.
        task_id: The task.
        option_assessment_id: The row.
        scope_id: The option walk's intent record.

    Returns:
        The basis as stored: ``searches_planned``, ``searches_run``,
        ``documents_found`` (the option's own searches only), ``held``,
        ``held_from_baseline`` (held documents carried from the baseline),
        ``read_in_full`` and ``abstract_only``,
        and on each held document's screen decision its ``text`` (``full
        text`` or ``abstract only``), beside what other steps stored there.
    """
    plan = conn.execute(
        select(option_assessment.c.search_plan)
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_assessment_id == option_assessment_id)
    ).scalar_one()
    planned = sum(
        len(lane.get("searches", [])) for lane in (plan or {}).get("lanes", [])
    )
    run = conn.execute(
        select(func.count())
        .select_from(event_log)
        .where(event_log.c.task_id == task_id)
        .where(event_log.c.event_type == "search.executed")
        .where(
            event_log.c.payload["evidence_scope_id"].astext.in_(
                option_scopes(conn, task_id=task_id, scope_id=scope_id)
            )
        )
    ).scalar_one()
    held = held_documents(conn, task_id=task_id, scope_id=scope_id)
    full = set(
        conn.execute(
            select(task_source_snapshot.c.task_source_snapshot_id)
            .where(task_source_snapshot.c.task_id == task_id)
            .where(task_source_snapshot.c.task_source_snapshot_id.in_(held))
            .where(task_source_snapshot.c.full_text_snapshot_id.is_not(None))
        ).scalars()
    )
    documents = dict(
        (basis_of(conn, task_id=task_id, option_assessment_id=option_assessment_id) or {}).get(
            "documents", {}
        )
    )
    for tss_id in held:
        if str(tss_id) in documents:
            documents[str(tss_id)] = {
                **documents[str(tss_id)],
                "text": "full text" if tss_id in full else "abstract only",
            }
    return merge_basis(
        conn,
        task_id=task_id,
        option_assessment_id=option_assessment_id,
        documents=documents,
        searches_planned=planned,
        searches_run=int(run),
        documents_found=len(scope_documents(conn, task_id=task_id, scope_id=scope_id)),
        held=len(held),
        held_from_baseline=sum(
            1 for tss_id in held if documents.get(str(tss_id), {}).get("from_baseline")
        ),
        read_in_full=len(full),
        abstract_only=len(held) - len(full),
    )


def basis_of(
    conn: Connection, *, task_id: uuid.UUID, option_assessment_id: uuid.UUID
) -> dict[str, Any] | None:
    """Return an assessment's stored ``basis``.

    Args:
        conn: Open connection.
        task_id: The task.
        option_assessment_id: The row.

    Returns:
        The basis, or ``None`` before any step stored one.
    """
    basis: dict[str, Any] | None = conn.execute(
        select(option_assessment.c.basis)
        .where(option_assessment.c.task_id == task_id)
        .where(option_assessment.c.option_assessment_id == option_assessment_id)
    ).scalar_one()
    return basis
