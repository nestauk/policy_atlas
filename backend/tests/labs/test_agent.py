"""Policy Agent chat: a turn calls Labs operations as tools and stores every step."""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete
from sqlalchemy.engine import Engine

from policy_atlas.api.dev_issuer import init
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import labs_object
from policy_atlas.labs import store
from policy_atlas.labs.agent import loop
from policy_atlas.labs.operations import run_operation
from policy_atlas.labs.store import LabsError
from tests.api.org_support import make_task, seeded, unregistered_user
from tests.helpers import FakeResponsesClient, text_response, tool_call_response


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        "http://dev-issuer.local",
        "labs-test",
        None,
        init(tmp_path / "issuer"),
        "http://app.example.test",
        os.environ["DATABASE_URL"],
        labs_enabled=True,
    )


@pytest.fixture
def owned_task(engine: Engine) -> Iterator[tuple[uuid.UUID, str]]:
    owner = unregistered_user()
    with seeded(engine) as conn:
        task_id = make_task(conn, owner_user_id=owner)
    yield task_id, owner
    with engine.begin() as conn:
        conn.execute(delete(labs_object).where(labs_object.c.task_id == task_id))


class _NeverRuns(Executor):
    """Holds submitted work without running it, so a turn stays running."""

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        return Future()


def _call(
    engine: Engine,
    settings: Settings,
    executor: Executor,
    task: tuple[uuid.UUID, str],
    name: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    return run_operation(
        engine=engine,
        executor=executor,
        settings=settings,
        task_id=task[0],
        user_id=task[1],
        agent=None,
        name=name,
        args=args,
    )


def test_a_turn_reads_then_proposes_and_stores_each_step_in_order(
    engine: Engine,
    settings: Settings,
    owned_task: tuple[uuid.UUID, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeResponsesClient(
        tool_call_response(("list_objects", {"kind": "value_model"})),
        tool_call_response(("vfm__create", {"example": "a_oral_language"})),
        text_response("I have proposed an example cost-benefit model."),
    )
    monkeypatch.setattr(loop, "make_client", lambda: fake)
    with ThreadPoolExecutor(max_workers=2) as executor:
        chat = _call(engine, settings, executor, owned_task, "agent.chat_create", {})["object"]
        _call(
            engine,
            settings,
            executor,
            owned_task,
            "agent.send",
            {"chat_id": chat["id"], "text": "Make me a cost-benefit model"},
        )
    task_id = owned_task[0]
    with engine.connect() as conn:
        [run] = store.list_objects(conn, task_id, "run", parent_id=chat["id"])
        messages = store.list_objects(conn, task_id, "message", parent_id=chat["id"])[::-1]
        proposals = store.list_objects(conn, task_id, "proposal")
        models = store.list_objects(conn, task_id, "value_model")

    assert run["status"] == "succeeded"
    assert [(m["payload"]["role"], m["payload"]["text"]) for m in messages] == [
        ("user", "Make me a cost-benefit model"),
        ("tool", "list_objects"),
        ("tool", "vfm.create"),
        ("assistant", "I have proposed an example cost-benefit model."),
    ]
    assert models == []
    [proposal] = proposals
    assert proposal["status"] == "pending"
    assert proposal["created_by_agent"] == "policy_agent"
    assert messages[2]["payload"]["touched"] == {"id": proposal["id"], "kind": "proposal"}


class _Titles:
    def write_title(self, kind: str, text: str, **_: Any) -> str:
        return "Teenage vaping in England."


def test_a_chats_first_message_gets_a_short_written_title(
    engine: Engine,
    settings: Settings,
    owned_task: tuple[uuid.UUID, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(loop, "get_title_backend", _Titles)
    executor = _NeverRuns()
    chat = _call(engine, settings, executor, owned_task, "agent.chat_create", {})["object"]
    text = "I want to look at vaping among teenagers in England: what drives it, and what works"
    send = {"chat_id": chat["id"], "text": text}
    _call(engine, settings, executor, owned_task, "agent.send", send)
    task_id, owner = owned_task

    loop.name_chat(engine, task_id=task_id, user_id=owner, chat_id=chat["id"], message=text)

    with engine.connect() as conn:
        assert store.get(conn, task_id, chat["id"])["title"] == "Teenage vaping in England"


def test_a_second_message_while_the_agent_answers_is_refused(
    engine: Engine, settings: Settings, owned_task: tuple[uuid.UUID, str]
) -> None:
    executor = _NeverRuns()
    chat = _call(engine, settings, executor, owned_task, "agent.chat_create", {})["object"]
    send = {"chat_id": chat["id"], "text": "Hello"}
    _call(engine, settings, executor, owned_task, "agent.send", send)

    with pytest.raises(LabsError) as refused:
        _call(engine, settings, executor, owned_task, "agent.send", send)

    assert refused.value.status == 409


def test_in_auto_mode_the_agents_change_applies_at_once_under_its_name(
    engine: Engine,
    settings: Settings,
    owned_task: tuple[uuid.UUID, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeResponsesClient(
        tool_call_response(("vfm__create", {"example": "a_oral_language"})),
        text_response("I have added an example cost-benefit model."),
    )
    monkeypatch.setattr(loop, "make_client", lambda: fake)
    with ThreadPoolExecutor(max_workers=2) as executor:
        chat = _call(engine, settings, executor, owned_task, "agent.chat_create", {})["object"]
        _call(
            engine, settings, executor, owned_task, "agent.set_edits",
            {"chat_id": chat["id"], "edits": "auto"},
        )
        _call(
            engine, settings, executor, owned_task, "agent.send",
            {"chat_id": chat["id"], "text": "Make me a cost-benefit model"},
        )
    with engine.connect() as conn:
        proposals = store.list_objects(conn, owned_task[0], "proposal")
        [model] = store.list_objects(conn, owned_task[0], "value_model")

    assert proposals == []
    assert model["created_by_agent"] == "policy_agent"
