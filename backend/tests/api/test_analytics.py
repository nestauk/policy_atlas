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
from policy_atlas.core import events
from policy_atlas.core.schema import task
from tests.api.resource_support import api_client
from tests.api.test_feedback import _problem
from tests.helpers import delete_task_data, now, seed_walk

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


def _owned_task(engine: Engine, owner: str | None) -> uuid.UUID:
    """Insert a task with ``owner`` (``None``: a task the CLI made)."""
    task_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            task.insert().values(
                task_id=task_id,
                created_at=now(),
                name="Task",
                status="active",
                updated_at=now(),
                owner_user_id=owner,
            )
        )
    return task_id


def _end_run(engine: Engine, task_id: uuid.UUID, walk_id: uuid.UUID, *, commit: bool) -> None:
    """Append the run's end event, then commit or roll back."""
    with engine.connect() as conn:
        conn.begin()
        events.append(
            conn,
            task_id=task_id,
            run_id=None,
            event_type="run.finished",
            payload={"capability_run_id": str(walk_id)},
        )
        if commit:
            conn.commit()
        else:
            conn.rollback()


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
def test_a_run_end_is_one_event_for_the_owner_of_the_task_once_it_commits(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, status: str, event: str | None
) -> None:
    """Completed or failed for the task's owner, only when the end commits; an abort is neither.

    With no analytics client configured, a run end sends nothing and still commits.
    """
    recorder = _Recorder()
    task_id = _owned_task(engine, "owner-1")
    try:
        with engine.begin() as conn:
            unsent = seed_walk(conn, task_id, capability="evidence_search", status=status).walk_id
            walk_id = seed_walk(conn, task_id, capability="evidence_search", status=status).walk_id
        monkeypatch.setattr(analytics, "configured_client", lambda: None)
        _end_run(engine, task_id, unsent, commit=True)
        monkeypatch.setattr(analytics, "configured_client", lambda: recorder)
        _end_run(engine, task_id, walk_id, commit=False)
        assert recorder.sent == []
        _end_run(engine, task_id, walk_id, commit=True)
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)

    assert recorder.sent == (
        [
            {
                "event": event,
                "distinct_id": "owner-1",
                "properties": {"task_id": str(task_id), "status": status},
            }
        ]
        if event
        else []
    )


@pytest.mark.parametrize(
    ("owner", "purpose", "parent"),
    [(None, None, False), ("owner-1", "targeted", False), ("owner-1", None, True)],
    ids=["task-with-no-owner", "option-search-with-no-parent", "child-walk"],
)
def test_a_run_the_user_did_not_start_sends_nothing(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    owner: str | None,
    purpose: str | None,
    parent: bool,
) -> None:
    """A CLI task, the chat verb's option search and a child walk end with no event."""
    recorder = _Recorder()
    monkeypatch.setattr(analytics, "configured_client", lambda: recorder)
    task_id = _owned_task(engine, owner)
    try:
        with engine.begin() as conn:
            parent_id = seed_walk(conn, task_id, status="running").walk_id if parent else None
            walk_id = seed_walk(conn, task_id, purpose=purpose, parent=parent_id).walk_id
        _end_run(engine, task_id, walk_id, commit=True)
    finally:
        with engine.begin() as conn:
            delete_task_data(conn, task_id)

    assert recorder.sent == []
