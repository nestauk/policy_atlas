"""Safe PostHog capture helpers for product events.

Free text (a note, a description, the research question) never goes to
PostHog: an event carries closed fields only. The guide is ``docs/posthog.md``.
"""

from __future__ import annotations

import uuid
from typing import Any

import structlog
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.engine import Engine

from policy_atlas.core.posthog_ai import configured_client
from policy_atlas.core.schema import task

log = structlog.get_logger()

#: The run statuses that end a run, and the event for each. An aborted or
#: interrupted run is neither completed nor failed and has no event.
RUN_FINISHED_EVENTS = {
    "succeeded": "run_completed",
    "degraded": "run_completed",
    "failed": "run_failed",
}


def capture_event(
    request: Request, event: str, *, properties: dict[str, Any] | None = None
) -> None:
    """Queue a request-context event without affecting the API response.

    Args:
        request: The request, whose app holds the PostHog client.
        event: The event name.
        properties: The event's properties, if any.
    """
    posthog_client = getattr(request.app.state, "posthog", None)
    if posthog_client is None:
        return
    try:
        posthog_client.capture(event, properties=properties)
    except Exception:
        log.warning("posthog.capture_failed", event_name=event)


def capture_run_finished(engine: Engine, *, task_id: uuid.UUID, status: str) -> None:
    """Send ``run_completed`` or ``run_failed`` for the owner of a task. Never raises.

    A run ends outside a request, so the event names the person itself.

    Args:
        engine: The process engine, to read the task's owner.
        task_id: The task whose run ended.
        status: The run's terminal status. A status with no event in
            :data:`RUN_FINISHED_EVENTS` sends nothing.
    """
    event = RUN_FINISHED_EVENTS.get(status)
    posthog_client = configured_client()
    if posthog_client is None or event is None:
        return
    try:
        with engine.connect() as conn:
            owner = conn.execute(
                select(task.c.owner_user_id).where(task.c.task_id == task_id)
            ).scalar_one_or_none()
        # A task that the CLI made has no person to attribute the event to.
        if owner is not None:
            posthog_client.capture(
                event,
                distinct_id=owner,
                properties={"task_id": str(task_id), "status": status},
            )
    except Exception:  # noqa: BLE001 - analytics must not fail a run
        log.warning("posthog.capture_failed", event_name=event)
