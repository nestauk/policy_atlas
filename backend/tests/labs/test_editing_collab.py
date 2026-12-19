"""Labs source editing, comment threads and the activity timeline."""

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
from policy_atlas.labs.store import LabsError
from tests.api.org_support import make_org, make_task, ops_enrol, seeded, unregistered_user
from tests.helpers import delete_task_data, seed_screening_result, seed_source, seed_walk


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
    """A committed org-shared task with one screened-in source; every row removed after."""
    owner, colleague = unregistered_user(), unregistered_user()
    with seeded(engine) as conn:
        org_id = make_org(conn)
        ops_enrol(conn, user_id=owner, org_id=org_id)
        ops_enrol(conn, user_id=colleague, org_id=org_id)
        task_id = make_task(conn, owner_user_id=owner, org_id=org_id, visibility="org")
        walk = seed_walk(conn, task_id, capability="evidence_search", with_run=True)
        _, tss_id = seed_source(conn, task_id, {"title": "Reading at home", "doi": "10.1/abc"})
        assert walk.run_id is not None
        seed_screening_result(conn, task_id, walk.run_id, walk.scope_id, tss_id)
    yield {"id": task_id, "owner": owner, "colleague": colleague, "source": str(tss_id)}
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


def test_excluding_then_including_a_source_round_trips_with_a_log(
    engine: Engine, settings: Settings, task: dict[str, Any]
) -> None:
    source = task["source"]
    _call(
        engine, settings, task, "edit.exclude_source", {"source_id": source, "reason": "off topic"}
    )
    excluded = _call(engine, settings, task, "edit.get", {})
    assert [(s["title"], s["excluded"], s["reason"]) for s in excluded["sources"]] == [
        ("Reading at home", True, "off topic")
    ]

    _call(engine, settings, task, "edit.include_source", {"source_id": source})

    back = _call(engine, settings, task, "edit.get", {})
    assert back["sources"][0]["excluded"] is False
    assert [(e["action"], e["user_id"], e["agent"]) for e in back["log"]] == [
        ("include", task["owner"], None),
        ("exclude", task["owner"], None),
    ]


def test_an_agent_excluding_a_source_makes_a_proposal(
    engine: Engine, settings: Settings, task: dict[str, Any]
) -> None:
    out = _call(
        engine,
        settings,
        task,
        "edit.exclude_source",
        {"source_id": task["source"], "reason": "a duplicate"},
        agent="policy_agent",
    )
    assert out["proposal"]["payload"]["operation"] == "edit.exclude_source"
    assert _call(engine, settings, task, "edit.get", {})["sources"][0]["excluded"] is False


def test_another_round_refuses_until_it_is_wired(
    engine: Engine, settings: Settings, task: dict[str, Any]
) -> None:
    with pytest.raises(LabsError) as refused:
        _call(engine, settings, task, "edit.run_round", {})
    assert refused.value.code == "labs_not_wired"


def test_a_thread_takes_a_reply_and_resolves(
    engine: Engine, settings: Settings, task: dict[str, Any]
) -> None:
    target = _call(engine, settings, task, "edit.add_source", {"doi": "https://doi.org/10.2/x"})
    target_id = target["object"]["id"]
    anchor = {"target_id": target_id, "selector": {"type": "TextQuote", "exact": "10.2/x"}}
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
    target = _call(engine, settings, task, "edit.add_source", {"doi": "10.3/y"})["object"]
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
        _call(
            engine,
            settings,
            task,
            "edit.exclude_source",
            {"source_id": task["source"]},
            user="colleague",
        )
    assert refused.value.status_code == 403


def test_activity_tells_agents_from_people(
    engine: Engine, settings: Settings, task: dict[str, Any]
) -> None:
    _call(engine, settings, task, "edit.add_source", {"doi": "10.4/z"})
    _call(
        engine,
        settings,
        task,
        "edit.exclude_source",
        {"source_id": task["source"]},
        agent="policy_agent",
    )

    activity = _call(engine, settings, task, "activity.list", {})["activity"]

    assert [(a["kind"], a["actor"]["type"], a["actor"]["agent"]) for a in activity] == [
        ("proposal", "agent", "policy_agent"),
        ("source_edit", "person", None),
    ]
