"""Labs operation layer: grades, proposals, compare-and-apply, and the route gate."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.dev_issuer import init
from policy_atlas.api.read_models.repository import decisions_page
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import labs_object
from policy_atlas.labs import store
from policy_atlas.labs.operations import run_operation
from policy_atlas.labs.store import LabsError
from tests.api.org_support import (
    make_org,
    make_task,
    ops_enrol,
    seeded,
    tenancy_client,
    unregistered_user,
)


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
def shared_task(engine: Engine) -> Iterator[tuple[uuid.UUID, str, str]]:
    """A committed org-visible task: (task id, owner, same-org colleague).

    Labs rows are deleted afterwards: the migration's downgrade refuses while any exist.
    """
    owner, colleague = unregistered_user(), unregistered_user()
    with seeded(engine) as conn:
        org_id = make_org(conn)
        ops_enrol(conn, user_id=owner, org_id=org_id)
        ops_enrol(conn, user_id=colleague, org_id=org_id)
        task_id = make_task(conn, owner_user_id=owner, org_id=org_id, visibility="org")
    yield task_id, owner, colleague
    with engine.begin() as conn:
        conn.execute(delete(labs_object).where(labs_object.c.task_id == task_id))


def _call(
    engine: Engine,
    settings: Settings,
    task_id: uuid.UUID,
    user_id: str,
    name: str,
    args: dict[str, Any],
    agent: str | None = None,
) -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=1) as executor:
        return run_operation(
            engine=engine,
            executor=executor,
            settings=settings,
            task_id=task_id,
            user_id=user_id,
            agent=agent,
            name=name,
            args=args,
        )


def test_update_against_an_old_revision_is_refused(conn: Connection) -> None:
    owner = unregistered_user()
    task_id = make_task(conn, owner_user_id=owner)
    row = store.create(conn, task_id=task_id, kind="note", user_id=owner, payload={"n": 1})
    store.update_object(
        conn, task_id, row["id"], user_id=owner, expected_revision=1, payload={"n": 2}
    )
    with pytest.raises(LabsError) as refused:
        store.update_object(
            conn, task_id, row["id"], user_id=owner, expected_revision=1, payload={"n": 3}
        )
    assert refused.value.code == "labs_stale_revision"
    assert store.get(conn, task_id, row["id"])["payload"] == {"n": 2}


def test_agent_write_becomes_a_proposal_the_person_accepts(
    engine: Engine, settings: Settings, shared_task: tuple[uuid.UUID, str, str]
) -> None:
    task_id, owner, _ = shared_task
    proposed = _call(
        engine,
        settings,
        task_id,
        owner,
        "vfm.create",
        {"example": "a_oral_language"},
        agent="policy_agent",
    )["proposal"]
    assert proposed["status"] == "pending"
    with engine.connect() as conn:
        assert store.list_objects(conn, task_id, "value_model") == []

    accepted = _call(engine, settings, task_id, owner, "accept_proposal", {"id": proposed["id"]})

    assert accepted["proposal"]["status"] == "accepted"
    assert accepted["proposal"]["payload"]["accepted_by"] == owner
    with engine.connect() as conn:
        [model] = store.list_objects(conn, task_id, "value_model")
    assert model["created_by_user_id"] == owner
    assert model["created_by_agent"] is None


def test_an_agent_cannot_accept_a_proposal(
    engine: Engine, settings: Settings, shared_task: tuple[uuid.UUID, str, str]
) -> None:
    task_id, owner, _ = shared_task
    proposed = _call(
        engine,
        settings,
        task_id,
        owner,
        "vfm.create",
        {"example": "a_oral_language"},
        agent="policy_agent",
    )["proposal"]
    with pytest.raises(LabsError) as refused:
        _call(
            engine,
            settings,
            task_id,
            owner,
            "accept_proposal",
            {"id": proposed["id"]},
            agent="policy_agent",
        )
    assert refused.value.status == 403


def test_a_colleague_with_read_access_cannot_write(
    engine: Engine, settings: Settings, shared_task: tuple[uuid.UUID, str, str]
) -> None:
    task_id, _, colleague = shared_task
    assert _call(engine, settings, task_id, colleague, "list_objects", {}) == {"objects": []}
    with pytest.raises(HTTPException) as refused:
        _call(engine, settings, task_id, colleague, "vfm.create", {"example": "a_oral_language"})
    assert refused.value.status_code == 403


def test_labs_routes_are_not_found_while_labs_is_off(tmp_path: Path) -> None:
    with tenancy_client(tmp_path, count=1) as (client, [caller]):
        response = client.get(
            f"/api/v1/tasks/{uuid.uuid4()}/labs/operations", headers=caller.headers
        )
    assert response.status_code == 404


def test_history_names_who_made_a_labs_object(
    engine: Engine, settings: Settings, shared_task: tuple[uuid.UUID, str, str]
) -> None:
    task_id, owner, _ = shared_task
    _call(engine, settings, task_id, owner, "vfm.create", {"example": "a_oral_language"})
    with engine.connect() as conn:
        page = decisions_page(conn, task_id, 1, 20, viewer_user_id=owner)
    assert [d.summary for d in page.data] == [
        "You made the Labs value model “Oral language programme in reception”."
    ]
