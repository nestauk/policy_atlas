"""Labs task kinds made from New, and the Policy Agent chat on the New page."""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.engine import Engine

from policy_atlas.api.dev_issuer import init
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import labs_object
from policy_atlas.labs import store
from policy_atlas.labs.agent import loop
from policy_atlas.labs.agent import ops as agent_ops
from policy_atlas.labs.store import LabsError
from tests.api.org_support import make_task, seeded, tenancy_client, unregistered_user
from tests.api.resource_support import remove_committed_tasks  # noqa: F401 — autouse
from tests.helpers import FakeResponsesClient, seed_walk, text_response, tool_call_response


def _create(client: TestClient, headers: dict[str, str], **body: object) -> httpx2.Response:
    response: httpx2.Response = client.post(
        "/api/v1/tasks", headers=headers, json={"name": "A task", "question": "Q?", **body}
    )
    return response


def test_a_value_for_money_task_starts_from_a_finished_theory_of_change(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path, count=1, labs=True) as (client, [owner]):
        theory = _create(client, owner.headers, name="Theory", capability="theory_of_change")
        search = _create(client, owner.headers, name="Search")
        with seeded(engine) as conn:
            for made in (theory, search):
                seed_walk(conn, uuid.UUID(made.json()["task_id"]), plan_payload={})

        created = _create(
            client,
            owner.headers,
            capability="value_for_money",
            from_task_ids=[theory.json()["task_id"]],
        )
        wrong = _create(
            client,
            owner.headers,
            capability="value_for_money",
            from_task_ids=[search.json()["task_id"]],
        )

    assert created.status_code == 201, created.text
    assert created.json()["capability"] == "value_for_money"
    assert [link["source_task_id"] for link in created.json()["links"]] == [
        theory.json()["task_id"]
    ]
    assert wrong.status_code == 409
    assert wrong.json()["error"]["code"] == "link_source_capability"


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
        assert chat["messages"][3]["payload"]["suggestion"] == {
            "capability": "theory_of_change",
            "question": "Why tutoring?",
            "from_task_id": None,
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
            conn.execute(delete(labs_object).where(labs_object.c.task_id == task_id))
