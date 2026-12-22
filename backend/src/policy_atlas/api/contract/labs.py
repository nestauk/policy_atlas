"""Labs contract: generic shapes, so a new Labs operation needs no change here.

Routes live under ``/api/v1/tasks/{task_id}/labs`` and answer 404 unless the
server has Labs switched on. An operation's input and result are plain JSON
objects; ``GET /operations`` gives each operation's input as a JSON Schema.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel


class LabsOperationOut(BaseModel):
    """One Labs operation.

    Args:
        name: Dotted name, e.g. ``vfm.update``.
        summary: What it does, in one line.
        effect: ``read`` and ``comment`` need read access to the task; ``write``
            and ``start`` need the owner. An agent's ``write`` becomes a proposal.
        person_only: Whether an agent is refused.
        input_schema: The input, as a JSON Schema.
    """

    name: str
    summary: str
    effect: Literal["read", "comment", "write", "start"]
    person_only: bool
    input_schema: dict[str, Any]


class LabsObjectOut(BaseModel):
    """One Labs object (a value model, run, proposal, comment…).

    Args:
        id: Short id prefixed by the kind's initials.
        task_id: The task it belongs to; none for a chat from the New page.
        kind: What it is.
        parent_id: The object it hangs off, if any.
        status: E.g. ``running``, ``succeeded``, ``pending``, ``accepted``.
        title: A short label.
        payload: The content; its shape depends on ``kind``.
        created_by_user_id: The person, or the person an agent acted for.
        created_by_agent: The agent that made it, or ``None`` for a person.
        depends_on: What it was built from (``kind``, ``id``, ``revision``).
        stale: Whether something it depends on has changed since.
        revision: Edit counter; send it back to change the object.
        created_at: When it was made.
        updated_at: When it last changed.
    """

    id: str
    task_id: uuid.UUID | None
    kind: str
    parent_id: str | None = None
    status: str | None = None
    title: str | None = None
    payload: dict[str, Any]
    created_by_user_id: str
    created_by_agent: str | None = None
    depends_on: list[dict[str, Any]]
    stale: bool
    revision: int
    created_at: datetime
    updated_at: datetime
