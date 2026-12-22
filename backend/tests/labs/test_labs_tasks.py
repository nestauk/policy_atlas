"""Labs task kinds made from New, and the Policy Agent chat on the New page."""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine

from policy_atlas.api.dev_issuer import init
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import (
    labs_object,
    option,
    project,
    project_membership,
    task,
    task_link,
)
from policy_atlas.labs import store
from policy_atlas.labs.agent import loop
from policy_atlas.labs.agent import ops as agent_ops
from policy_atlas.labs.context import context_notes
from policy_atlas.labs.store import LabsError
from tests.api.org_support import make_task, seeded, tenancy_client, unregistered_user
from tests.api.resource_support import remove_committed_tasks  # noqa: F401 — autouse
from tests.helpers import FakeResponsesClient, seed_walk, text_response, tool_call_response


def _create(client: TestClient, headers: dict[str, str], **body: object) -> httpx2.Response:
    response: httpx2.Response = client.post(
        "/api/v1/tasks", headers=headers, json={"name": "A task", "question": "Q?", **body}
    )
    return response


def test_a_labs_task_takes_any_finished_tasks_as_context_or_none(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path, count=1, labs=True) as (client, [owner]):
        theory = _create(client, owner.headers, name="Theory", capability="theory_of_change")
        search = _create(client, owner.headers, name="Search")
        with seeded(engine) as conn:
            for made in (theory, search):
                seed_walk(conn, uuid.UUID(made.json()["task_id"]), plan_payload={})
        both = [theory.json()["task_id"], search.json()["task_id"]]

        created = _create(client, owner.headers, capability="value_for_money", from_task_ids=both)
        alone = _create(client, owner.headers, capability="stakeholder_mapping")

    assert created.status_code == 201, created.text
    assert sorted(link["source_task_id"] for link in created.json()["links"]) == sorted(both)
    assert alone.status_code == 201, alone.text


def test_a_theory_of_change_starts_from_a_scoped_option_and_the_link_records_it(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path, count=1, labs=True) as (client, [owner]):
        scoping = _create(client, owner.headers, name="Scoping", capability="theory_of_change")
        other = _create(client, owner.headers, name="Search")
        scoping_id = uuid.UUID(scoping.json()["task_id"])
        option_id = uuid.uuid4()
        stamp = datetime.now(UTC)
        with seeded(engine) as conn:
            for made in (scoping, other):
                seed_walk(conn, uuid.UUID(made.json()["task_id"]), plan_payload={})
            # The API only makes a scoping task from a search in one project; set the kind here.
            conn.execute(
                task.update().where(task.c.task_id == scoping_id).values(
                    capability="options_scoping"
                )
            )
            conn.execute(
                option.insert().values(
                    option_id=option_id,
                    task_id=scoping_id,
                    name="Housing First",
                    description="A tenancy with support.",
                    design={"name": "x", "description": "x", "design_features": []},
                    outcomes=[],
                    origin="suggested",
                    state="included",
                    secondary_lever_types=[],
                    created_at=stamp,
                    updated_at=stamp,
                )
            )
        body = {"capability": "theory_of_change", "from_task_ids": [str(scoping_id)]}
        created = _create(client, owner.headers, **body, from_option_id=str(option_id))
        stray = _create(
            client,
            owner.headers,
            capability="theory_of_change",
            from_task_ids=[other.json()["task_id"]],
            from_option_id=str(option_id),
        )
        with engine.connect() as conn:
            recorded = conn.execute(
                select(task_link.c.source_option_id).where(
                    task_link.c.target_task_id == uuid.UUID(created.json()["task_id"])
                )
            ).scalar_one()
            notes = context_notes(conn, [scoping_id], chosen={str(option_id)})
        with engine.begin() as conn:  # the option row would block later test clean-up
            conn.execute(task_link.delete().where(task_link.c.source_option_id == option_id))
            conn.execute(option.delete().where(option.c.option_id == option_id))

    assert created.status_code == 201, created.text
    assert recorded == option_id
    assert "THE OPTION THIS TASK IS ABOUT: Housing First" in notes
    # An option of a task the new one does not start from is refused.
    assert stray.status_code == 422
    assert stray.json()["error"]["code"] == "link_option_unknown"


