"""Opening theory-of-change walks and following draft with check.

A theory of change runs two walks, each under its own intent record with
``purpose = 'toc'`` and ``context.toc_walk``:

- the **draft walk** runs under the record ``persist_approved_plan`` wrote
  with the approved plan; Start (``POST /runs``) opens it through
  ``_dispatch_run``;
- the **check walk** starts by itself the moment the draft walk succeeds:
  :func:`run_toc_sequence` mints it with :func:`admit_and_mint` and runs it
  inline on the worker that ran the draft (one hop, never twice for the same
  draft).

Restart rule: Start on a task that already has a graph mints a full check
walk instead of drafting again (:func:`start_scope`), so a check that failed
or was cut off always has a way forward.

The Task Agent speaks in code-authored lines with no model call: when
the check ends, and when an uploaded theory's read lands for the reader to
review. When the check follows the draft by itself, the draft's landing is not
announced: the two walks read as one run.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.locks import task_lock
from policy_atlas.api.routers.common import active_parentless_walk
from policy_atlas.api.run_queue import RunRefused, queue_run
from policy_atlas.core import run_status
from policy_atlas.core.schema import (
    capability_run,
    event_log,
    evidence_scope,
    runs,
    task_agent_transcript,
)
from policy_atlas.runtime.capability_registry import (
    THEORY_OF_CHANGE,
    expect_toc_plan,
    latest_approved_plan_row,
    validate_plan,
)
from policy_atlas.runtime.conversation_lifecycle import ensure_active_task_agent_conversation
from policy_atlas.runtime.runner import RunPlanOutcome
from policy_atlas.runtime.toc_plan import (
    TOC_CHECK_MODE_KEY,
    TOC_DRAFT_WALK_KEY,
    TOC_LINKS_KEY,
    TOC_PURPOSE,
    TOC_REVIEW_FIRST_KEY,
    TOC_STARTED_BY_KEY,
    TOC_STUDIES_KEY,
    TOC_WALK_CHECK,
    TOC_WALK_DRAFT,
    TOC_WALK_KEY,
    TocPlan,
)
from policy_atlas.runtime.worker import QUEUE_PAYLOAD_VERSION
from policy_atlas.theory_of_change import store
from policy_atlas.theory_of_change.store import has_graph

log = structlog.get_logger()

#: The Task Agent's line when a draft lands with no check after it (an
#: uploaded theory whose reading could not be found). Not posted when the
#: check follows the draft by itself (decision 13).
DRAFT_LANDED_MESSAGE = (
    "The draft is on the canvas. Policy Atlas is now checking each step against research "
    "and policy documents; you can read it while the check runs."
)

#: The line that ends the check's message.
STRESS_TEST_MESSAGE = (
    "When you are ready, ask in the chat what would make the critical connection fail here."
)



class TocRefused(Exception):
    """A theory-of-change walk could not be opened.

    Args:
        reason: ``run_active`` · ``no_plan``.
        message: A sentence for the log or an error body.
    """

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


def check_intent(plan: TocPlan) -> str:
    """The check walk's intent: the theory, never the place (S3)."""
    doing = plan.intervention or "the intervention"
    return (
        f"Evidence on whether {doing} brings about {plan.intended_change} "
        f"for {plan.target_population}, and on each step along the way."
    )


