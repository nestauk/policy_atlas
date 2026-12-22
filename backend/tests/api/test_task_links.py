"""`POST /tasks` with a capability, projects and Links, in one transaction.

Task 044 (C10, C11, C12, ADR 0037 decision 2). The three properties worth
owning at the HTTP level, because none of them can be seen from the database
alone:

- **Atomicity.** A refused Link leaves no task row behind. That is the whole
  reason create stopped being create-then-patch: a scoping task linked to
  nothing has lost the thing it was created for.
- **A Link grants nothing.** Someone who cannot read either task gets the same
  404 the tasks route already gives, and someone who cannot read the *source*
  cannot conjure a reference to it by naming it in a create.
- **Flagged, not broken.** When the two tasks stop sharing a project the link
  row stays and reads ``flagged: true``.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core.schema import (
    capability_run,
    feature_access,
    project_membership,
    task,
)
from tests.api.org_support import (
    make_org,
    make_project,
    ops_enrol,
    seeded,
    set_feature,
    tenancy_client,
)
from tests.api.resource_support import remove_committed_tasks  # noqa: F401 — autouse
from tests.helpers import seed_walk


def _finish_walk(
    conn: Connection,
    task_id: uuid.UUID,
    *,
    status: str = "succeeded",
    capability: str = "evidence_search",
) -> uuid.UUID:
    """Give a task one walk in ``status``; return its ``capability_run_id``."""
    return seed_walk(conn, task_id, capability=capability, status=status, plan_payload={}).walk_id


def _create(
    client: TestClient,
    headers: dict[str, str],
    **body: object,
) -> httpx2.Response:
    payload: dict[str, object] = {"name": "A task", "question": "What works?"}
    payload.update(body)
    response: httpx2.Response = client.post(
        "/api/v1/tasks", headers=headers, json=payload
    )
    return response


def _task_count(engine: Engine, name: str) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                select(func.count()).select_from(task).where(task.c.name == name)
            ).scalar_one()
        )


def test_a_scoping_task_is_created_with_its_capability_project_and_link(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path, count=1) as (client, [owner]):
        with seeded(engine) as conn:
            org_id = make_org(conn)
            ops_enrol(conn, user_id=owner.user_id, org_id=org_id)
            project_id = make_project(conn, org_id=org_id, owner_user_id=owner.user_id)
        source = _create(client, owner.headers, name="Source", project_ids=[str(project_id)])
        assert source.status_code == 201, source.text
        source_id = source.json()["task_id"]
        assert source.json()["capability"] == "evidence_search"
        with seeded(engine) as conn:
            run_id = _finish_walk(conn, uuid.UUID(source_id))

        created = _create(
            client,
            owner.headers,
            name="Scoping",
            capability="options_scoping",
            project_ids=[str(project_id)],
            from_task_ids=[source_id],
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["capability"] == "options_scoping"
        assert body["project_ids"] == [str(project_id)]
        assert "from_task_ids" not in body
        assert body["links"] == [
            {
                "link_id": body["links"][0]["link_id"],
                "source_task_id": source_id,
                "source_task_name": "Source",
                "source_capability_run_id": str(run_id),
                "flagged": False,
            }
        ]
        # And the read route says the same thing.
        read = client.get(f"/api/v1/tasks/{body['task_id']}", headers=owner.headers)
        assert read.json()["links"] == body["links"]


def test_an_evidence_search_create_refuses_to_start_from_another_task(
    engine: Engine, tmp_path: Path
) -> None:
    """Links are for scoping tasks in this slice; the reverse lands with task 5."""
    with tenancy_client(tmp_path, count=1) as (client, [owner]):
        refused = _create(
            client, owner.headers, name="ES with a link", from_task_ids=[str(uuid.uuid4())]
        )
        # The envelope reports the location, not the model's sentence — the
        # 422 handler deliberately does not echo validator text back.
        assert refused.status_code == 422
        assert refused.json()["error"]["code"] == "validation_error"
        assert _task_count(engine, "ES with a link") == 0


def test_a_link_to_a_source_in_no_shared_project_is_refused_and_no_task_survives(
    engine: Engine, tmp_path: Path
) -> None:
    """C10 atomicity: the refusal rolls the whole create back."""
    with tenancy_client(tmp_path, count=1) as (client, [owner]):
        with seeded(engine) as conn:
            org_id = make_org(conn)
            ops_enrol(conn, user_id=owner.user_id, org_id=org_id)
            one = make_project(conn, org_id=org_id, owner_user_id=owner.user_id)
            two = make_project(conn, org_id=org_id, owner_user_id=owner.user_id)
        source = _create(client, owner.headers, name="Elsewhere", project_ids=[str(one)])
        source_id = source.json()["task_id"]
        with seeded(engine) as conn:
            _finish_walk(conn, uuid.UUID(source_id))

        refused = _create(
            client,
            owner.headers,
            name="Orphan scoping",
            capability="options_scoping",
            project_ids=[str(two)],
            from_task_ids=[source_id],
        )
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "link_project_mismatch"
        assert _task_count(engine, "Orphan scoping") == 0


def test_a_link_to_a_source_with_no_finished_walk_is_refused(
    engine: Engine, tmp_path: Path
) -> None:
    """C11: only a ``succeeded`` or ``degraded`` walk can be pinned."""
    with tenancy_client(tmp_path, count=1) as (client, [owner]):
        with seeded(engine) as conn:
            org_id = make_org(conn)
            ops_enrol(conn, user_id=owner.user_id, org_id=org_id)
            project_id = make_project(conn, org_id=org_id, owner_user_id=owner.user_id)
        source = _create(client, owner.headers, name="Unrun", project_ids=[str(project_id)])
        source_id = source.json()["task_id"]

        # No walk at all.
        refused = _create(
            client,
            owner.headers,
            name="Too early",
            capability="options_scoping",
            project_ids=[str(project_id)],
            from_task_ids=[source_id],
        )
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "link_source_unfinished"
        assert _task_count(engine, "Too early") == 0

        # A walk that is still running is no better.
        with seeded(engine) as conn:
            _finish_walk(conn, uuid.UUID(source_id), status="running")
        still_refused = _create(
            client,
            owner.headers,
            name="Too early",
            capability="options_scoping",
            project_ids=[str(project_id)],
            from_task_ids=[source_id],
        )
        assert still_refused.json()["error"]["code"] == "link_source_unfinished"

        # A degraded walk is finished enough (C11).
        with seeded(engine) as conn:
            conn.execute(
                capability_run.update()
                .where(capability_run.c.task_id == uuid.UUID(source_id))
                .values(status="degraded")
            )
        accepted = _create(
            client,
            owner.headers,
            name="Late enough",
            capability="options_scoping",
            project_ids=[str(project_id)],
            from_task_ids=[source_id],
        )
        assert accepted.status_code == 201, accepted.text


def test_a_scoping_task_cannot_start_from_another_scoping_task(
    engine: Engine, tmp_path: Path
) -> None:
    """S6 / X4: inheritance reads an Evidence search report, which a scoping
    task does not have — so the Link is refused rather than inherited empty."""
    with tenancy_client(tmp_path, count=1) as (client, [owner]):
        with seeded(engine) as conn:
            org_id = make_org(conn)
            ops_enrol(conn, user_id=owner.user_id, org_id=org_id)
            project_id = make_project(conn, org_id=org_id, owner_user_id=owner.user_id)
        source = _create(
            client,
            owner.headers,
            name="Scoping source",
            capability="options_scoping",
            project_ids=[str(project_id)],
        )
        assert source.status_code == 201, source.text
        source_id = source.json()["task_id"]
        with seeded(engine) as conn:
            _finish_walk(conn, uuid.UUID(source_id), capability="options_scoping")

        refused = _create(
            client,
            owner.headers,
            name="Second hop",
            capability="options_scoping",
            project_ids=[str(project_id)],
            from_task_ids=[source_id],
        )
        assert refused.status_code == 409, refused.text
        assert refused.json()["error"]["code"] == "link_source_capability"
        assert _task_count(engine, "Second hop") == 0


def test_a_create_naming_more_than_ten_sources_is_refused(
    engine: Engine, tmp_path: Path
) -> None:
    """X11: every linked source rides the Task Agent's context on every turn;
    ten is an accident guard, not a design limit (owner, 2026-09-18)."""
    with tenancy_client(tmp_path, count=1) as (client, [owner]):
        refused = _create(
            client,
            owner.headers,
            name="Too many sources",
            capability="options_scoping",
            from_task_ids=[str(uuid.uuid4()) for _ in range(11)],
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["error"]["code"] == "validation_error"
        assert _task_count(engine, "Too many sources") == 0


def test_a_link_never_widens_what_the_caller_can_read(
    engine: Engine, tmp_path: Path
) -> None:
    """ADR 0033 style: naming an unreadable source is the ordinary 404."""
    with tenancy_client(tmp_path, count=2) as (client, principals):
        owner, stranger = principals
        with seeded(engine) as conn:
            owner_org = make_org(conn)
            ops_enrol(conn, user_id=owner.user_id, org_id=owner_org)
            ops_enrol(conn, user_id=stranger.user_id, org_id=make_org(conn))
            project_id = make_project(conn, org_id=owner_org, owner_user_id=owner.user_id)
        source = _create(
            client, owner.headers, name="Private source", project_ids=[str(project_id)]
        )
        source_id = source.json()["task_id"]
        with seeded(engine) as conn:
            _finish_walk(conn, uuid.UUID(source_id))

        # The baseline the refusal must be indistinguishable from.
        absent = client.get(f"/api/v1/tasks/{uuid.uuid4()}", headers=stranger.headers)
        direct = client.get(f"/api/v1/tasks/{source_id}", headers=stranger.headers)
        assert direct.status_code == absent.status_code == 404
        assert direct.json() == absent.json()

        refused = _create(
            client,
            stranger.headers,
            name="Borrowed",
            capability="options_scoping",
            from_task_ids=[source_id],
        )
        assert refused.status_code == 404
        assert refused.json() == absent.json()
        assert _task_count(engine, "Borrowed") == 0


def test_a_link_whose_tasks_stop_sharing_a_project_is_flagged_not_deleted(
    engine: Engine, tmp_path: Path
) -> None:
    """C12: the inheritance already happened; the row says so, marked."""
    with tenancy_client(tmp_path, count=1) as (client, [owner]):
        with seeded(engine) as conn:
            org_id = make_org(conn)
            ops_enrol(conn, user_id=owner.user_id, org_id=org_id)
            project_id = make_project(conn, org_id=org_id, owner_user_id=owner.user_id)
        source = _create(
            client, owner.headers, name="Shared source", project_ids=[str(project_id)]
        )
        source_id = source.json()["task_id"]
        with seeded(engine) as conn:
            _finish_walk(conn, uuid.UUID(source_id))
        created = _create(
            client,
            owner.headers,
            name="Scoping",
            capability="options_scoping",
            project_ids=[str(project_id)],
            from_task_ids=[source_id],
        )
        target_id = created.json()["task_id"]
        assert created.json()["links"][0]["flagged"] is False

        # The source leaves the project they shared.
        moved = client.patch(
            f"/api/v1/tasks/{source_id}", headers=owner.headers, json={"project_ids": []}
        )
        assert moved.status_code == 200

        read = client.get(f"/api/v1/tasks/{target_id}", headers=owner.headers)
        links = read.json()["links"]
        assert len(links) == 1
        assert links[0]["flagged"] is True
        assert links[0]["source_task_id"] == source_id
        # Still one row, not zero.
        with engine.connect() as conn:
            assert (
                int(
                    conn.execute(
                        select(func.count())
                        .select_from(project_membership)
                        .where(project_membership.c.task_id == uuid.UUID(source_id))
                    ).scalar_one()
                )
                == 0
            )


def test_a_reader_who_cannot_open_the_source_is_not_told_its_name(
    engine: Engine, tmp_path: Path
) -> None:
    """S3 / F11: a Link grants no read (ADR 0037 decision 2), so the name is graded.

    Owner A's scoping task T starts from S, both in the shared project P. S
    then leaves P and goes private. A same-org colleague B can still read T —
    it is in an org-visible project — and must see the Link, flagged, with no
    name. A keeps seeing the name, because A owns S.
    """
    with tenancy_client(tmp_path, count=2) as (client, principals):
        owner, colleague = principals
        with seeded(engine) as conn:
            org_id = make_org(conn)
            ops_enrol(conn, user_id=owner.user_id, org_id=org_id)
            ops_enrol(conn, user_id=colleague.user_id, org_id=org_id)
            project_id = make_project(conn, org_id=org_id, owner_user_id=owner.user_id)
        source = _create(
            client, owner.headers, name="Private later", project_ids=[str(project_id)]
        )
        source_id = source.json()["task_id"]
        with seeded(engine) as conn:
            _finish_walk(conn, uuid.UUID(source_id))
        created = _create(
            client,
            owner.headers,
            name="Graded scoping",
            capability="options_scoping",
            project_ids=[str(project_id)],
            from_task_ids=[source_id],
        )
        assert created.status_code == 201, created.text
        target_id = created.json()["task_id"]
        assert created.json()["links"][0]["source_task_name"] == "Private later"

        # S leaves the shared project, then stops being org-visible.
        left = client.patch(
            f"/api/v1/tasks/{source_id}", headers=owner.headers, json={"project_ids": []}
        )
        assert left.status_code == 200, left.text
        hidden = client.patch(
            f"/api/v1/tasks/{source_id}",
            headers=owner.headers,
            json={"visibility": "private"},
        )
        assert hidden.status_code == 200, hidden.text
        # The baseline: B cannot open S at all.
        assert client.get(
            f"/api/v1/tasks/{source_id}", headers=colleague.headers
        ).status_code == 404

        colleague_read = client.get(
            f"/api/v1/tasks/{target_id}", headers=colleague.headers
        )
        assert colleague_read.status_code == 200, colleague_read.text
        link = colleague_read.json()["links"][0]
        assert link["source_task_id"] == source_id
        assert link["flagged"] is True
        assert link["source_task_name"] is None
        # The listing says the same thing, through the batched path.
        listed = client.get("/api/v1/tasks", headers=colleague.headers)
        rows = {row["name"]: row for row in listed.json()["data"]}
        assert rows["Graded scoping"]["links"][0]["source_task_name"] is None

        owner_read = client.get(f"/api/v1/tasks/{target_id}", headers=owner.headers)
        assert owner_read.json()["links"][0]["source_task_name"] == "Private later"


def test_the_tasks_listing_carries_the_capability_and_the_links(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path, count=1) as (client, [owner]):
        with seeded(engine) as conn:
            org_id = make_org(conn)
            ops_enrol(conn, user_id=owner.user_id, org_id=org_id)
            project_id = make_project(conn, org_id=org_id, owner_user_id=owner.user_id)
        source = _create(
            client, owner.headers, name="Listed source", project_ids=[str(project_id)]
        )
        source_id = source.json()["task_id"]
        with seeded(engine) as conn:
            _finish_walk(conn, uuid.UUID(source_id))
        _create(
            client,
            owner.headers,
            name="Listed scoping",
            capability="options_scoping",
            project_ids=[str(project_id)],
            from_task_ids=[source_id],
        )

        listed = client.get("/api/v1/tasks", headers=owner.headers)
        assert listed.status_code == 200
        rows = {row["name"]: row for row in listed.json()["data"]}
        assert rows["Listed source"]["capability"] == "evidence_search"
        assert rows["Listed source"]["links"] == []
        assert rows["Listed scoping"]["capability"] == "options_scoping"
        assert [link["source_task_id"] for link in rows["Listed scoping"]["links"]] == [source_id]


def test_the_default_create_is_still_an_evidence_search_with_nothing_attached(
    tmp_path: Path,
) -> None:
    """Every pre-044 caller's body still means exactly what it meant."""
    with tenancy_client(tmp_path, count=1) as (client, [owner]):
        created = client.post(
            "/api/v1/tasks",
            headers=owner.headers,
            json={"name": "Plain", "question": "What works?"},
        )
        assert created.status_code == 201
        body = created.json()
        assert body["capability"] == "evidence_search"
        assert body["project_ids"] == []
        assert body["links"] == []


@pytest.mark.parametrize("capability", ["evidence_search", "options_scoping", "theory_of_change"])
def test_a_task_is_created_only_while_its_capability_feature_is_on_for_the_caller(
    tmp_path: Path, engine: Engine, capability: str
) -> None:
    """A hand-made request for a feature that is off is refused, and nothing is written."""
    name = f"Gated {uuid.uuid4()}"
    with tenancy_client(tmp_path, count=1) as (client, [owner]):
        try:
            with seeded(engine) as conn:
                ops_enrol(conn, user_id=owner.user_id)
                set_feature(conn, capability, False, user_id=owner.user_id)
            refused = _create(client, owner.headers, name=name, capability=capability)
            assert refused.status_code == 422, refused.text
            assert refused.json()["error"]["code"] == "capability_not_enabled"
            assert _task_count(engine, name) == 0

            with seeded(engine) as conn:
                set_feature(conn, capability, True, user_id=owner.user_id)
            accepted = _create(client, owner.headers, name=name, capability=capability)
            assert accepted.status_code == 201, accepted.text
            assert accepted.json()["capability"] == capability
        finally:
            with seeded(engine) as conn:
                conn.execute(
                    feature_access.delete().where(feature_access.c.user_id == owner.user_id)
                )