def test_a_labs_task_kind_is_refused_while_labs_is_off(tmp_path: Path) -> None:
    with tenancy_client(tmp_path, count=1) as (client, [owner]):
        refused = _create(client, owner.headers, capability="critical_review")

    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "capability_not_enabled"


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


def test_a_new_page_chat_finds_a_task_proposes_on_it_and_suggests_new_work(
    engine: Engine, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = unregistered_user()
    with seeded(engine) as conn:
        task_id = make_task(conn, owner_user_id=owner)
    fake = FakeResponsesClient(
        tool_call_response(("list_tasks", {})),
        tool_call_response(
            ("vfm__create", {"task_id": str(task_id), "example": "a_oral_language"})
        ),
        tool_call_response(
            ("suggest_task", {"capability": "theory_of_change", "question": "Why tutoring?"})
        ),
        text_response("Start a theory of change first."),
    )
    monkeypatch.setattr(loop, "make_client", lambda: fake)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            sent = agent_ops.home_send(
                engine=engine,
                executor=executor,
                settings=settings,
                user_id=owner,
                chat_id=None,
                text="Is tutoring worth it?",
            )
        chat = agent_ops.home_chat(engine, owner, sent["chat"]["id"])
        with engine.connect() as conn:
            proposals = store.list_objects(conn, task_id, "proposal")

        assert sent["chat"]["task_id"] is None
        assert [(m["payload"]["role"], m["payload"]["text"]) for m in chat["messages"]] == [
            ("user", "Is tutoring worth it?"),
            ("tool", "list_tasks"),
            ("tool", "vfm.create"),
            ("tool", "suggest_task"),
            ("assistant", "Start a theory of change first."),
        ]
        suggestion = chat["messages"][3]["payload"]["suggestion"]
        # The chat's tasks share one project, made with the first suggestion.
        assert chat["chat"]["payload"]["project_id"] == suggestion.pop("project_id")
        assert suggestion == {
            "capability": "theory_of_change",
            "question": "Why tutoring?",
            "from_task_ids": [],
            "option_id": None,
        }
        [proposal] = proposals
        assert proposal["created_by_agent"] == "policy_agent"
        with pytest.raises(LabsError) as hidden:
            agent_ops.home_chat(engine, unregistered_user(), sent["chat"]["id"])
        assert hidden.value.status == 404
    finally:
        with engine.begin() as conn:
            conn.execute(
                delete(labs_object).where(
                    labs_object.c.created_by_user_id == owner, labs_object.c.task_id.is_(None)
                )
            )
            conn.execute(delete(project).where(project.c.owner_user_id == owner))
            conn.execute(delete(labs_object).where(labs_object.c.task_id == task_id))


def test_a_new_page_chat_is_told_once_when_its_task_starts_and_when_it_is_ready(
    engine: Engine,
) -> None:
    owner = unregistered_user()
    with seeded(engine) as conn:
        task_id = make_task(conn, owner_user_id=owner, capability="value_for_money")
        chat_id = store.create(conn, task_id=None, kind="chat", user_id=owner, title="Chat")["id"]
    project_id = uuid.UUID(loop.session_project(engine, owner, chat_id))

    def events() -> list[tuple[str, str]]:
        messages = agent_ops.home_chat(engine, owner, chat_id)["messages"]
        return [(m["payload"]["event"], m["payload"]["task_id"]) for m in messages]

    try:
        assert events() == []  # the task is not of this chat yet
        with engine.begin() as conn:
            conn.execute(
                project_membership.insert().values(
                    project_id=project_id, task_id=task_id, created_at=datetime.now(UTC)
                )
            )
        assert events() == [("task_started", str(task_id))]
        with engine.begin() as conn:
            store.create(conn, task_id=task_id, kind="value_model", user_id=owner, payload={})
        ready = [("task_started", str(task_id)), ("task_ready", str(task_id))]
        assert events() == ready
        assert events() == ready  # a later read tells nothing twice
    finally:
        with engine.begin() as conn:
            conn.execute(delete(labs_object).where(labs_object.c.created_by_user_id == owner))
            conn.execute(
                delete(project_membership).where(project_membership.c.project_id == project_id)
            )
            conn.execute(delete(project).where(project.c.owner_user_id == owner))
