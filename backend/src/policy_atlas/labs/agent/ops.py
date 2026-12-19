"""Policy Agent operations: start a chat, send it a message.

A chat is a Labs object of kind ``chat``. Each message is a ``message`` object whose
parent is the chat, with ``payload = {"role": "user" | "assistant" | "tool", "text", …}``.
Sending a message stores it and starts a background ``run`` (parent: the chat) in
which the agent answers (``loop.py``). One turn at a time per chat.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select

from policy_atlas.core.schema import labs_object
from policy_atlas.labs import store
from policy_atlas.labs.agent import loop
from policy_atlas.labs.operations import OpContext, operation, start_run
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
