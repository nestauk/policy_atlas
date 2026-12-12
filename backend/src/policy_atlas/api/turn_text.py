"""The Task Agent's reply while it is written, for the person who made the turn.

The text so far is kept on the turn's own transcript row (``reply``) while the
row is ``pending``, written at most every :data:`WRITE_EVERY_S` seconds, with a
notice that carries ids only (the task, the caller, the turn). Every API process
hears the notice; the streams of that caller on that task read the row and send
an ``agent_turn.delta`` frame with the text so far and the label of what the
Task Agent is doing (such as "Drafting the plan"). The label is written first,
with empty text, as the planner starts, so the person sees it before any reply.
A stream that connects late reads it too. Nobody else sees the text before the
turn ends: the stream reads only rows whose caller is its own user, and the
transcript read hides the reply of a pending row.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.sql.elements import ColumnElement

from policy_atlas.api.stage_vocabulary import STEP_VERBS
from policy_atlas.core import events
from policy_atlas.core.schema import task, task_agent_transcript
from policy_atlas.runtime.capability_registry import spec_for

log = structlog.get_logger()

#: The shortest time between two writes of the text so far.
WRITE_EVERY_S = 0.25


class LiveReply:
    """Collects a reply's pieces and writes the text so far to the pending row.

    Args:
        engine: Database engine.
        task_id: The task.
        transcript_id: The turn's transcript row.
        caller: The user id that made the turn.
        client_turn_id: The turn's id in the browser.
        clock: A monotonic clock, in seconds.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        task_id: uuid.UUID,
        transcript_id: uuid.UUID,
        caller: str,
        client_turn_id: uuid.UUID,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._engine = engine
        self._task_id = task_id
        self._transcript_id = transcript_id
        self._notice = json.dumps(
            {"task_id": str(task_id), "user_id": caller, "turn": str(client_turn_id)}
        )
        self._clock = clock
        self._text = ""
        self._written_at: float | None = None

    def start(self) -> None:
        """Mark the reply begun with no text yet, so the streams show its label at once."""
        self._write()

    def __call__(self, piece: str) -> None:
        """Add one piece of the reply; write the text so far if enough time has passed."""
        self._text += piece
        now = self._clock()
        if self._written_at is None or now - self._written_at >= WRITE_EVERY_S:
            self._written_at = now
            self._write()

    def _write(self) -> None:
        try:
            with self._engine.begin() as conn:
                written = conn.execute(
                    update(task_agent_transcript)
                    .where(task_agent_transcript.c.id == self._transcript_id)
                    .where(task_agent_transcript.c.status == "pending")
                    .values(reply=self._text)
                ).rowcount
                if written and events.notify_on():
                    conn.execute(select(func.pg_notify(events.NOTIFY_CHANNEL, self._notice)))
        except Exception as exc:  # noqa: BLE001 - live text is a courtesy; the turn goes on
            log.warning(
                "task_agent.live_text_failed",
                task_id=str(self._task_id),
                error=type(exc).__name__,
            )


def label_for(capability: str) -> str | None:
    """What the Task Agent of a capability is doing while its reply is written.

    Args:
        capability: The task's capability.

    Returns:
        The user-facing activity line, such as "Drafting the plan".
    """
    return STEP_VERBS.get(spec_for(capability).task_agent.step)


def texts_for(
    conn: Connection, *, task_id: uuid.UUID, user_id: str, guard: ColumnElement[bool]
) -> dict[uuid.UUID, tuple[str, str | None]]:
    """The text so far, and its label, of the caller's own pending turns on a task.

    Args:
        conn: Open connection.
        task_id: The task streamed.
        user_id: The stream's user; only their own turns are read.
        guard: The stream's access predicate, decided in the same statement.

    Returns:
        Each pending turn's text so far and its label, by its client turn id.
    """
    rows = conn.execute(
        select(
            task_agent_transcript.c.client_turn_id,
            task_agent_transcript.c.reply,
            task.c.capability,
        )
        .join(task, task.c.task_id == task_agent_transcript.c.task_id)
        .where(task_agent_transcript.c.task_id == task_id)
        .where(task_agent_transcript.c.caller == user_id)
        .where(task_agent_transcript.c.status == "pending")
        .where(task_agent_transcript.c.reply.is_not(None))
        .where(guard)
    ).all()
    return {row.client_turn_id: (row.reply, label_for(row.capability)) for row in rows}