def mint_scope(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    plan_row: dict[str, Any] | Any,
    toc_walk: str,
    links: list[str] | None = None,
    draft_run_id: uuid.UUID | None = None,
    mode: str | None = None,
    started_by: str | None = None,
    studies: dict[str, list[str]] | None = None,
) -> uuid.UUID:
    """Insert one main theory-of-change intent record and return its id.

    Args:
        conn: Open transaction.
        task_id: The task.
        plan_row: The approved plan version (``plan_id``, ``payload``).
        toc_walk: ``draft`` or ``check``.
        links: The link ids a named-link check covers, or ``None``.
        draft_run_id: The draft walk a check follows, or ``None``.
        mode: Why a named check runs, or ``None`` for a full check.
        started_by: The user who started a named check.
        studies: Link id → the DOIs the user added to it.

    Returns:
        The new intent record's id.
    """
    plan = expect_toc_plan(validate_plan(THEORY_OF_CHANGE, plan_row["payload"]))
    context: dict[str, Any] = {"capability": THEORY_OF_CHANGE, TOC_WALK_KEY: toc_walk}
    if links:
        context[TOC_LINKS_KEY] = links
    if draft_run_id is not None:
        context[TOC_DRAFT_WALK_KEY] = str(draft_run_id)
    if mode is not None:
        context |= {TOC_CHECK_MODE_KEY: mode, TOC_STARTED_BY_KEY: started_by}
    if studies:
        context[TOC_STUDIES_KEY] = studies
    scope_id = uuid.uuid4()
    conn.execute(
        evidence_scope.insert().values(
            evidence_scope_id=scope_id,
            task_id=task_id,
            intent=plan.question if toc_walk == TOC_WALK_DRAFT else check_intent(plan),
            context=context,
            created_at=datetime.now(UTC),
            purpose=TOC_PURPOSE,
            plan_id=plan_row["plan_id"],
        )
    )
    return scope_id


def queue_check_after_draft(
    conn: Connection, *, task_id: uuid.UUID, draft_run_id: uuid.UUID, started_by: str | None
) -> uuid.UUID:
    """Store the check that follows a finished draft as a ``queued`` run (caller's transaction).

    It follows the walk before, so the limit for each person does not refuse it;
    a walk another surface started in the gap wins.

    Args:
        conn: A connection inside the transaction that ends the draft.
        task_id: The theory-of-change task.
        draft_run_id: The draft walk the check follows.
        started_by: Who started the draft.

    Returns:
        The check walk's id.

    Raises:
        TocRefused: If the task has an active walk or no approved plan.
    """
    task_lock(conn, task_id)
    if active_parentless_walk(conn, task_id) is not None:
        raise TocRefused("run_active", "the task already has an active run")
    plan_row = latest_approved_plan_row(conn, task_id)
    if plan_row is None:
        raise TocRefused("no_plan", "the task has no approved plan")
    scope_id = mint_scope(
        conn,
        task_id=task_id,
        plan_row=plan_row,
        toc_walk=TOC_WALK_CHECK,
        draft_run_id=draft_run_id,
    )
    try:
        return queue_run(
            conn,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan_row=plan_row,
            started_by=started_by,
            start_surface="follow_on",
        )
    except RunRefused as exc:
        raise TocRefused(exc.reason, exc.message) from None


def start_scope(conn: Connection, *, task_id: uuid.UUID, plan_row: Any) -> uuid.UUID:
    """The intent record Start runs: the draft's, or a full check once a graph exists.

    Args:
        conn: The connection, inside the start's transaction.
        task_id: The task.
        plan_row: The approved plan row ``POST /runs`` admitted.

    Returns:
        The intent record to run under.
    """
    if not has_graph(conn, task_id):
        return uuid.UUID(str(plan_row["evidence_scope_id"]))
    return mint_scope(conn, task_id=task_id, plan_row=plan_row, toc_walk=TOC_WALK_CHECK)


def walk_kind(conn: Connection, *, task_id: uuid.UUID, capability_run_id: uuid.UUID) -> str | None:
    """Return a walk's ``toc_walk`` kind, or ``None`` for any other walk."""
    context = walk_context(conn, task_id=task_id, capability_run_id=capability_run_id)
    return None if context is None else context.get(TOC_WALK_KEY)


