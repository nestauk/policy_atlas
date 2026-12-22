"""Comment threads and the activity timeline for Labs.

A thread starts with the built-in ``add_comment`` (a ``comment`` object whose
parent is the commented object). Its ``anchor`` follows the W3C Web Annotation
idea: ``{"target_id", "selector": {"type": "TextQuote", "exact", "prefix",
"suffix"}}`` for a quote inside text, or ``{"type": "Path", "path"}`` for a field.
A reply is a ``comment`` whose parent is the thread's first comment; resolving
sets that first comment's status to ``resolved``. Anyone who can read the task
can comment, reply, resolve and reopen.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select

from policy_atlas.core.schema import event_log
from policy_atlas.labs import store
from policy_atlas.labs.operations import OpContext, operation
from policy_atlas.labs.store import LabsError

#: The most activity rows one call returns.
ACTIVITY_LIMIT = 200


class ReplyIn(BaseModel):
    """A reply to a thread."""

    comment_id: str
    text: str = Field(min_length=1, max_length=10000)


class CommentIdIn(BaseModel):
    """A thread, named by any of its comments."""

    comment_id: str


class ListIn(BaseModel):
    """Threads on one object, or on every object of the task when left out."""

    target_id: str | None = None


class ActivityIn(BaseModel):
    """Only activity after this moment, when given."""

    since: datetime | None = None


def _thread_root(ctx: OpContext, comment_id: str) -> dict[str, Any]:
    row = store.get(ctx.conn, ctx.task_id, comment_id)
    if row["kind"] != "comment":
        raise LabsError(422, "labs_invalid", f"{comment_id} is not a comment.")
    if row["parent_id"] is not None:
        parent = store.get(ctx.conn, ctx.task_id, row["parent_id"])
        if parent["kind"] == "comment":
            return parent
    return row


@operation("comment.reply", "Reply to a comment thread.", ReplyIn, "comment")
def reply(ctx: OpContext, data: ReplyIn) -> dict[str, Any]:
    root = _thread_root(ctx, data.comment_id)
    comment = store.create(
        ctx.conn,
        task_id=ctx.task_id,
        kind="comment",
        user_id=ctx.user_id,
        agent=ctx.agent,
        parent_id=root["id"],
        title=data.text[:80],
        payload={"text": data.text},
    )
    return {"object": comment}


def _set_status(ctx: OpContext, comment_id: str, status: str | None, verb: str) -> dict[str, Any]:
    root = _thread_root(ctx, comment_id)
    return {
        "object": store.update_object(
            ctx.conn,
            ctx.task_id,
            root["id"],
            user_id=ctx.user_id,
            agent=ctx.agent,
            verb=verb,
            expected_revision=root["revision"],
            status=status,
        )
    }


@operation("comment.resolve", "Mark a comment thread resolved.", CommentIdIn, "comment")
def resolve(ctx: OpContext, data: CommentIdIn) -> dict[str, Any]:
    return _set_status(ctx, data.comment_id, "resolved", "resolved")


@operation("comment.reopen", "Reopen a resolved comment thread.", CommentIdIn, "comment")
def reopen(ctx: OpContext, data: CommentIdIn) -> dict[str, Any]:
    return _set_status(ctx, data.comment_id, None, "reopened")


@operation(
    "comment.list",
    "List comment threads with their replies, on one object or on the whole task.",
    ListIn,
    "read",
)
def list_threads(ctx: OpContext, data: ListIn) -> dict[str, Any]:
    comments = store.list_objects(ctx.conn, ctx.task_id, "comment")  # newest first
    ids = {c["id"] for c in comments}
    roots = [c for c in comments if c["parent_id"] not in ids]
    if data.target_id is not None:
        roots = [c for c in roots if c["parent_id"] == data.target_id]
    replies: dict[str, list[dict[str, Any]]] = {}
    for c in reversed(comments):  # oldest first inside a thread
        if c["parent_id"] in ids:
            replies.setdefault(c["parent_id"], []).append(c)
    return {"threads": [{**root, "replies": replies.get(root["id"], [])} for root in roots]}


@operation(
    "activity.list",
    "List this task's Labs activity, newest first, saying whether a person or an agent acted.",
    ActivityIn,
    "read",
)
def activity(ctx: OpContext, data: ActivityIn) -> dict[str, Any]:
    query = select(event_log.c.event_type, event_log.c.occurred_at, event_log.c.payload).where(
        event_log.c.task_id == ctx.task_id, event_log.c.event_type.startswith("labs.")
    )
    if data.since is not None:
        query = query.where(event_log.c.occurred_at > data.since)
    rows = ctx.conn.execute(query.order_by(event_log.c.sequence.desc()).limit(ACTIVITY_LIMIT))
    items = []
    for event_type, occurred_at, payload in rows:
        actor = payload.get("actor") or {}
        _, kind, verb = event_type.split(".", 2)
        items.append(
            {
                "kind": kind,
                "verb": verb,
                "at": occurred_at,
                "object_id": payload.get("object_id"),
                "title": payload.get("title"),
                "actor": {
                    "type": "agent" if actor.get("agent") else "person",
                    "user_id": actor.get("user_id"),
                    "agent": actor.get("agent"),
                },
            }
        )
    return {"activity": items}
