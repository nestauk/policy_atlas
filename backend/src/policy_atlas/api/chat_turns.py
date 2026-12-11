"""Two-phase durable service for task-scoped read-only chat turns."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import structlog
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import Connection, Engine, RowMapping

from policy_atlas.api.answer_core import (
    AnswerBackends,
    answer_over_scope,
)
from policy_atlas.api.app import ApiCapacity, ApiConflict
from policy_atlas.api.chat_scope import resolve_terminal_run_components
from policy_atlas.api.routers.access import own_chat_leg
from policy_atlas.core import run_status
from policy_atlas.core.embeddings import EmbeddingBackend
from policy_atlas.core.schema import capability_run, chat_turn, conversation, task
from policy_atlas.runtime.chat_backend import ChatBackend
from policy_atlas.runtime.chat_prompt import CHAT_MESSAGE_MAX

log = structlog.get_logger()

_PENDING_TTL = timedelta(minutes=10)
#: How many pending chat turns one *acting user* may hold at once, across
#: every conversation they created.
_USER_PENDING_CAP = 2
#: How many pending chat turns one task may hold at once, whoever started
#: them: two people each at their own cap fill it, so one person at their cap
#: never shuts another out, and a large organisation cannot pile turns onto
#: one task.
_TASK_PENDING_CAP = 4
_TURN_LOCKS_MAX = 256
_turn_locks_guard = threading.Lock()
_turn_locks: dict[uuid.UUID, threading.Lock] = {}


@dataclass(frozen=True)
class ChatTurnResult:
    """Completed durable chat-turn projection returned by the service."""

    id: uuid.UUID
    conversation_id: uuid.UUID
    turn_index: int
    client_turn_id: uuid.UUID
    user_message: str
    answer: str | None
    answer_payload: dict[str, Any] | None
    capability_run_id: uuid.UUID | None
    status: str
    created_at: datetime
    completed_at: datetime | None
    replayed: bool


class ChatTurnCancelled(Exception):
    """Internal control signal for an explicitly cancelled chat turn."""


def _now() -> datetime:
    """Return a timezone-aware persistence timestamp."""
    return datetime.now(UTC)


def _turn_lock(conversation_id: uuid.UUID) -> threading.Lock:
    """Return the bounded process-local single-flight guard for one chat."""
    with _turn_locks_guard:
        if conversation_id not in _turn_locks and len(_turn_locks) >= _TURN_LOCKS_MAX:
            for key in [key for key, lock in _turn_locks.items() if not lock.locked()]:
                del _turn_locks[key]
        return _turn_locks.setdefault(conversation_id, threading.Lock())


def _row_result(row: RowMapping, *, replayed: bool) -> ChatTurnResult:
    """Project a durable chat row without recomputing its answer."""
    payload = row["answer_payload"]
    return ChatTurnResult(
        id=row["id"],
        conversation_id=row["conversation_id"],
        turn_index=row["turn_index"],
        client_turn_id=row["client_turn_id"],
        user_message=row["user_message"],
        answer=row["answer"],
        answer_payload=dict(payload) if isinstance(payload, dict) else None,
        capability_run_id=row["capability_run_id"],
        status=row["status"],
        created_at=row["created_at"],
        completed_at=row["completed_at"],
        replayed=replayed,
    )


def _expire_stale_pending_turns(conn: Connection, *, user_id: str) -> None:
    """Mark the acting user's expired pending chat turns failed, in this transaction.

    **Keyed to the conversation's creator, not the task owner**.
    The sweep and the cap it feeds are one change, not two: the
    cap counts an acting user's pending turns, so a sweep that still selected
    by ``task.owner_user_id`` would leave a colleague's dead turns pending
    for ever — rate-limiting them permanently, on every task, with no
    operator lever — while an owner's sweep silently failed other people's
    in-flight turns.

    Args:
        conn: Open connection inside the caller's reservation transaction.
        user_id: The acting user's token subject.
    """
    own_conversations = (
        select(conversation.c.id)
        .select_from(conversation.join(task, conversation.c.task_id == task.c.task_id))
        .where(own_chat_leg(user_id))
    )
    conn.execute(
        update(chat_turn)
        .where(chat_turn.c.conversation_id.in_(own_conversations))
        .where(chat_turn.c.status == "pending")
        .where(chat_turn.c.created_at < _now() - _PENDING_TTL)
        .values(status="failed", completed_at=_now())
    )


def _first_question_title(message: str) -> str:
    """Return the server-derived, word-boundary title for a new chat."""
    normalized = " ".join(message.split())
    if len(normalized) <= 80:
        return normalized or "New chat"
    boundary = normalized.rfind(" ", 0, 80)
    return normalized[: boundary if boundary > 0 else 80]


def _phase_one_turn(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_id: str,
    message: str,
    client_turn_id: uuid.UUID,
    reserved_turn_id: uuid.UUID | None = None,
) -> ChatTurnResult | uuid.UUID:
    """Reserve one chat row, or replay a completed one, under the conversation lock.

    **The lock is on the ``conversation`` row, not the task row**.
    Three findings moved it:

    - *What the task lock was thought to protect, it did not.* The chat
      turn's ``run_active`` fence reads ``capability_run`` under the lock, and
      a start stores its ``queued`` row under the task row's lock, which this
      function does not hold, so the fence is a best-effort read.
    - *What it actually protected is the reservation itself* — the
      per-conversation "one pending turn" check, the ``client_turn_id``
      idempotency branch, the ``max(turn_index)`` read and the title write.
      Every one of those is scoped to a single conversation, which is the row
      now locked. Narrower **and** more precise: two chats in one task no
      longer serialise against each other at all.
    - *A colleague may now reserve a turn*, and their path must not take
      ``FOR UPDATE`` on the owner's task row — it would block
      the owner's own rename, archive and run-start for the length of the
      colleague's transaction.

    ``of=conversation`` is load-bearing: this select joins ``task``, and a
    bare ``FOR UPDATE`` would lock the joined task row too, reintroducing
    exactly the block the contract forbids. Pinned structurally by
    ``test_reservation_locks_the_conversation_row_never_the_owners_task``.

    **A second lock covers the one thing the first cannot.** Moving the row
    lock to the conversation left the ``_USER_PENDING_CAP`` check unserialized:
    that count is keyed to the *acting user* and spans every conversation they
    created, so two simultaneous POSTs to two different chats lock two
    different rows, both count below the cap and both insert. The cap is
    restored by a transaction-scoped advisory lock on the acting subject, taken
    immediately before the count and released by the commit — the conversation
    lock still serializing the turn indices, the title write and the
    idempotency branch within one chat.

    **A third lock bounds the task.** ``_TASK_PENDING_CAP`` counts every
    live pending turn on the task, whoever started it, under an advisory lock
    keyed to the task and taken after the user's lock.

    Authorization is layered, not duplicated: the **router** resolves the
    caller's tenancy grade on the task (``chat_mutable_task`` — owner or
    same-org colleague, never an admin), and this function enforces the
    own-conversation rule that the cap and the sweeper are keyed to.

    Args:
        conn: Open connection already inside the caller's transaction.
        task_id: The conversation's task.
        conversation_id: Active chat conversation id.
        user_id: The acting user — the conversation's creator, or the task
            owner for a row written before authors were recorded (no creator).
        message: Current user question.
        client_turn_id: Client-minted idempotency key.
        reserved_turn_id: The turn id the caller itself already reserved for
            this client_turn_id, if any (the streaming worker re-entering its
            own reservation). A live ``pending`` row under this
            client_turn_id is only retried in place when it matches; any
            other caller racing the same client_turn_id gets a conflict
            instead of resetting — and possibly double-running — a turn that
            is not its own.
    """
    chat = (
        conn.execute(
            select(conversation)
            .select_from(
                conversation.join(task, conversation.c.task_id == task.c.task_id)
            )
            .where(conversation.c.id == conversation_id)
            .where(conversation.c.task_id == task_id)
            .where(task.c.status == "active")
            .where(own_chat_leg(user_id))
            .with_for_update(of=conversation)
        )
        .mappings()
        .one_or_none()
    )
    if chat is None or chat["status"] != "active":
        raise LookupError("chat conversation not found")

    # The advisory lock is taken before the sweep, not just before the cap
    # count: the sweep UPDATEs stale rows across all of this user's
    # conversations while the caller holds only one conversation's row lock,
    # so two concurrent reservations by one user could otherwise deadlock on
    # chat_turn rows swept in opposite orders. Full rationale at the cap
    # check below.
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:user_id))"), {"user_id": user_id}
    )
    _expire_stale_pending_turns(conn, user_id=user_id)
    existing = (
        conn.execute(
            select(chat_turn)
            .where(chat_turn.c.conversation_id == conversation_id)
            .where(chat_turn.c.client_turn_id == client_turn_id)
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        if existing["user_message"] != message:
            raise ApiConflict("stale_turn", "client turn id is bound to a different message")
        if existing["status"] == "completed":
            return _row_result(existing, replayed=True)

    active_run = conn.execute(
        select(capability_run.c.capability_run_id)
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.status.in_(run_status.ACTIVE))
        .limit(1)
    ).scalar_one_or_none()
    if active_run is not None:
        raise ApiConflict("run_active", "finish the active run before starting a chat turn")
    completed_run = conn.execute(
        select(capability_run.c.capability_run_id)
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.status.in_(run_status.WITH_RESULT))
        .limit(1)
    ).scalar_one_or_none()
    if completed_run is None:
        raise ApiConflict("no_completed_run", "complete an analysis run before starting a chat")

    if existing is not None:
        latest_id = conn.execute(
            select(chat_turn.c.id)
            .where(chat_turn.c.conversation_id == conversation_id)
            .order_by(chat_turn.c.turn_index.desc())
            .limit(1)
        ).scalar_one()
        if latest_id != existing["id"]:
            raise ApiConflict("stale_turn", "only the latest chat turn may be retried")
        pending_after = conn.execute(
            select(chat_turn.c.id)
            .where(chat_turn.c.conversation_id == conversation_id)
            .where(chat_turn.c.turn_index > existing["turn_index"])
            .where(chat_turn.c.status == "pending")
            .limit(1)
        ).scalar_one_or_none()
        if pending_after is not None:
            raise ApiConflict("stale_turn", "a newer chat turn is pending")
        if existing["status"] == "pending" and existing["id"] != reserved_turn_id:
            # A live pending row under this client_turn_id belongs to someone
            # else's in-flight attempt (or a distinct racing call of our own) —
            # only the caller that reserved this exact row may proceed past
            # here (single-flight is the DB row, gated inside this lock).
            raise ApiConflict("chat_turn_in_progress", "a chat turn is already running")
        # A terminal failed/cancelled row, or the caller's own reserved
        # pending row, is retried in place. The streaming router registers
        # the live cancel handle before this second pass, so a newly
        # received explicit stop cannot be mistaken for a retry here.
        conn.execute(
            update(chat_turn)
            .where(chat_turn.c.id == existing["id"])
            .values(
                answer=None,
                answer_payload=None,
                capability_run_id=None,
                status="pending",
                completed_at=None,
            )
        )
        return cast(uuid.UUID, existing["id"])

    pending = conn.execute(
        select(chat_turn.c.id)
        .where(chat_turn.c.conversation_id == conversation_id)
        .where(chat_turn.c.status == "pending")
        .limit(1)
    ).scalar_one_or_none()
    if pending is not None:
        raise ApiConflict("chat_turn_in_progress", "a chat turn is already running")
    # Re-keyed from the task owner to the acting user,
    # in the same edit as the sweeper above — re-keying either alone is
    # the defect the contract names. Scope is deliberately unchanged: still
    # one bound over *all* of the counted subject's pending turns, across
    # every task, not a per-task or per-conversation allowance. The task's
    # own bound follows it (``_TASK_PENDING_CAP``).
    # The conversation-row lock cannot serialize a per-user count across
    # conversations: two POSTs from one person to two different chats lock two
    # different rows, so both read a count below the cap and both insert. The
    # cap's subject is the acting user, so the lock has to be too — a
    # transaction-scoped advisory lock keyed to their subject, held until this
    # reservation commits, so the second transaction counts the first one's
    # row instead of racing it. `hashtext` is stable within a database, and a
    # collision between two subjects costs a needless wait and nothing else.
    # (The lock itself is taken earlier, before the stale-turn sweep.)
    user_pending = conn.execute(
        select(func.count())
        .select_from(
            chat_turn.join(conversation, chat_turn.c.conversation_id == conversation.c.id).join(
                task, conversation.c.task_id == task.c.task_id
            )
        )
        .where(own_chat_leg(user_id))
        .where(chat_turn.c.status == "pending")
    ).scalar_one()
    if int(user_pending) >= _USER_PENDING_CAP:
        raise ApiCapacity("chat_capacity", "too many chat turns are in progress")
    # The task's own bound, serialized the same way under a second advisory
    # lock keyed to the task: two members reserving on one task at once lock
    # two different users, so without it both would count below this cap. It
    # is always taken after the user's lock, so the order is the same for
    # every reservation. A pending turn older than its time to live counts
    # for nobody: only its own author's next reservation sweeps it.
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"chat:{task_id}"}
    )
    task_pending = conn.execute(
        select(func.count())
        .select_from(
            chat_turn.join(conversation, chat_turn.c.conversation_id == conversation.c.id)
        )
        .where(conversation.c.task_id == task_id)
        .where(chat_turn.c.status == "pending")
        .where(chat_turn.c.created_at >= _now() - _PENDING_TTL)
    ).scalar_one()
    if int(task_pending) >= _TASK_PENDING_CAP:
        raise ApiCapacity("chat_capacity", "too many chat turns are in progress on this task")

    if chat["title"] == "New chat":
        conn.execute(
            update(conversation)
            .where(conversation.c.id == conversation_id)
            .values(title=_first_question_title(message))
        )
    max_turn_index = conn.execute(
        select(func.coalesce(func.max(chat_turn.c.turn_index), -1)).where(
            chat_turn.c.conversation_id == conversation_id
        )
    ).scalar_one()
    turn_id = uuid.uuid4()
    conn.execute(
        chat_turn.insert().values(
            id=turn_id,
            conversation_id=conversation_id,
            turn_index=int(max_turn_index) + 1,
            client_turn_id=client_turn_id,
            user_message=message,
            answer=None,
            answer_payload=None,
            capability_run_id=None,
            status="pending",
            created_at=_now(),
            completed_at=None,
        )
    )
    return turn_id


def _chat_inputs(
    engine: Engine, *, conversation_id: uuid.UUID, turn_id: uuid.UUID
) -> tuple[uuid.UUID | None, list[tuple[str, str]]]:
    """Read the immutable frame selector and completed prior turn window."""
    with engine.connect() as conn:
        entry_artefact_id = conn.execute(
            select(conversation.c.entry_artefact_id).where(conversation.c.id == conversation_id)
        ).scalar_one()
        rows = conn.execute(
            select(chat_turn.c.user_message, chat_turn.c.answer)
            .where(chat_turn.c.conversation_id == conversation_id)
            .where(chat_turn.c.id != turn_id)
            .where(chat_turn.c.status == "completed")
            .order_by(chat_turn.c.turn_index.asc())
        ).all()
    return entry_artefact_id, [(row[0], row[1]) for row in rows if row[1] is not None]


def _cancelled_result(
    engine: Engine,
    *,
    turn_id: uuid.UUID,
    partial_answer: str,
) -> ChatTurnResult:
    """Persist an explicit stop while keeping its unverified streamed prose."""
    payload = {
        "claims": [],
        "citations": [],
        "warning_not_evidence_checked": False,
        "handoff": None,
        "stopped_before_evidence_check": True,
    }
    with engine.begin() as conn:
        conn.execute(
            update(chat_turn)
            .where(chat_turn.c.id == turn_id)
            .where(chat_turn.c.status.in_(("pending", "cancelled")))
            .values(
                answer=partial_answer,
                answer_payload=payload,
                status="cancelled",
                completed_at=_now(),
            )
        )
        row = conn.execute(select(chat_turn).where(chat_turn.c.id == turn_id)).mappings().one()
    return _row_result(row, replayed=False)


def _turn_was_cancelled(engine: Engine, *, turn_id: uuid.UUID) -> bool:
    """Return whether a racing no-live-generator cancel already changed the row."""
    with engine.connect() as conn:
        status = conn.execute(
            select(chat_turn.c.status).where(chat_turn.c.id == turn_id)
        ).scalar_one()
    return bool(status == "cancelled")


def run_chat_turn(
    engine: Engine,
    *,
    task_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_id: str,
    message: str,
    client_turn_id: uuid.UUID,
    chat_backend: ChatBackend,
    embedding_backend: EmbeddingBackend | None = None,
    langfuse_client: Any = None,
    on_progress: Callable[[str], None] | None = None,
    on_delta: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
    reserved_turn_id: uuid.UUID | None = None,
) -> ChatTurnResult:
    """Run a chat turn with a short reservation and terminal commit transaction.

    Args:
        engine: Database engine.
        task_id: Owner-scoped task id.
        conversation_id: Active chat conversation id.
        user_id: Authenticated task owner.
        message: Current user question.
        client_turn_id: Client-minted idempotency key.
        chat_backend: Provider-neutral chat backend seam.
        embedding_backend: Optional query embedding backend for chat retrieval.
        langfuse_client: Optional tracing client.
        on_progress: Optional user-facing tool activity callback.
        on_delta: Optional provider-neutral final-prose callback.
        cancel_event: Explicit stream-cancel signal, if this is a live turn.
        reserved_turn_id: The turn id the caller already reserved for this
            client_turn_id, if any (the streaming route's worker re-entering
            its own reservation) — see ``_phase_one_turn``.

    Returns:
        The completed or replayed durable chat turn.
    """
    if len(message) > CHAT_MESSAGE_MAX:
        raise ValueError(f"chat message exceeds {CHAT_MESSAGE_MAX} characters")
    lock = _turn_lock(conversation_id)
    if not lock.acquire(blocking=False):
        raise ApiConflict("chat_turn_in_progress", "a chat turn is already running")
    try:
        with engine.begin() as conn:
            phase_one = _phase_one_turn(
                conn,
                task_id=task_id,
                conversation_id=conversation_id,
                user_id=user_id,
                message=message,
                client_turn_id=client_turn_id,
                reserved_turn_id=reserved_turn_id,
            )
        if isinstance(phase_one, ChatTurnResult):
            return phase_one
        turn_id = phase_one
        streamed_parts: list[str] = []

        def _check_cancelled(*, check_row: bool = True) -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise ChatTurnCancelled()
            # The row check covers the no-live-generator cancel race; it runs
            # at turn/tool boundaries only — never per streamed delta.
            if check_row and _turn_was_cancelled(engine, turn_id=turn_id):
                raise ChatTurnCancelled()

        def _emit_delta(text: str) -> None:
            # The answer core already consulted the in-process stop signal and
            # dropped empty fragments before calling this; what is left here is
            # the partial this route keeps for a cancelled turn.
            streamed_parts.append(text)
            if on_delta is not None:
                on_delta(text)

        try:
            _check_cancelled()
            scope = resolve_terminal_run_components(engine, task_id=task_id)
            if scope is None:
                raise RuntimeError("completed capability run disappeared before chat execution")
            entry_artefact_id, prior_turns = _chat_inputs(
                engine, conversation_id=conversation_id, turn_id=turn_id
            )
            # The generation half — frame, scoped readers, tool loop, citation
            # floor and citation-source resolution — is the shared answer core
            # A Task Agent turn held at a scoping walk's baseline
            # gate answers the same way, over that walk's pinned scope. What
            # stays here is everything durable: the reservation, the
            # single-flight locks, the eligibility fences, the streamed
            # partial, and the terminal commit below.
            prose, answer = answer_over_scope(
                engine,
                task_id=task_id,
                # Chat sessions key on the conversation, not the task: a
                # conversation can open long after the task ran (ADR 0038).
                trace_session_id=conversation_id,
                scope=scope,
                entry_artefact_id=entry_artefact_id,
                window=prior_turns,
                question=message,
                backends=AnswerBackends(
                    chat=chat_backend,
                    embedding=embedding_backend,
                    langfuse=langfuse_client,
                ),
                trace_run_id=turn_id,
                conversation_id=conversation_id,
                on_delta=_emit_delta,
                on_progress=on_progress,
                check_cancelled=_check_cancelled,
            )
            payload = answer.as_payload()
            with engine.begin() as conn:
                completed = conn.execute(
                    update(chat_turn)
                    .where(chat_turn.c.id == turn_id)
                    .where(chat_turn.c.status == "pending")
                    .values(
                        answer=prose,
                        answer_payload=payload,
                        capability_run_id=scope.capability_run_id,
                        status="completed",
                        completed_at=_now(),
                    )
                )
                if completed.rowcount != 1:
                    row = (
                        conn.execute(select(chat_turn).where(chat_turn.c.id == turn_id))
                        .mappings()
                        .one()
                    )
                    if row["status"] == "cancelled":
                        # A durable cross-process cancel landed after our last
                        # in-process check but before this commit. Its partial
                        # is already persisted (the cancel path wrote it) — the
                        # terminal state stays cancelled, never overwritten to
                        # completed (security review).
                        return _row_result(row, replayed=False)
                    raise RuntimeError("chat turn was not open at terminal commit")
                row = (
                    conn.execute(select(chat_turn).where(chat_turn.c.id == turn_id))
                    .mappings()
                    .one()
                )
            return _row_result(row, replayed=False)
        except ChatTurnCancelled:
            return _cancelled_result(
                engine, turn_id=turn_id, partial_answer="".join(streamed_parts)
            )
        except Exception:
            log.exception(
                "chat_turn_failed", task_id=str(task_id), conversation_id=str(conversation_id)
            )
            with engine.begin() as conn:
                # Narrowed to "pending" only (security review): a
                # late failure must not overwrite a durable cancel that landed
                # first; an already-failed row leaves this a no-op.
                conn.execute(
                    update(chat_turn)
                    .where(chat_turn.c.id == turn_id)
                    .where(chat_turn.c.status == "pending")
                    .values(status="failed", completed_at=_now())
                )
            raise
    finally:
        lock.release()