def walk_context(
    conn: Connection, *, task_id: uuid.UUID, capability_run_id: uuid.UUID
) -> dict[str, Any] | None:
    """A theory-of-change walk's intent-record context, or ``None`` for any other walk."""
    row = conn.execute(
        select(evidence_scope.c.purpose, evidence_scope.c.context)
        .select_from(
            capability_run.join(
                evidence_scope,
                (evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
                & (evidence_scope.c.task_id == capability_run.c.task_id),
            )
        )
        .where(capability_run.c.capability_run_id == capability_run_id)
        .where(capability_run.c.task_id == task_id)
    ).one_or_none()
    if row is None or row.purpose != TOC_PURPOSE:
        return None
    return dict(row.context or {})


def _check_follows(conn: Connection, *, task_id: uuid.UUID, draft_run_id: uuid.UUID) -> bool:
    return (
        conn.execute(
            select(evidence_scope.c.evidence_scope_id)
            .where(evidence_scope.c.task_id == task_id)
            .where(evidence_scope.c.purpose == TOC_PURPOSE)
            .where(evidence_scope.c.context[TOC_DRAFT_WALK_KEY].astext == str(draft_run_id))
            .limit(1)
        ).first()
        is not None
    )


def run_toc_sequence(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    first_outcome: RunPlanOutcome,
) -> bool:
    """Follow a finished theory-of-change walk: draft → check, one hop.

    Posts the walk's chat line (:func:`post_walk_message`), then stores the
    check that follows a successful draft (:func:`follow_draft`) in a
    transaction of its own. A worker does the second inside the transaction
    that ends the draft instead.

    Args:
        engine: Database engine.
        task_id: The task.
        first_outcome: The walk that just ended.

    Returns:
        Whether a check walk was queued.
    """
    post_walk_message(engine, task_id=task_id, ended=first_outcome)
    walk_id = first_outcome.capability_run_id
    if walk_id is None:
        return False
    with engine.begin() as conn:
        return follow_draft(conn, task_id=task_id, walk_id=walk_id, status=first_outcome.status)


def post_walk_message(engine: Engine, *, task_id: uuid.UUID, ended: RunPlanOutcome) -> None:
    """Post the Task Agent's line for a theory-of-change walk that ended.

    A stopped walk says what stays and how to go on; a failed one why; a
    check its result; an uploaded theory's draft asks for its review. A draft
    that a check follows by itself posts nothing (the two walks read as one
    run, decision 13).

    Args:
        engine: Database engine.
        task_id: The task.
        ended: The walk that just ended.
    """
    walk_id = ended.capability_run_id
    if walk_id is None:
        return
    if ended.status == "aborted":
        # The user's Stop: say what stays and how to go on.
        post_agent_message(engine, task_id=task_id, text=STOPPED_MESSAGE)
        return
    if ended.status in _ENDED_BADLY:
        post_failure_message(engine, task_id=task_id, walk_id=walk_id)
        return
    if ended.status not in run_status.WITH_RESULT:
        return
    with engine.connect() as conn:
        context = walk_context(conn, task_id=task_id, capability_run_id=walk_id) or {}
    kind = context.get(TOC_WALK_KEY)
    if kind == TOC_WALK_CHECK:
        post_check_message(engine, task_id=task_id, walk_id=walk_id)
    elif kind == TOC_WALK_DRAFT and context.get(TOC_REVIEW_FIRST_KEY):
        # An uploaded theory: the user checks the reading first.
        post_agent_message(engine, task_id=task_id, text=_review_text(engine, task_id))


def follow_draft(conn: Connection, *, task_id: uuid.UUID, walk_id: uuid.UUID, status: str) -> bool:
    """Store the check walk that follows a draft walk that landed, as a ``queued`` run.

    Nothing for any other walk, for a draft that did not land, for an
    uploaded theory's draft (the user reviews it first), or when a check
    already follows this draft. A refusal is logged and stores nothing.

    Args:
        conn: A connection inside the caller's transaction (a worker's: the
            one that ends the draft).
        task_id: The task.
        walk_id: The walk that ended.
        status: How it ended.

    Returns:
        Whether a check walk was queued.
    """
    if status not in run_status.WITH_RESULT:
        return False
    context = walk_context(conn, task_id=task_id, capability_run_id=walk_id) or {}
    if context.get(TOC_WALK_KEY) != TOC_WALK_DRAFT or context.get(TOC_REVIEW_FIRST_KEY):
        return False
    if _check_follows(conn, task_id=task_id, draft_run_id=walk_id):
        log.info("toc.check_already_follows", task_id=str(task_id))
        return False
    savepoint = conn.begin_nested()
    try:
        queue_check_after_draft(
            conn,
            task_id=task_id,
            draft_run_id=walk_id,
            started_by=conn.execute(
                select(capability_run.c.started_by)
                .where(capability_run.c.task_id == task_id)
                .where(capability_run.c.capability_run_id == walk_id)
            ).scalar_one_or_none(),
        )
    except TocRefused as exc:
        savepoint.rollback()
        log.warning("toc.check_refused", task_id=str(task_id), reason=exc.reason)
        return False
    savepoint.commit()
    return True


def _review_text(engine: Engine, task_id: uuid.UUID) -> str:
    """The review message for an uploaded theory's draft: what came from the diagram."""
    from policy_atlas.theory_of_change.importing import latest_import, review_message
    from policy_atlas.theory_of_change.proposals import open_proposals

    with engine.connect() as conn:
        imported = latest_import(conn, task_id)
        graph, rows = store.load_graph(conn, task_id)
        completes = next(
            (p.summary for p in open_proposals(conn, task_id) if p.source == "draft"), None
        )
    if imported is None:
        return DRAFT_LANDED_MESSAGE
    codes = [row.code or key for key, row in rows.links.items() if row.origin != "imported"]
    suggested = sorted(codes, key=lambda c: int(c.lstrip("#")) if c.lstrip("#").isdigit() else 0)
    return review_message(
        imported,
        kept=len(rows.links) - len(suggested),
        suggested=suggested,
        boxes=len(graph.boxes),
        links=len(graph.links),
        completes=completes,
    )


def post_agent_message(
    engine: Engine, *, task_id: uuid.UUID, text: str, user_message: str = ""
) -> None:
    """Append one code-authored Task Agent line to the task's thread (no model call).

    Written as a completed transcript row, in the task's active Task Agent
    conversation; the user message is empty unless the line answers one.

    Args:
        engine: Database engine.
        task_id: The task.
        text: The line.
        user_message: The user's message it answers, if any.
    """
    now = datetime.now(UTC)
    with engine.begin() as conn:
        task_lock(conn, task_id)
        conversation_id = ensure_active_task_agent_conversation(conn, task_id=task_id, now=now)
        last = conn.execute(
            select(func.coalesce(func.max(task_agent_transcript.c.turn_index), -1)).where(
                task_agent_transcript.c.task_id == task_id
            )
        ).scalar_one()
        conn.execute(
            task_agent_transcript.insert().values(
                id=uuid.uuid4(),
                task_id=task_id,
                conversation_id=conversation_id,
                client_turn_id=uuid.uuid4(),
                turn_index=int(last) + 1,
                user_message=user_message,
                reply=text,
                task_agent_state=None,
                response=None,
                suggestions=[],
                status="completed",
                created_at=now,
                completed_at=now,
            )
        )


#: A check asked for while another walk runs waits as this event.
TOC_CHECK_QUEUED_EVENT = "toc.check_queued"
#: Which queued checks a walk took, or Stop cleared: ``{"sequences": [...]}``.
TOC_CHECK_DEQUEUED_EVENT = "toc.check_dequeued"


#: Where a check that waits behind a walk is kept: a list in that walk's
#: ``queue_payload``, one entry for each request (links, mode, studies, user).
PENDING_CHECKS_KEY = "pending_checks"
#: On a ``toc.check_queued`` event: where the check is held. The release before
#: this one held it in the event itself and wrote no such field.
HELD_IN_KEY = "held_in"
PENDING_CHECKS_HOME = "queue_payload"


def queue_check(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    walk_id: uuid.UUID,
    link_ids: list[str],
    mode: str,
    studies: dict[str, list[str]] | None,
    user_id: str,
) -> None:
    """Keep a named check to queue when the task's current walk ends.

    Stored in that walk's ``queue_payload``; the ``toc.check_queued`` event
    stays as history. Call with the task row locked.
    """
    from policy_atlas.core import events

    entry = {"links": link_ids, "mode": mode, "studies": studies or {}, "by": user_id}
    _set_pending(conn, walk_id, [*_pending(conn, walk_id), entry])
    # The event is history; the check itself is held in the run's payload.
    events.append(
        conn,
        task_id=task_id,
        run_id=None,
        event_type=TOC_CHECK_QUEUED_EVENT,
        payload={**entry, HELD_IN_KEY: PENDING_CHECKS_HOME},
    )


def _pending(conn: Connection, walk_id: uuid.UUID) -> list[dict[str, Any]]:
    payload = conn.execute(
        select(capability_run.c.queue_payload).where(
            capability_run.c.capability_run_id == walk_id
        )
    ).scalar_one_or_none()
    return list((payload or {}).get(PENDING_CHECKS_KEY, []))


def _set_pending(conn: Connection, walk_id: uuid.UUID, pending: list[dict[str, Any]]) -> None:
    payload = conn.execute(
        select(capability_run.c.queue_payload).where(
            capability_run.c.capability_run_id == walk_id
        )
    ).scalar_one_or_none()
    conn.execute(
        update(capability_run)
        .where(capability_run.c.capability_run_id == walk_id)
        .values(
            queue_payload={**(payload or {"v": QUEUE_PAYLOAD_VERSION}), PENDING_CHECKS_KEY: pending}
        )
    )


def queued_link_ids(conn: Connection, task_id: uuid.UUID) -> list[str]:
    """The links a queued check names, for the canvas's Queued state."""
    active = active_parentless_walk(conn, task_id)
    out: list[str] = []
    if active is None:
        return out
    for entry in _pending(conn, active["capability_run_id"]):
        out += [key for key in entry.get("links", []) if key not in out]
    return out


def clear_queue(conn: Connection, task_id: uuid.UUID) -> None:
    """Drop every queued check (the user's Stop)."""
    from policy_atlas.core import events

    # The task row before the run row, the order every walk write keeps.
    task_lock(conn, task_id)
    active = active_parentless_walk(conn, task_id)
    if active is None or not _pending(conn, active["capability_run_id"]):
        return
    _set_pending(conn, active["capability_run_id"], [])
    events.append(
        conn,
        task_id=task_id,
        run_id=None,
        event_type=TOC_CHECK_DEQUEUED_EVENT,
        payload={"reason": "stopped"},
    )


def take_queued_check(engine: Engine, *, task_id: uuid.UUID, ended_run_id: uuid.UUID) -> bool:
    """Queue one check walk for the checks that waited behind a walk that ended.

    :func:`write_waiting_checks` in a transaction of its own.

    Args:
        engine: Database engine.
        task_id: The task.
        ended_run_id: The walk that ended, whose ``queue_payload`` holds the checks.

    Returns:
        Whether a check walk was queued.
    """
    with engine.begin() as conn:
        return write_waiting_checks(conn, task_id=task_id, ended_run_id=ended_run_id)


def write_waiting_checks(conn: Connection, *, task_id: uuid.UUID, ended_run_id: uuid.UUID) -> bool:
    """Queue one check walk for the oldest check that waited behind a walk that ended.

    Call in the transaction that ends the walk, after its end is written. The
    oldest entry's mode takes every entry of that mode (their links and
    studies merged); entries of another mode keep waiting on the new walk.
    When another walk is active (one that follows the walk that ended, or
    one another surface started), the entries move to wait behind it.

    Args:
        conn: A connection inside the caller's transaction.
        task_id: The task.
        ended_run_id: The walk that ended, whose ``queue_payload`` holds the checks.

    Returns:
        Whether a check walk was queued.
    """
    task_lock(conn, task_id)
    pending = _pending(conn, ended_run_id)
    if not pending:
        return False
    _set_pending(conn, ended_run_id, [])
    return queue_waiting_checks(conn, task_id=task_id, entries=pending)


def queue_waiting_checks(
    conn: Connection, *, task_id: uuid.UUID, entries: list[dict[str, Any]]
) -> bool:
    """Queue checks that wait: one check walk for the oldest mode, or behind the active walk.

    The oldest entry's mode takes every entry of that mode (their links and
    studies merged, the first entry's user); entries of another mode wait on
    the new walk. While another walk is active the entries wait behind it, in
    its ``queue_payload``. Call with the task row locked.

    Args:
        conn: A connection inside the caller's transaction.
        task_id: The task.
        entries: The checks, oldest first (``links``, ``mode``, ``studies``, ``by``).

    Returns:
        Whether a check walk was queued.
    """
    from policy_atlas.core import events

    pending = entries
    if not pending:
        return False
    active = active_parentless_walk(conn, task_id)
    if active is not None:
        moved = _pending(conn, active["capability_run_id"])
        _set_pending(conn, active["capability_run_id"], [*pending, *moved])
        return False
    plan_row = latest_approved_plan_row(conn, task_id)
    if plan_row is None:
        return False
    mode = pending[0]["mode"]
    batch = [entry for entry in pending if entry["mode"] == mode]
    rest = [entry for entry in pending if entry["mode"] != mode]
    links: list[str] = []
    studies: dict[str, list[str]] = {}
    for entry in batch:
        links += [key for key in entry.get("links", []) if key not in links]
        for key, dois in (entry.get("studies") or {}).items():
            kept = studies.setdefault(key, [])
            kept += [doi for doi in dois if doi not in kept]
    user_id = str(batch[0].get("by") or "")
    events.append(
        conn,
        task_id=task_id,
        run_id=None,
        event_type=TOC_CHECK_DEQUEUED_EVENT,
        payload={"taken": len(batch)},
    )
    scope_id = mint_scope(
        conn,
        task_id=task_id,
        plan_row=plan_row,
        toc_walk=TOC_WALK_CHECK,
        links=links,
        mode=mode,
        started_by=user_id,
        studies=studies,
    )
    walk_id = queue_run(
        conn,
        task_id=task_id,
        evidence_scope_id=scope_id,
        plan_row=plan_row,
        started_by=user_id or None,
        start_surface="follow_on",
        payload={PENDING_CHECKS_KEY: rest} if rest else None,
    )
    log.info("toc.queued_check_taken", task_id=str(task_id), capability_run_id=str(walk_id))
    return True


#: Posted when the user stops a check.
STOPPED_MESSAGE = (
    "The check stopped. What it finished stays on the canvas. Connections it did not "
    "reach show Needs evidence: use Find evidence in the toolbar to check them."
)


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 'es' if noun.endswith('h') else 's'}"


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _pending_found(conn: Connection, *, task_id: uuid.UUID, walk_id: uuid.UUID) -> str | None:
    """The message for a named check (a ``TOC_CHECK_MODE_KEY`` mode), or ``None`` for a full check.

    It says what the check searched, read and set aside, then one line per
    connection: how many documents test the step and the verdict now.
    """
    from policy_atlas.core.schema import toc_item_evidence, toc_link
    from policy_atlas.theory_of_change.review import _theory

    context = walk_context(conn, task_id=task_id, capability_run_id=walk_id)
    mode = (context or {}).get(TOC_CHECK_MODE_KEY)
    if mode == "report":
        return "The report is updated for the theory as it is now."
    if mode not in ("new_items", "check_again", "add_study", "find_more"):
        return None
    link_ids = [uuid.UUID(key) for key in (context or {}).get("links") or []]
    code_of = {
        row.link_id: row.code
        for row in conn.execute(
            select(toc_link.c.link_id, toc_link.c.code).where(toc_link.c.link_id.in_(link_ids))
        )
    }
    judged: dict[uuid.UUID, list[str]] = {}
    for row in conn.execute(
        select(toc_item_evidence.c.link_id, toc_item_evidence.c.support)
        .where(toc_item_evidence.c.task_id == task_id)
        .where(toc_item_evidence.c.capability_run_id == walk_id)
    ):
        judged.setdefault(row.link_id, []).append(row.support)
    verdicts = {link["code"]: link["verdict"] for link in _theory(conn, task_id)["links"]}
    done = {
        "new_items": "Finding evidence",
        "check_again": "Checking again",
        "add_study": "Adding the study",
        "find_more": "Finding more evidence",
    }[mode]
    codes = [code_of[key] for key in link_ids if code_of.get(key)]
    lines = [f"{done} for {_and(codes) if codes else 'the connection'} is done."]
    for key in link_ids:
        code = code_of.get(key)
        if not code:
            continue
        supports = judged.get(key, [])
        testing = sum(1 for support in supports if support != "not_about")
        verdict = verdicts.get(code, "Not enough evidence")
        prefix = f"{code}: " if len(codes) > 1 else ""
        if not supports:
            lines.append(
                f"{prefix}It found no new documents to judge. The verdict stays {verdict}."
            )
        elif testing == 0:
            lines.append(
                f"{prefix}It judged {_plural(len(supports), 'new document')}, but none tests "
                f"this step, so they are listed as not about it. The verdict stays {verdict}."
            )
        elif mode == "find_more":
            lines.append(
                f"{prefix}{_plural(testing, 'new document')} of {len(supports)} test this step. "
                "They wait for you to accept them in its sidebar."
            )
        else:
            lines.append(
                f"{prefix}{testing} of {_plural(len(supports), 'document')} test this step. "
                f"The verdict is now {verdict}."
            )
    return "\n".join(lines)


