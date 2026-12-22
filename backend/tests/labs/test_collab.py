"""Labs comment threads, colleague grades and the activity timeline."""

from __future__ import annotations

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy.engine import Engine

from policy_atlas.api.dev_issuer import init
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import labs_object
from policy_atlas.labs.operations import run_operation
from policy_atlas.labs.vfm.ops import EXAMPLES
from tests.api.org_support import make_org, make_task, ops_enrol, seeded, unregistered_user
from tests.helpers import delete_task_data

EXAMPLE = next(iter(EXAMPLES))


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
def task(engine: Engine) -> Iterator[dict[str, Any]]:
    """A committed org-shared task; every row removed after."""
    owner, colleague = unregistered_user(), unregistered_user()
    with seeded(engine) as conn:
        org_id = make_org(conn)
        ops_enrol(conn, user_id=owner, org_id=org_id)
        ops_enrol(conn, user_id=colleague, org_id=org_id)
        task_id = make_task(conn, owner_user_id=owner, org_id=org_id, visibility="org")
    yield {"id": task_id, "owner": owner, "colleague": colleague}
    with engine.begin() as conn:
        conn.execute(delete(labs_object).where(labs_object.c.task_id == task_id))
        delete_task_data(conn, task_id)


def _call(
    engine: Engine,
    settings: Settings,
    task: dict[str, Any],
    name: str,
    args: dict[str, Any],
    *,
    user: str = "owner",
    agent: str | None = None,
) -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=1) as executor:
        return run_operation(
            engine=engine,
            executor=executor,
            settings=settings,
            task_id=task["id"],
            user_id=task[user],
            agent=agent,
            name=name,
            args=args,
        )


def _model(engine: Engine, settings: Settings, task: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return _call(engine, settings, task, "vfm.create", {"example": EXAMPLE}, **kw)


def test_a_thread_takes_a_reply_and_resolves(
    engine: Engine, settings: Settings, task: dict[str, Any]
) -> None:
    target_id = _model(engine, settings, task)["object"]["id"]
    anchor = {"target_id": target_id, "selector": {"type": "TextQuote", "exact": "take-up"}}
    root = _call(
        engine,
        settings,
        task,
        "add_comment",
        {"target_id": target_id, "text": "Why?", "anchor": anchor},
    )["object"]
    _call(engine, settings, task, "comment.reply", {"comment_id": root["id"], "text": "Missed."})
    _call(engine, settings, task, "comment.resolve", {"comment_id": root["id"]})

    [thread] = _call(engine, settings, task, "comment.list", {"target_id": target_id})["threads"]
    assert thread["status"] == "resolved"
    assert thread["payload"]["anchor"] == anchor
    assert [r["payload"]["text"] for r in thread["replies"]] == ["Missed."]


def test_a_colleague_can_comment_but_not_edit(
    engine: Engine, settings: Settings, task: dict[str, Any]
) -> None:
    target = _model(engine, settings, task)["object"]
    comment = _call(
        engine,
        settings,
        task,
        "add_comment",
        {"target_id": target["id"], "text": "Looks right"},
        user="colleague",
    )
    assert comment["object"]["created_by_user_id"] == task["colleague"]
    with pytest.raises(HTTPException) as refused:
        _model(engine, settings, task, user="colleague")
    assert refused.value.status_code == 403


def test_activity_tells_agents_from_people(
    engine: Engine, settings: Settings, task: dict[str, Any]
) -> None:
    _model(engine, settings, task)
    _model(engine, settings, task, agent="policy_agent")

    activity = _call(engine, settings, task, "activity.list", {})["activity"]

    assert [(a["kind"], a["actor"]["type"], a["actor"]["agent"]) for a in activity] == [
        ("proposal", "agent", "policy_agent"),
        ("value_model", "person", None),
    ]
