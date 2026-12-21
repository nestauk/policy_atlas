"""The Task Agent turn: answered 202, its text and its end sent on the task's stream."""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine

from policy_atlas.api.deps import get_task_agent_backend
from policy_atlas.api.routers import task_agent as task_agent_router
from policy_atlas.core.schema import task_agent_transcript
from policy_atlas.runtime.capability_registry import TaskAgentProfile
from policy_atlas.runtime.task_agent import StubTaskAgentBackend, TaskAgentTurnWire
from tests.api.org_support import make_org, make_task, ops_enrol, seeded
from tests.api.resource_support import api_client, create_task, post_turn
from tests.api.test_sse import _api_session, _caught_up, _cleanup

_FIRST_MESSAGE = "How can cities reduce heat risk?"


def _url(task_id: str) -> str:
    return f"/api/v1/tasks/{task_id}/task-agent-turns"


def _body(message: str = _FIRST_MESSAGE, client_turn_id: str | None = None) -> dict[str, str]:
    return {"message": message, "client_turn_id": client_turn_id or str(uuid.uuid4())}


class PiecewiseTaskAgent(StubTaskAgentBackend):
    """The stub turn, its reply sent as several deltas."""

    def turn(
        self,
        profile: TaskAgentProfile,
        turns: list[dict[str, str]],
        previous_draft: dict[str, object] | None,
        *,
        inputs: Any = None,
        session_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> TaskAgentTurnWire:
        turn = super().turn(profile, turns, previous_draft)
        if on_delta is not None:
            for start in range(0, len(turn.reply), 7):
                on_delta(turn.reply[start : start + 7])
        return turn


class FailingTaskAgent(StubTaskAgentBackend):
    """A planner that fails after its first piece of reply."""

    def turn(self, *args: Any, on_delta: Callable[[str], None] | None = None, **kwargs: Any) -> Any:
        if on_delta is not None:
            on_delta("Half a")
        raise RuntimeError("provider failed mid-reply")


class GatedTaskAgent(StubTaskAgentBackend):
    """Sends one delta, then waits for the test before finishing the turn."""

    def __init__(self) -> None:
        self.release = threading.Event()
        #: The whole reply of the last turn.
        self.reply = ""

    def turn(
        self,
        profile: TaskAgentProfile,
        turns: list[dict[str, str]],
        previous_draft: dict[str, object] | None,
        *,
        inputs: Any = None,
        session_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> TaskAgentTurnWire:
        turn = super().turn(profile, turns, previous_draft)
        self.reply = turn.reply
        if on_delta is not None:
            on_delta(turn.reply[:5])
        assert self.release.wait(timeout=10), "the test never released the planner"
        if on_delta is not None:
            on_delta(turn.reply[5:])
        return turn


def _row(engine: Engine, task_id: str) -> Any:
    with engine.connect() as conn:
        return (
            conn.execute(
                select(task_agent_transcript).where(
                    task_agent_transcript.c.task_id == uuid.UUID(task_id)
                )
            )
            .mappings()
            .one()
        )


def test_a_turn_answers_202_before_the_planner_and_its_end_is_one_completed_frame(
    engine: Engine, tmp_path: Path
) -> None:
    """202 while the planner is held; the caller sees the text so far, then the turn."""
    agent = GatedTaskAgent()

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(
                tmp_path, overrides={get_task_agent_backend: lambda: agent}
            ) as api:
                created = await api.client.post(
                    "/api/v1/tasks",
                    headers=api.owner_headers,
                    json={"name": "T", "question": "What works?"},
                )
                task_id = uuid.UUID(created.json()["task_id"])
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                body = _body()
                accepted = await api.client.post(
                    _url(str(task_id)), headers=api.owner_headers, json=body
                )
                assert accepted.status_code == 202, accepted.text
                assert accepted.json()["client_turn_id"] == body["client_turn_id"]
                # The first frame carries the label alone; wait for the reply's text.
                items = await stream.collect_until(
                    lambda item: item.event == "agent_turn.delta"
                    and bool(item.data and item.data["text"])
                )
                assert items[-1].sequence is None and items[-1].data is not None
                so_far = items[-1].data["text"]
                listed = await api.client.get(_url(str(task_id)), headers=api.owner_headers)
                assert listed.json()["data"][0]["reply"] is None
                agent.release.set()
                items = await stream.collect_until(
                    lambda item: item.event == "agent_turn.completed"
                )
                await stream.aclose()
                ended = items[-1].data
                assert ended is not None
                assert ended["client_turn_id"] == body["client_turn_id"]
                assert ended["turn_index"] == 0
                # The text so far is the reply's start; the end carries the whole reply.
                assert so_far == agent.reply[:5]
                assert ended["turn"]["reply"] == agent.reply
                # N10: the planner's clarifying question reaches the client beside its chips.
                assert ended["turn"]["question"] == (
                    "What decision should this evidence review inform?"
                )
                stored = await api.client.get(_url(str(task_id)), headers=api.owner_headers)
                [turn] = stored.json()["data"]
                assert (turn["status"], turn["reply"]) == ("completed", agent.reply)
                assert len(turn["suggestions"]) == 3
        finally:
            agent.release.set()
            _cleanup(engine, task_id)

    asyncio.run(exercise())


def test_a_replay_of_a_settled_turn_ends_with_the_stored_turn(
    engine: Engine, tmp_path: Path
) -> None:
    with api_client(tmp_path, {get_task_agent_backend: PiecewiseTaskAgent}) as (
        client,
        owner,
        _,
    ):
        task_id = create_task(client, owner)
        body = _body()
        first = post_turn(client, _url(task_id), headers=owner, json=body)
        replay = post_turn(client, _url(task_id), headers=owner, json=body)

    assert first.status_code == replay.status_code == 202
    assert first.completed and replay.completed
    assert replay.json() == first.json()


def test_the_completed_frame_does_not_wait_for_the_task_title(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Task 058 review: the title is written on its own thread, after the turn."""
    release = threading.Event()
    calls: list[tuple[uuid.UUID, bool]] = []
    done = threading.Event()

    def _gated_title(_engine: Any, _titles: Any, *, task_id: uuid.UUID, question: Any) -> None:
        # Held until the test has read the stream's completed line; a title
        # written inside the stream worker would hold that line back instead.
        calls.append((task_id, release.wait(timeout=5)))
        done.set()

    monkeypatch.setattr(task_agent_router, "name_task_from_question", _gated_title)
    with api_client(tmp_path, {get_task_agent_backend: PiecewiseTaskAgent}) as (
        client,
        owner,
        _,
    ):
        task_id = create_task(client, owner)
        post_turn(client, _url(task_id), headers=owner, json=_body())
        confirmed = post_turn(
            client,
            _url(task_id),
            headers=owner,
            json=_body("Yes\n\n[confirm part=question option=as_written]"),
        )
        release.set()
        assert done.wait(timeout=5)

    assert confirmed.completed
    assert calls == [(uuid.UUID(task_id), True)]


def test_a_planner_failure_is_one_failed_frame_and_the_row_is_failed(
    engine: Engine, tmp_path: Path
) -> None:
    with api_client(tmp_path, {get_task_agent_backend: FailingTaskAgent}) as (client, owner, _):
        task_id = create_task(client, owner)
        response = post_turn(client, _url(task_id), headers=owner, json=_body())
        # The lock is released when the worker ends, so the next turn is admitted.
        follow_up = post_turn(client, _url(task_id), headers=owner, json=_body("Try again"))

    assert response.status_code == 202
    assert response.ended == {
        "client_turn_id": response.raw.json()["client_turn_id"],
        "turn_index": 0,
        "code": "task_agent_turn_failed",
        "message": "Task Agent turn failed",
    }
    assert follow_up.status_code == 202
    with engine.connect() as conn:
        statuses = conn.execute(
            select(task_agent_transcript.c.status)
            .where(task_agent_transcript.c.task_id == uuid.UUID(task_id))
            .order_by(task_agent_transcript.c.turn_index)
        ).scalars().all()
    assert statuses == ["failed", "failed"]


def test_refusals_before_the_answer_are_json_errors(engine: Engine, tmp_path: Path) -> None:
    agent = GatedTaskAgent()
    with api_client(tmp_path, {get_task_agent_backend: lambda: agent}) as (client, owner, _):
        task_id = create_task(client, owner)
        unknown = post_turn(client, _url(str(uuid.uuid4())), headers=owner, json=_body())
        assert unknown.status_code == 404
        assert unknown.headers["content-type"].startswith("application/json")

        results: dict[str, Any] = {}
        first = threading.Thread(
            target=lambda: results.setdefault(
                "first", post_turn(client, _url(task_id), headers=owner, json=_body())
            )
        )
        first.start()
        try:
            deadline = time.monotonic() + 10
            while _pending(engine, task_id) == 0 and time.monotonic() < deadline:
                time.sleep(0.02)
            second = post_turn(client, _url(task_id), headers=owner, json=_body("Second"))
        finally:
            agent.release.set()
            first.join(timeout=10)

    assert second.status_code == 409
    assert second.headers["content-type"].startswith("application/json")
    assert second.json()["error"]["code"] == "task_agent_turn_in_progress"
    assert results["first"].completed


def _pending(engine: Engine, task_id: str) -> int:
    with engine.connect() as conn:
        return len(
            conn.execute(
                select(task_agent_transcript.c.id)
                .where(task_agent_transcript.c.task_id == uuid.UUID(task_id))
                .where(task_agent_transcript.c.status == "pending")
            ).all()
        )


@pytest.mark.parametrize("message", ["A comparison of intervention options"])
def test_a_ready_turn_approves_the_plan(
    engine: Engine, tmp_path: Path, message: str
) -> None:
    with api_client(tmp_path, {get_task_agent_backend: PiecewiseTaskAgent}) as (
        client,
        owner,
        _,
    ):
        task_id = create_task(client, owner)
        post_turn(client, _url(task_id), headers=owner, json=_body())
        ready = post_turn(client, _url(task_id), headers=owner, json=_body(message))
        plan = client.get(f"/api/v1/tasks/{task_id}/plan", headers=owner)

    assert ready.json()["plan"]["ready"] is True
    assert ready.json()["question"] is None
    assert plan.json()["status"] == "approved"


def test_a_turns_live_text_reaches_its_caller_and_not_a_colleague_on_the_same_task(
    engine: Engine, tmp_path: Path
) -> None:
    """Two members hold the task's stream; only the one who sent the turn sees its text."""
    agent = GatedTaskAgent()

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(
                tmp_path, overrides={get_task_agent_backend: lambda: agent}
            ) as api:
                with seeded(engine) as conn:
                    org_id = make_org(conn)
                    ops_enrol(conn, user_id=api.owner_id, org_id=org_id, display_name="Owner")
                    ops_enrol(conn, user_id=api.other_id, org_id=org_id, display_name="Colleague")
                    task_id = make_task(
                        conn, owner_user_id=api.owner_id, org_id=org_id, visibility="org"
                    )
                mine = await api.open_stream(task_id)
                theirs = await api.open_stream(task_id, headers=api.other_headers)
                await _caught_up(mine)
                await _caught_up(theirs)
                accepted = await api.client.post(
                    _url(str(task_id)), headers=api.owner_headers, json=_body()
                )
                assert accepted.status_code == 202, accepted.text
                await mine.collect_until(lambda item: item.event == "agent_turn.delta")
                agent.release.set()
                seen = await theirs.collect_until(
                    lambda item: item.event == "agent_turn.completed"
                )
                await mine.aclose()
                await theirs.aclose()
                assert [item for item in seen if item.event == "agent_turn.delta"] == []
        finally:
            agent.release.set()
            _cleanup(engine, task_id)

    asyncio.run(exercise())


class _SlowStartTaskAgent(StubTaskAgentBackend):
    """Waits for the test before writing any of its reply."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.text_seen = threading.Event()

    def turn(self, *args: Any, **kwargs: Any) -> TaskAgentTurnWire:
        assert self.release.wait(timeout=10), "the test never released the planner"
        on_delta = kwargs.pop("on_delta", None)
        turn = super().turn(*args[:3])
        if on_delta is not None:
            on_delta(turn.reply)
        # The turn ends only once the test has its text: a pending row's text is
        # streamed, an ended turn's reply comes with ``agent_turn.completed``.
        assert self.text_seen.wait(timeout=10), "the test never saw the reply's text"
        return turn


def test_the_reply_label_reaches_the_caller_before_any_text(
    engine: Engine, tmp_path: Path
) -> None:
    """The first ``agent_turn.delta`` names what the Task Agent is doing, with no text yet."""
    agent = _SlowStartTaskAgent()

    async def exercise() -> None:
        task_id: uuid.UUID | None = None
        try:
            async with _api_session(
                tmp_path, overrides={get_task_agent_backend: lambda: agent}
            ) as api:
                created = await api.client.post(
                    "/api/v1/tasks",
                    headers=api.owner_headers,
                    json={"name": "T", "question": "What works?"},
                )
                task_id = uuid.UUID(created.json()["task_id"])
                stream = await api.open_stream(task_id)
                await _caught_up(stream)
                accepted = await api.client.post(
                    _url(str(task_id)), headers=api.owner_headers, json=_body()
                )
                assert accepted.status_code == 202, accepted.text
                items = await stream.collect_until(lambda item: item.event == "agent_turn.delta")
                assert items[-1].data is not None
                assert (items[-1].data["text"], items[-1].data["label"]) == (
                    "",
                    "Drafting the plan",
                )
                agent.release.set()
                items = await stream.collect_until(
                    lambda item: item.event == "agent_turn.delta"
                    and item.data is not None
                    and item.data["text"] != ""
                )
                agent.text_seen.set()
                await stream.aclose()
                assert items[-1].data is not None
                assert items[-1].data["label"] == "Drafting the plan"
        finally:
            agent.release.set()
            agent.text_seen.set()
            _cleanup(engine, task_id)

    asyncio.run(exercise())