#: A walk that ended with an error: the chat says so and how to try again.
_ENDED_BADLY = frozenset({"failed", "interrupted"})


def failure_reason(error: str | None) -> str:
    """A walk's error in plain words for the chat; the full error stays in the logs."""
    text = error or ""
    if text.startswith("the draft failed its structure checks:"):
        return "the draft did not pass its structure check (" + text.split(":", 1)[1].strip() + ")"
    if "json_invalid" in text or "validation error" in text:
        return "the model's answer could not be read"
    return "something went wrong on our side"


def post_failure_message(engine: Engine, *, task_id: uuid.UUID, walk_id: uuid.UUID) -> None:
    """Say a walk failed, why in plain words, and how to try again."""
    with engine.connect() as conn:
        kind = walk_kind(conn, task_id=task_id, capability_run_id=walk_id)
        error = conn.execute(
            select(event_log.c.payload["error"].astext)
            .where(
                event_log.c.task_id == task_id,
                # The error is on the failing step's own run, which belongs to the walk.
                event_log.c.run_id.in_(
                    select(runs.c.run_id).where(runs.c.capability_run_id == walk_id)
                ),
                event_log.c.event_type == "run.failed",
            )
            .order_by(event_log.c.sequence.desc())
            .limit(1)
        ).scalar_one_or_none()
    reason = failure_reason(error)
    text = (
        f"I couldn't draft the theory: {reason}. Press “Draft the theory” to try again."
        if kind == TOC_WALK_DRAFT
        else f"The evidence check stopped: {reason}. What it finished stays on the canvas. "
        "Press “Check the evidence” on the Result tab to try again."
    )
    post_agent_message(engine, task_id=task_id, text=text)


def post_check_message(engine: Engine, *, task_id: uuid.UUID, walk_id: uuid.UUID) -> None:
    """Post the check's end message: where the results are, then the stress-test suggestion.

    The verdict and the findings are on the Result tab; the chat only points
    there (the longer summary read as bitty). A Find more
    evidence walk says instead how many new documents wait for the user,
    and where.
    """
    with engine.connect() as conn:
        found = _pending_found(conn, task_id=task_id, walk_id=walk_id)
    if found is not None:
        post_agent_message(engine, task_id=task_id, text=found)
        return
    post_agent_message(
        engine,
        task_id=task_id,
        text="The evidence check is done. Read the full report in the Result tab. "
        + STRESS_TEST_MESSAGE,
    )
