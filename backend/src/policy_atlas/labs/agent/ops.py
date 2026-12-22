"""Policy Agent operations: start a chat, send it a message.

A chat is a Labs object of kind ``chat``. Each message is a ``message`` object whose
parent is the chat, with ``payload = {"role": "user" | "assistant" | "tool", "text", …}``
(a New-page chat also holds ``"event"`` messages: a task it started has started or finished).
Sending a message stores it and starts a background ``run`` (parent: the chat) in
which the agent answers (``loop.py``). One turn at a time per chat.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from concurrent.futures import Executor
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import labs_object
from policy_atlas.labs import store
from policy_atlas.labs.agent import loop
from policy_atlas.labs.operations import (
    OpContext,
    jsonable,
    operation,
    start_run,
    start_run_on,
)
from policy_atlas.labs.store import LabsError


class ChatCreateIn(BaseModel):
    """An optional title; the first message names an untitled chat."""

    title: str | None = Field(default=None, max_length=200)


class SendIn(BaseModel):
    """The person's message to one chat."""

    chat_id: str
    text: str = Field(min_length=1, max_length=8000)


@operation(
    "agent.chat_create",
    "Start a new Policy Agent chat on this task.",
    ChatCreateIn,
    "write",
    person_only=True,
)
def _chat_create(ctx: OpContext, data: ChatCreateIn) -> dict[str, Any]:
    chat = store.create(
        ctx.conn, task_id=ctx.task_id, kind="chat", user_id=ctx.user_id, title=data.title
    )
    return {"object": chat}


EditsMode = Literal["accept", "auto"]


class EditsIn(BaseModel):
    """How the agent's changes land in one chat."""

    chat_id: str
    edits: EditsMode


@operation(
    "agent.set_edits",
    'Choose how the agent\'s changes land in one chat: "accept" (each change is a proposal '
    'the person accepts or dismisses) or "auto" (changes apply at once).',
    EditsIn,
    "write",
    person_only=True,
)
def _set_edits(ctx: OpContext, data: EditsIn) -> dict[str, Any]:
    chat = store.get(ctx.conn, ctx.task_id, data.chat_id)
    if chat["kind"] != "chat":
        raise LabsError(404, "labs_not_found", f"No chat {data.chat_id!r} on this task.")
    updated = store.update_object(
        ctx.conn,
        ctx.task_id,
        chat["id"],
        user_id=ctx.user_id,
        payload={**chat["payload"], "edits": data.edits},
    )
    return {"object": updated}


@operation(
    "agent.send",
    "Send the Policy Agent a message; it answers in a background run.",
    SendIn,
    "start",
    person_only=True,
)
def _send(ctx: OpContext, data: SendIn) -> dict[str, Any]:
    # The row lock makes two sends on one chat queue here, so only one turn starts.
    chat = (
        ctx.conn.execute(
            select(labs_object)
            .where(labs_object.c.task_id == ctx.task_id, labs_object.c.id == data.chat_id)
            .with_for_update()
        )
        .mappings()
        .one_or_none()
    )
    if chat is None or chat["kind"] != "chat":
        raise LabsError(404, "labs_not_found", f"No chat {data.chat_id!r} on this task.")
    recent = datetime.now(UTC) - timedelta(hours=1)  # same cut-off as start_run's cap
    running = store.list_objects(
        ctx.conn, ctx.task_id, "run", status="running", parent_id=chat["id"]
    )
    if any(run["updated_at"] > recent for run in running):
        raise LabsError(
            409, "labs_refused", "The agent is still answering in this chat; wait for it."
        )
    text = data.text.replace("\x00", "")
    if chat["title"] is None:
        store.update_object(ctx.conn, ctx.task_id, chat["id"], user_id=ctx.user_id, title=text[:80])
    message = store.create(
        ctx.conn,
        task_id=ctx.task_id,
        kind="message",
        user_id=ctx.user_id,
        parent_id=chat["id"],
        title=text[:80],
        payload={"role": "user", "text": text},
    )
    executor, settings, task_id, user_id = ctx.executor, ctx.settings, ctx.task_id, ctx.user_id
    run = start_run(
        ctx,
        "Policy Agent turn",
        lambda engine: loop.answer(
            engine,
            executor=executor,
            settings=settings,
            task_id=task_id,
            user_id=user_id,
            chat_id=chat["id"],
        ),
        parent_id=chat["id"],
    )
    return {"message": message, "run": run}


# --- chats on the New page: no task, the person's own -----------------------------------


