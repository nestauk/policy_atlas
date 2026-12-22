"""Tenancy seeding helpers for API tests (task 033).

Plain functions over the session ``conn`` fixture, in the style of
``resource_support`` — not pytest fixtures, so a test seeds exactly the shape
it needs.

Two shared-database hazards these exist to close:

- ``organisation.name`` is ``NOT NULL UNIQUE`` and the test database is shared
  across the whole suite, so a fixed-name organisation fixture passes once and
  fails on the second test that uses it. :func:`make_org` suffixes every name
  with a UUID, the same reason ``resource_support.api_client`` mints unique
  subs.
- ``app_user.user_id`` is the token subject and is a primary key.
  :func:`make_user` mints unique subjects for the same reason.

Cleanup is the ``conn`` fixture's transaction rollback (``tests/conftest.py``);
nothing here commits.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Collection, Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

from fastapi.testclient import TestClient
from sqlalchemy import delete, or_, update
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.app import create_app
from policy_atlas.api.dev_issuer import init, mint_token
from policy_atlas.api.settings import Settings, WorkerMode
from policy_atlas.core.schema import (
    FEATURE_KEYS,
    app_user,
    cohort,
    cohort_member,
    conversation,
    feature_access,
    feature_default,
    organisation,
    project,
    project_membership,
    task,
)
from tests.helpers import now


class Principal(NamedTuple):
    """One signed-in caller: their token subject and their bearer header.

    Route-level tenancy tests need the *subject* as well as the header,
    because the fixtures they seed (`app_user` rows, owned tasks) are keyed
    on it. ``resource_support.api_client`` keeps its subjects private and
    hands back two opaque header dicts, which is right for owner-scoped tests
    and not enough here.
    """

    user_id: str
    headers: dict[str, str]


@contextmanager
def tenancy_client(
    tmp_path: Path,
    *,
    count: int = 3,
    overrides: dict[Callable[..., object], Callable[..., object]] | None = None,
    worker_mode: WorkerMode = "in_process",
    labs: bool = False,
) -> Iterator[tuple[TestClient, list[Principal]]]:
    """Yield an application client plus ``count`` distinct signed-in callers.

    Three is the usual shape: an owner, a same-org colleague, and a third
    party who is in no organisation with either.

    Args:
        tmp_path: Per-test temporary directory for the development issuer key.
        count: How many distinct subjects to mint.
        overrides: FastAPI dependency overrides, the way
            ``resource_support.api_client`` takes them. Task 033's phase-5
            chat cases need them — a colleague's turn POST has to run the
            real route end to end, which means substituting the provider
            backends, while still driving *named* subjects this file can
            enrol.
        worker_mode: The app's own ``WORKER_MODE``, read by its start-up.
        labs: Switch Labs on (``POLICY_ATLAS_LABS=1``).

    Yields:
        The client and the minted principals, in order.
    """
    key_dir = tmp_path / "issuer"
    settings = Settings(
        "http://dev-issuer.local",
        "tenancy-router-test",
        None,
        init(key_dir),
        "http://app.example.test",
        os.environ["DATABASE_URL"],
        # Every feature on, as in `make dev`; the server's own default is
        # Evidence search only.
        features_on=frozenset(FEATURE_KEYS),
        worker_mode=worker_mode,
        labs_enabled=labs,
    )
    # Unique subs per client for the same reason `resource_support` mints
    # them: the test database is shared across the suite and listings would
    # otherwise see other tests' rows.
    principals = []
    for index in range(count):
        user_id = f"tenancy-{index}-{uuid.uuid4()}"
        # task 057 review: 600 s, not 60. The deterministic visibility walk took over a
        # minute under a loaded `make verify` (laptop load average 110 to 195) and its
        # tokens expired mid-walk (401 at step 67); alone it runs in 10 s.
        token = mint_token(
            user_id, settings.oidc_issuer, settings.oidc_client_id, 600, key_dir
        )
        principals.append(Principal(user_id, {"Authorization": f"Bearer {token}"}))
    app = create_app(settings=settings)
    if overrides:
        app.dependency_overrides.update(overrides)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, principals


@contextmanager
def seeded(engine: Engine) -> Generator[Connection, None, None]:
    """Yield a connection whose writes **commit** on exit.

    The session ``conn`` fixture rolls back, which is right for helper-level
    tests but invisible to a route: the application opens its own connection
    from its own engine. Route-level tenancy tests therefore seed through
    this instead. Nothing needs cleaning up afterwards — every organisation
    name and every subject minted here is UUID-suffixed, so rows left behind
    are unreachable from any other test.

    Args:
        engine: The session-scoped engine (which also applies the migration).

    Yields:
        A connection inside a transaction that commits.
    """
    with engine.begin() as connection:
        yield connection


def ops_enrol(
    conn: Connection,
    *,
    user_id: str,
    org_id: uuid.UUID | None = None,
    display_name: str = "Ops Name",
    email: str | None = None,
    is_admin: bool = False,
) -> None:
    """Write an ``app_user`` row the way ops enrolment will, for an existing subject.

    Distinct from :func:`make_user`, which mints its own subject: this enrols
    a subject that already exists because a :func:`tenancy_client` principal
    is signed in as it.

    Args:
        conn: Open database connection.
        user_id: The subject to enrol.
        org_id: The organisation, or ``None`` for an unenrolled row.
        display_name: Required by the schema; never the email.
        email: The ops-resolved address — ops- and admin-facing only.
        is_admin: Whether this person holds the support role.
    """
    conn.execute(
        app_user.insert().values(
            user_id=user_id,
            org_id=org_id,
            display_name=display_name,
            email=email,
            is_admin=is_admin,
            created_at=now(),
        )
    )


def ops_set_admin(conn: Connection, *, user_id: str, is_admin: bool) -> None:
    """Grant or revoke the support role on an already-enrolled subject.

    The phase-9b CLI's `admin grant` / `admin revoke` reduced to the row write
    they perform. Phase 8 needs the **revoke** as a lever an open SSE stream
    can react to (contract § 5's fourth revocation event), and needs it
    without waiting for the CLI, exactly as the de-enrolment cases in
    `test_sse.py` write `app_user.org_id` directly.

    Args:
        conn: Open database connection.
        user_id: The subject to grant or revoke.
        is_admin: The new state.
    """
    conn.execute(
        update(app_user).where(app_user.c.user_id == user_id).values(is_admin=is_admin)
    )


def make_conversation(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    kind: str = "chat",
    created_by: str | None = None,
    status: str = "active",
    title: str = "Conversation",
) -> uuid.UUID:
    """Insert one durable conversation row and return its id.

    `created_by` is explicit and defaults to `None` — the legacy pre-033
    shape — because every tenancy question on this table turns on it.

    Args:
        conn: Open database connection.
        task_id: The task the conversation belongs to.
        kind: `chat` or `task_agent`.
        created_by: The authoring subject, or `None` for a legacy row.
        status: `active`, `closed` or `archived`.
        title: The conversation's title.

    Returns:
        The generated conversation id.
    """
    conversation_id = uuid.uuid4()
    moment = now()
    conn.execute(
        conversation.insert().values(
            id=conversation_id,
            task_id=task_id,
            kind=kind,
            title=title,
            entry_artefact_id=None,
            status=status,
            created_at=moment,
            closed_at=None,
            archived_at=moment if status == "archived" else None,
            created_by=created_by,
        )
    )
    return conversation_id


def unique_email(local: str) -> str:
    """Mint a suite-unique address.

    ``app_user.email`` carries no unique constraint and the test database is
    shared across the suite *and* across runs, so a fixed address accumulates
    owners: the `owner_email` filter would then legitimately return rows a
    previous run created, and the assertion — not the code — would be wrong.
    Same reason :func:`make_org` suffixes organisation names.

    Args:
        local: A readable local part, e.g. ``"colleague"``.

    Returns:
        An address unique to this test.
    """
    return f"{local}-{uuid.uuid4()}@example.test"


def make_org(conn: Connection, *, name: str = "Org") -> uuid.UUID:
    """Insert one organisation with a suite-unique name and return its id."""
    org_id = uuid.uuid4()
    conn.execute(
        organisation.insert().values(
            org_id=org_id,
            name=f"{name} {uuid.uuid4()}",
            created_at=now(),
        )
    )
    return org_id


def make_cohort(
    conn: Connection, *, name: str = "Cohort", members: Collection[str] = (), **overrides: object
) -> uuid.UUID:
    """Insert one cohort with a suite-unique name and return its id.

    Args:
        conn: Open database connection.
        name: The start of the cohort's name; a unique id is added after it.
        members: Subjects of the people who join the cohort.
        **overrides: Cohort columns to set, such as a task quota.

    Returns:
        The new cohort's id.
    """
    cohort_id = uuid.uuid4()
    conn.execute(cohort.insert().values(
        cohort_id=cohort_id, name=f"{name} {uuid.uuid4()}", created_at=now(), **overrides))
    for user_id in members:
        conn.execute(cohort_member.insert().values(
            cohort_id=cohort_id, user_id=user_id, added_at=now()))
    return cohort_id


def make_user(
    conn: Connection,
    *,
    org_id: uuid.UUID | None = None,
    display_name: str = "Test User",
) -> str:
    """Insert one ``app_user`` row and return its subject.

    Args:
        conn: Open database connection.
        org_id: The organisation the person is enrolled in, or ``None`` for an
            unenrolled user — the NULL-``org_id`` case the tenancy rule turns on.
        display_name: Required by the schema; never the email (contract § 3b).

    Returns:
        The generated token subject.
    """
    user_id = f"user-{uuid.uuid4()}"
    conn.execute(
        app_user.insert().values(
            user_id=user_id,
            org_id=org_id,
            display_name=display_name,
            email=None,
            created_at=now(),
        )
    )
    return user_id


def set_feature(
    conn: Connection,
    feature: str,
    enabled: bool,
    *,
    user_id: str | None = None,
    cohort_id: uuid.UUID | None = None,
    org_id: uuid.UUID | None = None,
) -> None:
    """Store an on or off for one feature on one person, cohort or organisation.

    Replaces any setting that subject already has for the feature.

    Args:
        conn: Open database connection.
        feature: The feature key.
        enabled: On or off.
        user_id: The person, when the subject is a person.
        cohort_id: The cohort, when the subject is a cohort.
        org_id: The organisation, when the subject is an organisation.
    """
    subject = {"user_id": user_id, "cohort_id": cohort_id, "org_id": org_id}
    (column, value), = ((key, value) for key, value in subject.items() if value is not None)
    conn.execute(
        feature_access.delete().where(
            feature_access.c.feature == feature, feature_access.c[column] == value
        )
    )
    conn.execute(
        feature_access.insert().values(feature=feature, enabled=enabled, updated_at=now(),
                                       **subject)
    )


def remove_committed(
    engine: Engine,
    *,
    user_ids: Collection[str] = (),
    cohort_ids: Collection[uuid.UUID] = (),
    org_ids: Collection[uuid.UUID] = (),
) -> None:
    """Delete rows a test committed, children first, and every stored feature default.

    A committed feature setting or default changes the access of later tests on
    the same worker, and committed people change the counts on the Features
    page, so a test that commits them calls this in ``finally``.

    Args:
        engine: The session-scoped engine.
        user_ids: People to delete, with their settings and memberships.
        cohort_ids: Cohorts to delete, with their settings and memberships.
        org_ids: Organisations to delete, with their settings. Their people
            must be in ``user_ids``.
    """
    with engine.begin() as conn:
        conn.execute(delete(feature_default))
        conn.execute(delete(feature_access).where(or_(
            feature_access.c.user_id.in_(list(user_ids)),
            feature_access.c.cohort_id.in_(list(cohort_ids)),
            feature_access.c.org_id.in_(list(org_ids)),
        )))
        conn.execute(delete(cohort_member).where(or_(
            cohort_member.c.user_id.in_(list(user_ids)),
            cohort_member.c.cohort_id.in_(list(cohort_ids)),
        )))
        conn.execute(delete(app_user).where(app_user.c.user_id.in_(list(user_ids))))
        conn.execute(delete(cohort).where(cohort.c.cohort_id.in_(list(cohort_ids))))
        conn.execute(delete(organisation).where(organisation.c.org_id.in_(list(org_ids))))


def unregistered_user() -> str:
    """Mint a subject with **no** ``app_user`` row at all.

    A signed-in caller who has never hit ``/me`` is a real state, and it is a
    different one from an enrolled-with-NULL-``org_id`` caller. The org leg
    must refuse both.
    """
    return f"user-{uuid.uuid4()}"


def make_task(
    conn: Connection,
    *,
    owner_user_id: str | None,
    org_id: uuid.UUID | None = None,
    visibility: str = "org",
    status: str = "active",
    project_id: uuid.UUID | None = None,
    name: str = "Task",
    capability: str = "evidence_search",
) -> uuid.UUID:
    """Insert one task row (and its project membership) and return its id."""
    task_id = uuid.uuid4()
    moment = now()
    conn.execute(
        task.insert().values(
            task_id=task_id,
            created_at=moment,
            updated_at=moment,
            archived_at=moment if status == "archived" else None,
            name=name,
            question=None,
            status=status,
            owner_user_id=owner_user_id,
            org_id=org_id,
            visibility=visibility,
            capability=capability,
        )
    )
    if project_id is not None:
        conn.execute(
            project_membership.insert().values(
                project_id=project_id,
                task_id=task_id,
                created_at=moment,
            )
        )
    return task_id


def make_project(
    conn: Connection,
    *,
    owner_user_id: str | None,
    org_id: uuid.UUID | None = None,
    visibility: str = "org",
    name: str = "Task",
) -> uuid.UUID:
    """Insert one project row and return its id."""
    project_id = uuid.uuid4()
    conn.execute(
        project.insert().values(
            project_id=project_id,
            owner_user_id=owner_user_id,
            name=name,
            description=None,
            created_at=now(),
            org_id=org_id,
            visibility=visibility,
        )
    )
    return project_id
