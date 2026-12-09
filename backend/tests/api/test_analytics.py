"""The in-app feedback events that go to PostHog.

No test sends anything: a recorder stands in for the PostHog client.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from policy_atlas.api import analytics
from policy_atlas.api.analytics import capture_run_finished
from policy_atlas.core.schema import task
from tests.api.resource_support import api_client, create_task
from tests.api.test_feedback import _problem
from tests.helpers import delete_task_data, now

Headers = dict[str, str]
FREE_TEXT = "Free text that must stay out of PostHog."


class _Recorder:
    """Keeps each captured event in place of the PostHog client."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    def capture(self, event: str, **kwargs: Any) -> None:
        self.sent.append({"event": event, **kwargs})

    def identify_context(self, distinct_id: str) -> None:
        pass


@contextmanager
def analytics_client(
    tmp_path: Path, *elements: str
) -> Iterator[tuple[TestClient, Headers, list[dict[str, Any]]]]:
    """Yield a client with the named elements on and a PostHog client that records."""
    recorder = _Recorder()
    with api_client(tmp_path, feedback_elements=frozenset(elements)) as (client, owner, _other):
        client.app.state.posthog = recorder  # type: ignore[attr-defined]
        yield client, owner, recorder.sent


def test_feedback_submitted_has_the_kind_and_the_surface_and_no_free_text(
    tmp_path: Path, engine: Engine
) -> None:
    """The one feedback event in PostHog. The description stays in Postgres."""
    del engine
    with analytics_client(tmp_path, "problem_report") as (client, owner, sent):
        response = client.post(
            "/api/v1/feedback",
            headers=owner,
            json=_problem(description=FREE_TEXT, query_text=FREE_TEXT),
        )

        assert response.status_code == 201, response.text
        assert sent == [
            {
                "event": "feedback_submitted",
                "properties": {"kind": "problem_report", "surface": "app_header"},
            }
        ]


def test_onboarding_events_and_the_person_properties(tmp_path: Path, engine: Engine) -> None:
    """Skip once, complete once, then an edit only updates the person properties."""
    del engine
    answers = {"department": FREE_TEXT, "role": FREE_TEXT, "jobs": ["j2"]}
    person = {"jobs": ["j2"], "source": None}
    with analytics_client(tmp_path, "onboarding") as (client, owner, sent):
        client.post("/api/v1/me/profile/skip", headers=owner)
        client.post("/api/v1/me/profile/skip", headers=owner)
        client.put("/api/v1/me/profile", headers=owner, json=answers)
        client.put("/api/v1/me/profile", headers=owner, json={**answers, "jobs": ["j5", "j2"]})

        assert [event["event"] for event in sent] == [
            "onboarding_skipped",
            "onboarding_completed",
            "$set",
        ]
        assert sent[1]["properties"] == {"source": None, "$set": person}
        assert sent[2]["properties"] == {"$set": {**person, "jobs": ["j5", "j2"]}}
        # The typed workplace and role are free text.
        assert FREE_TEXT not in str(sent)


@pytest.mark.parametrize(
    ("status", "event"),
    [
        ("succeeded", "run_completed"),
        ("degraded", "run_completed"),
        ("failed", "run_failed"),
        ("aborted", None),
        ("interrupted", None),
    ],
)
def test_a_finished_run_is_an_event_for_the_owner_of_the_task(
    tmp_path: Path,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    event: str | None,
) -> None:
    """Completed or failed for the task's owner; an abort is neither."""
    recorder = _Recorder()
    with api_client(tmp_path) as (client, owner, _other):
        task_id = uuid.UUID(create_task(client, owner))

        # PostHog not configured: nothing happens.
        capture_run_finished(engine, task_id=task_id, status=status)
        monkeypatch.setattr(analytics, "configured_client", lambda: recorder)
        capture_run_finished(engine, task_id=task_id, status=status)

    assert [sent_event["event"] for sent_event in recorder.sent] == ([event] if event else [])
    for sent_event in recorder.sent:
        assert sent_event["distinct_id"].startswith("owner-")
        assert sent_event["properties"] == {"task_id": str(task_id), "status": status}


def test_a_run_of_a_task_with_no_owner_sends_nothing(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A task that the CLI made has no person to attribute the event to."""
    recorder = _Recorder()
    monkeypatch.setattr(analytics, "configured_client", lambda: recorder)
    task_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            task.insert().values(
                task_id=task_id,
                created_at=now(),
                name="CLI task",
                status="active",
                updated_at=now(),
            )
        )
    try:
        capture_run_finished(engine, task_id=task_id, status="succeeded")
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)

    assert recorder.sent == []
