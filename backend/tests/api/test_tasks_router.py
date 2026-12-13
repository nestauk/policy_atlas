"""HTTP coverage for owner-scoped task lifecycle routes."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import event, select
from sqlalchemy.engine import Engine

from policy_atlas.api.locks import task_lock
from policy_atlas.core import events
from policy_atlas.core.schema import (
    capability_run,
    evidence_scope,
    option,
    option_assessment,
    task,
    task_plan,
)
from tests.api.org_support import ops_enrol, seeded, tenancy_client
from tests.api.resource_support import (  # noqa: F401 — the autouse teardown
    api_client,
    create_task,
    end_walks,
    remove_committed_tasks,
)
from tests.api.test_longlist_routes import _Built, _org_build
from tests.helpers import (
    delete_task_data,
    now,
    seed_run,
    seed_screening_result,
    seed_source,
    seed_walk,
)


def test_tasks_create_list_get_archive_and_owner_404(engine: Engine, tmp_path: Path) -> None:
    """Exercise lifecycle reads, pagination, archive idempotence, and BOLA opacity."""
    with api_client(tmp_path) as (client, owner, other):
        task_id = create_task(client, owner)
        listed = client.get("/api/v1/tasks?page=1&page_size=1", headers=owner)
        assert listed.status_code == 200
        assert listed.json()["pagination"] == {
            "page": 1,
            "page_size": 1,
            "total_items": 1,
            "has_more": False,
        }
        assert listed.json()["data"][0]["task_id"] == task_id
        assert client.get(f"/api/v1/tasks/{task_id}", headers=owner).status_code == 200

        renamed = client.patch(
            f"/api/v1/tasks/{task_id}", headers=owner, json={"name": "Renamed"}
        )
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "Renamed"

        absent = client.get(f"/api/v1/tasks/{uuid.uuid4()}", headers=other)
        cross_owner = client.get(f"/api/v1/tasks/{task_id}", headers=other)
        assert cross_owner.status_code == absent.status_code == 404
        assert cross_owner.json() == absent.json()
        # Task 037: GET /tasks/{id} is conditionally public — a tokenless
        # read of a non-public row gets the same indistinguishable 404 as an
        # unknown id, never a 401 that would disclose the row exists.
        anonymous = client.get(f"/api/v1/tasks/{task_id}")
        assert anonymous.status_code == 404
        assert anonymous.json() == absent.json()

        assert (
            client.post(f"/api/v1/tasks/{task_id}/archive", headers=owner).status_code
            == 200
        )
        assert (
            client.post(f"/api/v1/tasks/{task_id}/archive", headers=owner).status_code
            == 200
        )
        assert client.get("/api/v1/tasks", headers=owner).json()["data"] == []
        archived = client.get("/api/v1/tasks?status=archived", headers=owner)
        assert archived.status_code == 200
        assert [row["task_id"] for row in archived.json()["data"]] == [task_id]


def test_tasks_list_pages_newest_first_and_says_when_more_remain(
    engine: Engine, tmp_path: Path
) -> None:
    """Task 058, round 10: a "Show more" control reads `has_more`, newest first."""
    with api_client(tmp_path) as (client, owner, _):
        made = [create_task(client, owner) for _ in range(3)]
        first = client.get("/api/v1/tasks?page=1&page_size=2", headers=owner).json()
        second = client.get("/api/v1/tasks?page=2&page_size=2", headers=owner).json()
        assert first["pagination"]["has_more"] is True
        assert second["pagination"]["has_more"] is False
        listed = [row["task_id"] for row in first["data"] + second["data"]]
        assert sorted(listed) == sorted(made)
        # A rename is a write; the renamed task leads the list.
        assert (
            client.patch(f"/api/v1/tasks/{made[0]}", headers=owner, json={"name": "Touched"})
        ).status_code == 200
        top = client.get("/api/v1/tasks?page=1&page_size=1", headers=owner).json()
        assert top["data"][0]["task_id"] == made[0]


def test_tasks_reject_page_sizes_over_contract_cap(engine: Engine, tmp_path: Path) -> None:
    """Keep the server pagination cap at the documented contract boundary."""
    with api_client(tmp_path) as (client, owner, _):
        response = client.get("/api/v1/tasks?page_size=201", headers=owner)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"


def test_task_with_no_run_reports_source_count_as_none(engine: Engine, tmp_path: Path) -> None:
    """No capability_run at all: `source_count` is `None`, not `0` — the question is unasked."""
    with api_client(tmp_path) as (client, owner, _other):
        task_id = create_task(client, owner)

        detail = client.get(f"/api/v1/tasks/{task_id}", headers=owner)
        assert detail.status_code == 200
        assert detail.json()["source_count"] is None

        listed = client.get("/api/v1/tasks", headers=owner)
        assert listed.status_code == 200
        assert listed.json()["data"][0]["source_count"] is None


def test_task_with_a_run_reports_source_count_as_included_screens(
    engine: Engine, tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    """A capability_run makes `source_count` real: Included screens, not snapshots."""
    with api_client(tmp_path) as (client, owner, _other):
        task_id = create_task(client, owner)
        pid = uuid.UUID(task_id)

        def remove_committed_rows() -> None:
            # The screening rows are committed; a test that reads the whole
            # screening table on the same worker would see them.
            with engine.begin() as conn:
                delete_task_data(conn, pid)

        request.addfinalizer(remove_committed_rows)
        with engine.begin() as conn:
            scope_id = uuid.uuid4()
            conn.execute(
                evidence_scope.insert().values(
                    evidence_scope_id=scope_id,
                    task_id=pid,
                    intent="source count coverage",
                    context={},
                    created_at=datetime.now(UTC),
                )
            )
            conn.execute(
                capability_run.insert().values(
                    capability_run_id=uuid.uuid4(),
                    task_id=pid,
                    evidence_scope_id=scope_id,
                    capability="evidence_search",
                    plan_id=uuid.uuid4(),
                    plan_version=1,
                    status="succeeded",
                    session_id=None,
                    started_at=datetime.now(UTC),
                    ended_at=datetime.now(UTC),
                )
            )
            run_id = seed_run(conn, pid)

        zero_included = client.get(f"/api/v1/tasks/{task_id}", headers=owner)
        assert zero_included.status_code == 200
        assert zero_included.json()["source_count"] == 0

        with engine.begin() as conn:
            _, included_a = seed_source(conn, pid)
            _, included_b = seed_source(conn, pid)
            _, excluded = seed_source(conn, pid)
            seed_screening_result(conn, pid, run_id, scope_id, included_a, status="relevant")
            seed_screening_result(conn, pid, run_id, scope_id, included_b, status="relevant")
            seed_screening_result(conn, pid, run_id, scope_id, excluded, status="not_relevant")

        two_included = client.get(f"/api/v1/tasks/{task_id}", headers=owner)
        assert two_included.status_code == 200
        assert two_included.json()["source_count"] == 2

        listed = client.get("/api/v1/tasks", headers=owner)
        assert listed.status_code == 200
        assert listed.json()["data"][0]["source_count"] == 2


def test_a_patch_body_of_explicit_nulls_is_refused_rather_than_written(
    tmp_path: Path,
) -> None:
    """A malformed body is the caller's error, not an internal one.

    Both fields back NOT NULL columns and the route dumps with
    `exclude_unset`, so an explicit null was *in* the changes: `visibility`
    went to the UPDATE and `name` went to `rename_task`, and each request
    ended as **500 internal** on a constraint violation. `visibility` needed a
    task with no project to get that far — with one it is refused 409
    first (i.5), which is why the crash was reachable only on the plainer row.

    The row is unchanged afterwards, which is the half that says the refusal
    happened before the write rather than in the middle of it.
    """
    with api_client(tmp_path) as (client, owner, _):
        task_id = create_task(client, owner)

        for body in ({"visibility": None}, {"name": None}):
            response = client.patch(
                f"/api/v1/tasks/{task_id}", headers=owner, json=body
            )
            assert response.status_code == 422, (body, response.text)
            assert response.json()["error"]["code"] == "validation_error"

        # `question: null` is not the same thing — the column is nullable, so
        # clearing the question is a real instruction and still works.
        cleared = client.patch(
            f"/api/v1/tasks/{task_id}", headers=owner, json={"question": None}
        )
        assert cleared.status_code == 200
        assert cleared.json()["question"] is None
        # untouched: the column default ('private', owner amendment 2026-08-26)
        assert cleared.json()["visibility"] == "private"
        assert cleared.json()["name"] == "Test task"


def test_rename_and_membership_while_run_is_active_leave_the_run_running(
    engine: Engine, tmp_path: Path
) -> None:
    """PATCH name and project_ids during a running walk return 200 and stay running."""
    with api_client(tmp_path) as (client, owner, _):
        task_id = create_task(client, owner)
        pid = uuid.UUID(task_id)
        housing = client.post("/api/v1/projects", headers=owner, json={"name": "Housing"})
        project_id = housing.json()["project_id"]
        with engine.begin() as conn:
            scope_id = uuid.uuid4()
            conn.execute(
                evidence_scope.insert().values(
                    evidence_scope_id=scope_id,
                    task_id=pid,
                    intent="running walk lock",
                    context={},
                    created_at=datetime.now(UTC),
                )
            )
            conn.execute(
                capability_run.insert().values(
                    capability_run_id=uuid.uuid4(),
                    task_id=pid,
                    evidence_scope_id=scope_id,
                    capability="evidence_search",
                    plan_id=uuid.uuid4(),
                    plan_version=1,
                    status="running",
                    session_id=None,
                    started_at=datetime.now(UTC),
                    ended_at=None,
                )
            )

        renamed = client.patch(
            f"/api/v1/tasks/{task_id}",
            headers=owner,
            json={"name": "Still walking"},
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["name"] == "Still walking"
        assert renamed.json()["latest_run"]["status"] == "running"

        assigned = client.patch(
            f"/api/v1/tasks/{task_id}",
            headers=owner,
            json={"project_ids": [project_id]},
        )
        assert assigned.status_code == 200, assigned.text
        assert assigned.json()["project_ids"] == [project_id]
        assert assigned.json()["latest_run"]["status"] == "running"

        fetched = client.get(f"/api/v1/tasks/{task_id}", headers=owner)
        assert fetched.status_code == 200
        assert fetched.json()["latest_run"]["status"] == "running"


# --- task 064a (Q8): the yearly task quota ------------------------------------------


def _owned_tasks(
    engine: Engine, owner: str, count: int, *, days_ago: int = 0, archived: bool = False
) -> None:
    """Insert ``count`` task rows for ``owner``, created ``days_ago`` days back."""
    if not count:
        return
    created = datetime.now(UTC) - timedelta(days=days_ago)
    with seeded(engine) as conn:
        conn.execute(
            task.insert(),
            [
                {
                    "task_id": uuid.uuid4(),
                    "name": "Quota",
                    "status": "archived" if archived else "active",
                    "owner_user_id": owner,
                    "created_at": created,
                    "updated_at": created,
                    "archived_at": created if archived else None,
                }
                for _ in range(count)
            ],
        )


def _drop_owned(engine: Engine, owner: str) -> None:
    with engine.begin() as conn:
        for task_id in conn.execute(
            select(task.c.task_id).where(task.c.owner_user_id == owner)
        ).scalars():
            delete_task_data(conn, task_id)


def _create(client: TestClient, headers: dict[str, str]) -> Response:
    return cast(
        Response,
        client.post("/api/v1/tasks", headers=headers, json={"name": "N", "question": "Q?"}),
    )


@pytest.mark.parametrize(
    ("recent", "old", "archived", "admitted"),
    [
        (50, 0, 0, False),  # at the default quota of 50
        (49, 1, 0, True),  # a task 366 days old has left the window
        (49, 0, 1, False),  # archiving does not give a task back
    ],
)
def test_the_fifty_first_task_in_a_year_is_refused(
    engine: Engine, tmp_path: Path, recent: int, old: int, archived: int, admitted: bool
) -> None:
    with tenancy_client(tmp_path, count=1) as (client, (caller,)):
        try:
            _owned_tasks(engine, caller.user_id, recent)
            _owned_tasks(engine, caller.user_id, old, days_ago=366)
            _owned_tasks(engine, caller.user_id, archived, archived=True)
            response = _create(client, caller.headers)
            if admitted:
                assert response.status_code == 201, response.text
            else:
                assert response.status_code == 409, response.text
                assert response.json()["error"]["code"] == "task_quota"
        finally:
            _drop_owned(engine, caller.user_id)


def test_an_administrator_has_no_task_quota(engine: Engine, tmp_path: Path) -> None:
    with tenancy_client(tmp_path, count=1) as (client, (admin,)):
        try:
            with seeded(engine) as conn:
                ops_enrol(conn, user_id=admin.user_id, is_admin=True)
            _owned_tasks(engine, admin.user_id, 50)
            response = _create(client, admin.headers)
            assert response.status_code == 201, response.text
        finally:
            _drop_owned(engine, admin.user_id)


# --- the shortlist waiting for its review ---------------------------------------------


def _give_a_place(engine: Engine, built: _Built) -> None:
    with engine.begin() as conn:
        conn.execute(
            option.update()
            .where(option.c.option_id == built.options["Mentoring"])
            .values(shortlist_state="proposed")
        )


def _take_every_place(engine: Engine, built: _Built) -> None:
    with engine.begin() as conn:
        conn.execute(
            option.update().where(option.c.task_id == built.task_id).values(shortlist_state=None)
        )


def _start_a_walk(engine: Engine, built: _Built) -> None:
    with engine.begin() as conn:
        seed_walk(conn, built.task_id, purpose="targeted", status="running", plan_version=2)


def _record_an_assessment(engine: Engine, built: _Built) -> None:
    with engine.begin() as conn:
        conn.execute(
            option_assessment.insert().values(
                option_assessment_id=uuid.uuid4(),
                task_id=built.task_id,
                option_id=built.options["Mentoring"],
                design_version=1,
                generation=1,
                state="queued",
                plan_version=1,
                created_at=now(),
                updated_at=now(),
            )
        )


def _make_the_plan_unattended(engine: Engine, built: _Built) -> None:
    with engine.begin() as conn:
        for plan_id, payload in conn.execute(
            select(task_plan.c.plan_id, task_plan.c.payload).where(
                task_plan.c.task_id == built.task_id
            )
        ).all():
            conn.execute(
                task_plan.update()
                .where(task_plan.c.plan_id == plan_id)
                .values(payload={**payload, "steering_mode": "unattended"})
            )


def _awaiting(client: TestClient, built: _Built, headers: dict[str, str]) -> tuple[bool, bool]:
    one = client.get(f"/api/v1/tasks/{built.task_id}", headers=headers)
    assert one.status_code == 200, one.text
    listed = client.get("/api/v1/tasks?page=1&page_size=100", headers=headers)
    assert listed.status_code == 200, listed.text
    row = next(item for item in listed.json()["data"] if item["task_id"] == str(built.task_id))
    return one.json()["awaiting_shortlist_review"], row["awaiting_shortlist_review"]


def test_a_finished_longlist_with_a_shortlisted_option_awaits_its_review(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _give_a_place(engine, built)
        assert _awaiting(client, built, owner.headers) == (True, True)
        assert _awaiting(client, built, colleague.headers) == (True, True)


@pytest.mark.parametrize(
    "change",
    [_start_a_walk, _take_every_place, _record_an_assessment, _make_the_plan_unattended],
)
def test_the_shortlist_does_not_await_review_once_any_condition_fails(
    engine: Engine, tmp_path: Path, change: Callable[[Engine, _Built], None]
) -> None:
    with tenancy_client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        _give_a_place(engine, built)
        change(engine, built)
        assert _awaiting(client, built, owner.headers) == (False, False)
        end_walks(engine, built.task_id)


def test_an_evidence_search_task_never_awaits_a_shortlist_review(
    engine: Engine, tmp_path: Path
) -> None:
    with api_client(tmp_path) as (client, owner, _other):
        task_id = create_task(client, owner)
        with engine.begin() as conn:
            seed_walk(conn, uuid.UUID(task_id), capability="evidence_search", status="succeeded")
        body = client.get(f"/api/v1/tasks/{task_id}", headers=owner).json()
        assert body["latest_run"]["status"] == "succeeded"
        assert body["awaiting_shortlist_review"] is False


def test_a_task_list_page_reads_in_the_same_number_of_statements_whatever_its_size(
    engine: Engine, tmp_path: Path
) -> None:
    """A page of 20 tasks costs the database as many statements as a page of 5."""
    with api_client(tmp_path) as (client, owner, _other):
        for index in range(20):
            kind = index % 4
            task_id = uuid.UUID(
                create_task(
                    client, owner, capability="options_scoping" if kind == 3 else None
                )
            )
            with engine.begin() as conn:
                if kind == 1:
                    seed_walk(conn, task_id, capability="evidence_search", status="succeeded")
                elif kind == 2:
                    walk = seed_walk(conn, task_id, capability="evidence_search", status="paused")
                    for event_type in ("run.started", "run.parked"):
                        events.append(
                            conn,
                            task_id=task_id,
                            run_id=None,
                            event_type=event_type,
                            payload={
                                "capability_run_id": str(walk.walk_id),
                                "component": "search",
                            },
                        )
                elif kind == 3:
                    seed_walk(conn, task_id, status="succeeded")

        statements: list[str] = []

        def count(*_args: object) -> None:
            statements.append("statement")

        def page_cost(page_size: int) -> int:
            statements.clear()
            event.listen(Engine, "before_cursor_execute", count)
            try:
                response = client.get(f"/api/v1/tasks?page_size={page_size}", headers=owner)
            finally:
                event.remove(Engine, "before_cursor_execute", count)
            assert response.status_code == 200, response.text
            assert len(response.json()["data"]) == page_size
            return len(statements)

        assert page_cost(5) == page_cost(20)


@pytest.mark.slow
def test_archive_waits_for_a_start_holding_the_task_then_refuses_its_run(
    engine: Engine, tmp_path: Path
) -> None:
    """Archive takes the task row first, as every start does, so it queues behind one.

    A start locks the task row and stores its run in one transaction. An
    archive sent meanwhile must wait for that row rather than take any other
    lock first, then see the stored run and refuse.
    """
    with api_client(tmp_path) as (client, owner, _other):
        task_id = uuid.UUID(create_task(client, owner))
        outcome: list[Response] = []
        finished = threading.Event()

        def archive() -> None:
            try:
                outcome.append(client.post(f"/api/v1/tasks/{task_id}/archive", headers=owner))
            finally:
                finished.set()

        with engine.begin() as conn:
            task_lock(conn, task_id)
            seed_walk(conn, task_id, capability="evidence_search", status="paused")
            racer = threading.Thread(target=archive)
            racer.start()
            assert not finished.wait(1.0)

        racer.join(timeout=30.0)
        assert finished.is_set()
        assert outcome[0].status_code == 409, outcome[0].text
        assert outcome[0].json()["error"]["code"] == "run_active"
        end_walks(engine, task_id)