def _own_chat(
    conn: Connection, user_id: str, chat_id: str, *, lock: bool = False
) -> dict[str, Any]:
    query = select(labs_object).where(
        labs_object.c.task_id.is_(None),
        labs_object.c.id == chat_id,
        labs_object.c.kind == "chat",
        labs_object.c.created_by_user_id == user_id,
    )
    row = conn.execute(query.with_for_update() if lock else query).mappings().one_or_none()
    if row is None:
        raise LabsError(404, "labs_not_found", f"No chat {chat_id!r}.")
    return dict(row)


def home_chats(engine: Engine, user_id: str) -> list[dict[str, Any]]:
    """The person's chats from the New page, newest first.

    Args:
        engine: Database engine.
        user_id: The person.

    Returns:
        Chat rows.
    """
    with engine.connect() as conn:
        rows = conn.execute(
            select(labs_object)
            .where(
                labs_object.c.task_id.is_(None),
                labs_object.c.kind == "chat",
                labs_object.c.created_by_user_id == user_id,
            )
            .order_by(labs_object.c.updated_at.desc())
            .limit(50)
        )
        return [dict(row) for row in rows.mappings()]


def home_chat(engine: Engine, user_id: str, chat_id: str) -> dict[str, Any]:
    """One of the person's New-page chats with its messages (oldest first) and runs.

    Raises:
        LabsError: 404 when the person has no such chat.
    """
    with engine.connect() as conn:
        chat = _own_chat(conn, user_id, chat_id)
    loop.note_task_events(engine, user_id, chat_id)  # what its tasks did since the last read
    with engine.connect() as conn:
        children = store.list_objects(conn, None, parent_id=chat_id)
    children.reverse()
    return {
        "chat": chat,
        "messages": [row for row in children if row["kind"] == "message"],
        "runs": [row for row in children if row["kind"] == "run"],
    }


def home_set_edits(engine: Engine, user_id: str, chat_id: str, edits: EditsMode) -> dict[str, Any]:
    """Set how the agent's changes land in one of the person's New-page chats.

    Raises:
        LabsError: 404 when the person has no such chat.
    """
    with engine.begin() as conn:
        chat = _own_chat(conn, user_id, chat_id, lock=True)
        updated = store.update_object(
            conn, None, chat["id"], user_id=user_id, payload={**chat["payload"], "edits": edits}
        )
    out: dict[str, Any] = jsonable(updated)
    return out


def home_send(
    *,
    engine: Engine,
    executor: Executor,
    settings: Settings,
    user_id: str,
    chat_id: str | None,
    text: str,
    viewing_task_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Send a message to a New-page chat (a new chat when ``chat_id`` is None).

    Args:
        engine: Database engine.
        executor: Background pool for the agent's turn.
        settings: Application settings.
        user_id: The person.
        chat_id: The chat, or ``None`` to start one.
        text: The message.
        viewing_task_id: The task whose page the person has open, if any; kept on
            the message so the agent knows what "this" refers to.

    Returns:
        ``{"chat", "message", "run"}``.

    Raises:
        LabsError: 404 for someone else's chat; 409 while the agent still answers
            or at the per-person run cap.
    """
    text = text.replace("\x00", "")
    after: list[Callable[[], None]] = []
    with engine.begin() as conn:
        if chat_id is None:
            chat = store.create(conn, task_id=None, kind="chat", user_id=user_id, title=text[:80])
        else:
            chat = _own_chat(conn, user_id, chat_id, lock=True)
            recent = datetime.now(UTC) - timedelta(hours=1)
            running = store.list_objects(conn, None, "run", status="running", parent_id=chat["id"])
            if any(run["updated_at"] > recent for run in running):
                raise LabsError(
                    409, "labs_refused", "The agent is still answering in this chat; wait for it."
                )
        message = store.create(
            conn,
            task_id=None,
            kind="message",
            user_id=user_id,
            parent_id=chat["id"],
            title=text[:80],
            payload={
                "role": "user",
                "text": text,
                **({"viewing_task_id": str(viewing_task_id)} if viewing_task_id else {}),
            },
        )
        run = start_run_on(
            conn,
            engine=engine,
            executor=executor,
            after_commit=after,
            task_id=None,
            user_id=user_id,
            agent=None,
            label="Policy Agent turn",
            work=lambda engine_: loop.answer(
                engine_,
                executor=executor,
                settings=settings,
                task_id=None,
                user_id=user_id,
                chat_id=chat["id"],
            ),
            parent_id=chat["id"],
        )
    for job in after:
        job()
    out: dict[str, Any] = jsonable({"chat": chat, "message": message, "run": run})
    return out
