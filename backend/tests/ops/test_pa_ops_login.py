"""The ``pa_ops`` login has only task 065's intended database privileges."""

from __future__ import annotations

import uuid
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from psycopg import sql
from psycopg.errors import InsufficientPrivilege
from sqlalchemy import create_engine, select, text, update
from sqlalchemy.engine import URL, Connection, Engine
from sqlalchemy.exc import ProgrammingError

from policy_atlas.api.routers.common import feature_access_for
from policy_atlas.api.routers.ops import features_by_subject
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import (
    FEATURE_KEYS,
    app_user,
    invite_link_cohort,
    ops_action,
    organisation,
    waitlist_entry,
)
from policy_atlas.ops import commands, features
from tests.api.org_support import (
    make_cohort,
    make_org,
    make_project,
    make_task,
    make_user,
    remove_committed,
    seeded,
)
from tests.ops.support import (
    POOL_ID,
    cognito,
    expect_create,
    expect_enabled,
    expect_lock_out,
    expect_lookup,
    expect_sub_lookup,
    pa_ops_role_held,
)

_PASSWORD = "p@ss:w/rd#1"


@pytest.fixture(scope="module")
def pa_ops_engine(engine: Engine) -> Generator[Engine, None, None]:
    """Yield a local second engine authenticated as the constrained ops role."""
    with pa_ops_role_held(engine):
        yield from _pa_ops_engine(engine)


def _pa_ops_engine(engine: Engine) -> Generator[Engine, None, None]:
    master_url = engine.url
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        driver_connection = conn.connection.driver_connection
        assert driver_connection is not None
        driver_connection.execute(
            sql.SQL("ALTER ROLE pa_ops LOGIN PASSWORD {}").format(sql.Literal(_PASSWORD))
        )
    role_url = URL.create(
        drivername=master_url.drivername,
        username="pa_ops",
        password=_PASSWORD,
        host=master_url.host,
        port=master_url.port,
        database=master_url.database,
    )
    role_engine = create_engine(role_url)
    try:
        yield role_engine
    finally:
        role_engine.dispose()
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text("ALTER ROLE pa_ops NOLOGIN"))


@pytest.fixture
def seeded_user(engine: Engine) -> str:
    """Commit an unprivileged row visible to the second login and return its subject."""
    return _seed_user(engine, is_admin=False)


@pytest.fixture
def seeded_admin_user(engine: Engine) -> str:
    """Commit an admin row that the constrained login may clear."""
    return _seed_user(engine, is_admin=True)


def _seed_user(engine: Engine, *, is_admin: bool) -> str:
    """Commit one account row with the requested existing admin state."""
    user_id = f"pa-ops-{uuid.uuid4()}"
    with seeded(engine) as conn:
        conn.execute(
            app_user.insert().values(
                user_id=user_id,
                org_id=None,
                display_name="Ops test person",
                email=f"{user_id}@example.test",
                is_admin=is_admin,
                is_ops=False,
                created_at=datetime.now(UTC),
            )
        )
    return user_id


def _assert_refused(statement: str, pa_ops_engine: Engine) -> None:
    """Assert that PostgreSQL denies the statement to the constrained login."""
    with pa_ops_engine.connect() as conn, pytest.raises(ProgrammingError) as error:
        conn.execute(text(statement))
    original = error.value.orig
    assert isinstance(original, InsufficientPrivilege)
    assert original.sqlstate == "42501"


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM app_user",
        "DELETE FROM task",
        "SELECT 1 FROM capability_run",
        "SELECT 1 FROM alembic_version",
        "UPDATE task SET name = name",
        "CREATE TABLE pa_ops_probe (x int)",
        "INSERT INTO capability_run DEFAULT VALUES",
        # A domain keeps its organisation: only its switch can change.
        "UPDATE organisation_domain SET org_id = org_id",
        # The ops service reads the waitlist and stamps it; it inserts no request.
        "INSERT INTO waitlist_entry (entry_id, email, name, role_or_reason, created_at) "
        "VALUES (gen_random_uuid(), 'probe@example.test', 'Probe', 'probe', now())",
        # Only the person sets or clears the product-update opt-out.
        "UPDATE app_user SET updates_unsubscribed_at = now()",
        "UPDATE app_user SET unsubscribe_token = gen_random_uuid()",
        # A recipient row keeps the address it was recorded with.
        "UPDATE announcement_recipient SET email = email",
    ],
)
def test_pa_ops_refuses_ungranted_statements(pa_ops_engine: Engine, statement: str) -> None:
    """The ops login cannot read or write outside its precise grant list."""
    _assert_refused(statement, pa_ops_engine)


def test_pa_ops_can_lock_a_person_row_and_read_the_opt_out(
    pa_ops_engine: Engine, seeded_user: str
) -> None:
    """The announcement sender locks the person's row and reads the opt-out and token."""
    with pa_ops_engine.begin() as conn:
        row = conn.execute(
            text(
                "SELECT updates_unsubscribed_at, unsubscribe_token FROM app_user "
                "WHERE user_id = :user_id FOR UPDATE"
            ),
            {"user_id": seeded_user},
        ).one()
    assert row.updates_unsubscribed_at is None
    assert row.unsubscribe_token is not None


def test_pa_ops_cannot_grant_admin_or_ops(pa_ops_engine: Engine, seeded_user: str) -> None:
    """The trigger rejects each privilege escalation with SQLSTATE 42501.

    By an UPDATE, and by an INSERT of a row that already carries the flag
    (review stack, 2026-11-17): the role may insert rows, never privileged ones.
    """
    for column in ("is_admin", "is_ops"):
        with pa_ops_engine.connect() as conn, pytest.raises(ProgrammingError) as error:
            conn.execute(
                text(f"UPDATE app_user SET {column} = true WHERE user_id = :user_id"),
                {"user_id": seeded_user},
            )
        original = error.value.orig
        assert isinstance(original, InsufficientPrivilege)
        assert original.sqlstate == "42501"
        with pa_ops_engine.connect() as conn, pytest.raises(ProgrammingError) as error:
            conn.execute(
                text(
                    f"INSERT INTO app_user (user_id, display_name, created_at, {column}) "
                    "VALUES (:user_id, 'Probe', now(), true)"
                ),
                {"user_id": f"pa-ops-insert-{uuid.uuid4()}"},
            )
        assert error.value.orig.sqlstate == "42501"  # type: ignore[union-attr]


def test_pa_ops_deletes_only_a_rejected_request(pa_ops_engine: Engine, engine: Engine) -> None:
    """The trigger refuses the ops login a delete of a request still waiting (42501)."""
    waiting, rejected = uuid.uuid4(), uuid.uuid4()
    with seeded(engine) as conn:
        for entry_id, rejected_at in ((waiting, None), (rejected, datetime.now(UTC))):
            conn.execute(waitlist_entry.insert().values(
                entry_id=entry_id, email=f"{entry_id}@example.test", name="Asker",
                role_or_reason="curious", created_at=datetime.now(UTC), rejected_at=rejected_at,
            ))
    _assert_refused(f"DELETE FROM waitlist_entry WHERE entry_id = '{waiting}'", pa_ops_engine)
    with _as_pa_ops(pa_ops_engine) as conn:
        deleted = conn.execute(
            text("DELETE FROM waitlist_entry WHERE entry_id = :id"), {"id": rejected}
        )
        assert deleted.rowcount == 1
    with engine.begin() as conn:
        conn.execute(
            waitlist_entry.delete().where(waitlist_entry.c.entry_id.in_((waiting, rejected)))
        )


def test_pa_ops_allows_the_current_positive_smoke(
    pa_ops_engine: Engine, seeded_admin_user: str
) -> None:
    """The role may clear a privilege, audit an action, and delete memberships."""
    with pa_ops_engine.begin() as conn:
        conn.execute(
            text("UPDATE app_user SET is_admin = false WHERE user_id = :user_id"),
            {"user_id": seeded_admin_user},
        )
        conn.execute(
            text(
                "INSERT INTO ops_action "
                "(action_id, at, actor_user_id, action, target, outcome) "
                "VALUES (:action_id, :at, 'operator', 'test', NULL, 'ok')"
            ),
            {"action_id": uuid.uuid4(), "at": datetime.now(UTC)},
        )
        conn.execute(text("DELETE FROM project_membership WHERE false"))


# --- the positive half (contract B13, plan P6) --------------------------------


@contextmanager
def _as_pa_ops(pa_ops_engine: Engine) -> Iterator[Connection]:
    """Yield one ``pa_ops`` transaction that is always rolled back.

    The seeded rows are committed through the master engine so the second
    login can see them; the command's own writes are discarded here, so the
    shared test database keeps nothing from these cases.
    """
    with pa_ops_engine.connect() as conn:
        transaction = conn.begin()
        try:
            yield conn
        finally:
            transaction.rollback()


def _org(engine: Engine) -> commands.Organisation:
    """Commit one organisation and return it as the command functions take it."""
    with seeded(engine) as conn:
        org_id = make_org(conn)
        name = conn.execute(
            select(organisation.c.name).where(organisation.c.org_id == org_id)
        ).scalar_one()
    return commands.Organisation(org_id=org_id, name=name)


def test_pa_ops_runs_every_ops_write_of_this_slice(
    pa_ops_engine: Engine, engine: Engine, seeded_admin_user: str
) -> None:
    """Each command function the ops routes call succeeds as the constrained login."""
    org = _org(engine)
    moment = datetime.now(UTC)
    email, sub = f"asker-{uuid.uuid4()}@example.test", f"pa-ops-new-{uuid.uuid4()}"
    with seeded(engine) as conn:
        mover = make_user(conn)
        other = make_user(conn)
        # A membership pairing the mover's task with someone else's project is
        # what `_sever_cross_owner_memberships` deletes on a move.
        foreign_project = make_project(conn, owner_user_id=other)
        make_task(conn, owner_user_id=mover, project_id=foreign_project)
        conn.execute(
            update(app_user).where(app_user.c.user_id == mover).values(email=email)
        )
        entry_id = uuid.uuid4()
        conn.execute(
            waitlist_entry.insert().values(
                entry_id=entry_id, email=email, name="Asker", organisation=None,
                role_or_reason="curious", created_at=moment,
            )
        )

    with _as_pa_ops(pa_ops_engine) as conn:
        assert commands.create_organisation(conn, name=f"pa-ops {uuid.uuid4()}").name

    with _as_pa_ops(pa_ops_engine) as conn, cognito() as (client, stubber):
        expect_lookup(stubber, email=email, sub=None)
        expect_create(stubber, email=email, sub=sub)
        enrolled = commands.ensure_account_enrolled(
            conn, client, pool_id=POOL_ID, email=email, display_name="Asker", org=org
        )
        assert enrolled.invitation_sent and enrolled.user_id == sub
        stubber.assert_no_pending_responses()

    with _as_pa_ops(pa_ops_engine) as conn:
        moved = commands.move_user(conn, sub=mover, org=org)
        assert moved.org == org and moved.memberships_severed == 1

    with _as_pa_ops(pa_ops_engine) as conn:
        assert commands.de_enrol_user(conn, sub=seeded_admin_user).admin_revoked

    with _as_pa_ops(pa_ops_engine) as conn, cognito() as (client, stubber):
        expect_sub_lookup(stubber, sub=seeded_admin_user)
        expect_lock_out(stubber, sub=seeded_admin_user)
        deactivated = commands.deactivate_user(conn, client, pool_id=POOL_ID, sub=seeded_admin_user)
        assert deactivated.admin_revoked is True
        stubber.assert_no_pending_responses()

    with _as_pa_ops(pa_ops_engine) as conn, cognito() as (client, stubber):
        expect_sub_lookup(stubber, sub=seeded_admin_user)
        expect_enabled(stubber, sub=seeded_admin_user, enabled=False)
        stubber.add_response(
            "admin_enable_user", {}, {"UserPoolId": POOL_ID, "Username": seeded_admin_user}
        )
        assert commands.reactivate_user(
            conn, client, pool_id=POOL_ID, sub=seeded_admin_user
        ).changed
        stubber.assert_no_pending_responses()

    with _as_pa_ops(pa_ops_engine) as conn:
        empty = commands.create_organisation(conn, name=f"pa-ops empty {uuid.uuid4()}")
        assert commands.delete_organisation(conn, org_id=empty.org_id).name == empty.name

    with _as_pa_ops(pa_ops_engine) as conn:
        person = commands.set_quota(conn, user_id=mover, task_quota_per_year=5, runs_per_user=0)
        organisation_change = commands.set_quota(
            conn, org_id=org.org_id, task_quota_per_year=None, runs_per_user=2
        )
        assert (person.task_quota_after, organisation_change.runs_after) == (5, 2)

    with _as_pa_ops(pa_ops_engine) as conn:
        made = commands.save_cohort(
            conn, cohort_id=None, name=f"pa-ops {uuid.uuid4()}", description=None,
            starts_on=None, ends_on=None, links=[],
        )
        commands.save_cohort(
            conn, cohort_id=made.cohort_id, name=made.name, description="renamed",
            starts_on=None, ends_on=None, links=["https://example.test"],
        )
        quota = commands.set_quota(
            conn, cohort_id=made.cohort_id, task_quota_per_year=9, runs_per_user=None
        )
        assert quota.task_quota_after == 9
        assert commands.add_to_cohort(conn, target=made, user_id=mover).changed
        assert commands.remove_from_cohort(conn, target=made, user_id=mover).changed
        assert commands.delete_cohort(conn, cohort_id=made.cohort_id) == made

    with _as_pa_ops(pa_ops_engine) as conn:
        commands.reject_request(conn, entry_id=entry_id, now=moment)
        commands.delete_request(conn, entry_id=entry_id)
        assert conn.execute(
            select(waitlist_entry.c.entry_id).where(waitlist_entry.c.entry_id == entry_id)
        ).one_or_none() is None

    with _as_pa_ops(pa_ops_engine) as conn:
        action_id = commands.record_action(
            conn, actor="operator", action="test", target=None, outcome="ok"
        )
        assert conn.execute(
            select(ops_action.c.outcome).where(ops_action.c.action_id == action_id)
        ).scalar_one() == "ok"

    with _as_pa_ops(pa_ops_engine) as conn, cognito() as (client, stubber):
        expect_lookup(stubber, email=email, sub=None)
        expect_create(stubber, email=email, sub=sub)
        approved = commands.approve_request(
            conn, client, pool_id=POOL_ID, entry_id=entry_id, org=org, now=moment
        )
        assert approved.enrolment.user_id == sub
        assert conn.execute(
            select(waitlist_entry.c.account_user_id)
            .where(waitlist_entry.c.entry_id == entry_id)
        ).scalar_one() == sub
        stubber.assert_no_pending_responses()


def test_pa_ops_runs_the_feature_reads_and_writes(pa_ops_engine: Engine, engine: Engine) -> None:
    """Settings on each kind of subject, a default, the order and the rule run as the login."""
    org = _org(engine)
    with seeded(engine) as conn:
        person = make_user(conn, org_id=org.org_id)
        cohort_id = make_cohort(conn, name="pa-ops")
    settings = Settings("http://issuer.test", "client", None, None, "http://app.test", "")
    on: dict[str, bool | None] = dict.fromkeys(FEATURE_KEYS, True)
    try:
        with _as_pa_ops(pa_ops_engine) as conn:
            for values in (on, dict.fromkeys(FEATURE_KEYS), on):
                features.set_features(conn, user_id=person, values=values)
                features.set_features(conn, cohort_id=cohort_id, values=values)
                features.set_features(conn, org_id=org.org_id, values=values)
            features.set_default(conn, feature="options_scoping", enabled=True, settings=settings)
            features.set_order(conn, order=list(reversed(FEATURE_KEYS)))
            assert features_by_subject(conn, "user_id", [person]) == {person: on}
            assert feature_access_for(conn, None, settings=settings)[person][
                "theory_of_change"].enabled
    finally:
        remove_committed(engine, user_ids=[person], cohort_ids=[cohort_id],
                         org_ids=[org.org_id])


def test_pa_ops_cannot_grant_a_role_through_the_command_functions(
    pa_ops_engine: Engine, engine: Engine
) -> None:
    """`set_admin` and `set_ops` grants pass their interlocks and are refused by the trigger."""
    org = _org(engine)
    with seeded(engine) as conn:
        enrolled = make_user(conn, org_id=org.org_id)
    for grant in (commands.set_admin, commands.set_ops):
        with (
            _as_pa_ops(pa_ops_engine) as conn,
            pytest.raises(ProgrammingError) as error,
        ):
            grant(conn, grant=True, sub=enrolled)
        original = error.value.orig
        assert isinstance(original, InsufficientPrivilege)
        assert original.sqlstate == "42501"


#: Contract B13 (revision 3.1) as the review stack narrowed it: the ops login's
#: whole grant surface, read back from the catalogue. An extra grant on any
#: table, or a wider column list, fails here.
_EXPECTED_TABLE_GRANTS: dict[str, set[str]] = {
    "app_user": {"SELECT", "INSERT"},
    "organisation": {"SELECT", "INSERT", "DELETE"},
    "organisation_domain": {"SELECT", "INSERT", "DELETE"},
    "self_signup_setting": {"SELECT", "INSERT", "UPDATE"},
    "waitlist_entry": {"SELECT", "DELETE"},
    "ops_action": {"SELECT", "INSERT"},
    "task": {"SELECT"},
    "project": {"SELECT"},
    "project_membership": {"SELECT", "DELETE"},
    "cohort": {"SELECT", "INSERT", "DELETE"},
    "cohort_member": {"SELECT", "INSERT", "DELETE"},
    "announcement": {"SELECT", "INSERT"},
    "announcement_recipient": {"SELECT", "INSERT"},
    "announcement_draft": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "feature_access": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "feature_default": {"SELECT", "INSERT", "UPDATE"},
    "invite_link": {"SELECT", "INSERT", "DELETE"},
    "invite_link_cohort": {"SELECT", "INSERT"},
}
_EXPECTED_COLUMN_UPDATES: dict[str, set[str]] = {
    "app_user": {
        "org_id", "email", "display_name", "is_admin", "is_ops", "invited_at",
        "task_quota_per_year", "runs_per_user", "deactivated_at",
    },
    "organisation": {"name", "task_quota_per_year", "runs_per_user"},
    "waitlist_entry": {"account_user_id", "account_created_at", "rejected_at", "invite_link_id"},
    "task": {"org_id", "visibility", "is_public"},
    "project": {"org_id", "visibility"},
    "cohort": {
        "name", "description", "starts_on", "ends_on", "links", "task_quota_per_year",
        "runs_per_user",
    },
    "announcement_recipient": {"status", "reason", "updated_at"},
    "invite_link": {"label", "max_uses", "expires_at", "revoked_at"},
    "organisation_domain": {"enabled"},
}


def test_pa_ops_manages_self_signup_domains_and_the_switch(
    pa_ops_engine: Engine, engine: Engine
) -> None:
    """The Self-signup page's commands run within the ops login's grants."""
    from policy_atlas.core.schema import organisation_domain, self_signup_setting

    org = _org(engine)
    domain = f"grants-{uuid.uuid4().hex[:8]}.test"
    try:
        with _as_pa_ops(pa_ops_engine) as conn:
            commands.add_domain(conn, domain=domain, org=org, enabled=False)
            commands.set_domain_enabled(conn, domain=domain, enabled=True)
            commands.remove_domain(conn, domain=domain)
            commands.set_self_signup(conn, enabled=False)
            commands.set_self_signup(conn, enabled=True)
            assert commands.self_signup_enabled(conn, default=False) is True
    finally:
        with engine.begin() as conn:
            conn.execute(self_signup_setting.delete())
            conn.execute(organisation_domain.delete().where(organisation_domain.c.domain == domain))


def test_pa_ops_creates_updates_and_revokes_an_invite_link(
    pa_ops_engine: Engine, engine: Engine
) -> None:
    """The three link commands run within the ops login's grants."""
    from datetime import timedelta

    org = _org(engine)
    with seeded(engine) as conn:
        target = commands.save_cohort(conn, cohort_id=None, name=f"Links {uuid.uuid4()}",
                                      description=None, starts_on=None, ends_on=None, links=[])
    now = datetime.now(UTC)
    with _as_pa_ops(pa_ops_engine) as conn:
        link = commands.create_invite_link(
            conn, label="Pilot", org=org, cohorts=[target], allowed_domains=["nhs.net"],
            max_uses=3, expires_at=now + timedelta(days=7), created_by="operator", now=now,
        )
        commands.update_invite_link(conn, invite_link_id=link.invite_link_id, label="Renamed",
                                    max_uses=5, expires_at=now + timedelta(days=9), now=now)
        revoked = commands.revoke_invite_link(conn, invite_link_id=link.invite_link_id, now=now)
        assert revoked.revoked_at == now
        # Deleting a cohort removes it from the link, with no DELETE grant on the join table.
        commands.delete_cohort(conn, cohort_id=target.cohort_id)
        assert conn.execute(select(invite_link_cohort).where(
            invite_link_cohort.c.invite_link_id == link.invite_link_id)).all() == []


def test_pa_ops_deletes_an_organisation_with_a_revoked_unused_invite_link(
    pa_ops_engine: Engine, engine: Engine
) -> None:
    """The link goes with the organisation, and its cohort rows by the cascade."""
    from datetime import timedelta

    from policy_atlas.core.schema import invite_link

    org = _org(engine)
    now = datetime.now(UTC)
    with seeded(engine) as conn:
        target = commands.save_cohort(conn, cohort_id=None, name=f"Dead {uuid.uuid4()}",
                                      description=None, starts_on=None, ends_on=None, links=[])
        link = commands.create_invite_link(
            conn, label="Pilot", org=org, cohorts=[target], allowed_domains=["nhs.net"],
            max_uses=3, expires_at=now + timedelta(days=7), created_by="operator", now=now,
        )
        commands.revoke_invite_link(conn, invite_link_id=link.invite_link_id, now=now)
    with _as_pa_ops(pa_ops_engine) as conn:
        commands.delete_organisation(conn, org_id=org.org_id)
        assert conn.execute(select(invite_link).where(
            invite_link.c.invite_link_id == link.invite_link_id)).all() == []
        assert conn.execute(select(invite_link_cohort).where(
            invite_link_cohort.c.invite_link_id == link.invite_link_id)).all() == []


def test_pa_ops_sweep_redeems_a_request_through_an_invite_link(
    pa_ops_engine: Engine, engine: Engine
) -> None:
    """One full sweep tick as the ops login: tick lock, candidate query, redemption, audit."""
    from dataclasses import replace
    from datetime import timedelta

    from policy_atlas.api.deps import Identity
    from policy_atlas.api.settings import Settings
    from policy_atlas.core.schema import cohort_member
    from policy_atlas.ops.sweep import sweep_once

    org = _org(engine)
    domain = f"pa-ops-{uuid.uuid4().hex[:8]}.test"
    email, sub = f"pilot@{domain}", f"pa-ops-link-{uuid.uuid4()}"
    now = datetime.now(UTC)
    with seeded(engine) as conn:
        target = commands.save_cohort(conn, cohort_id=None, name=f"Sweep {uuid.uuid4()}",
                                      description=None, starts_on=None, ends_on=None, links=[])
        link = commands.create_invite_link(
            conn, label="Pilot", org=org, cohorts=[target], allowed_domains=[domain],
            max_uses=1, expires_at=now + timedelta(days=7), created_by="operator", now=now,
        )
        entry_id = uuid.uuid4()
        conn.execute(waitlist_entry.insert().values(
            entry_id=entry_id, email=email, name="Pilot", role_or_reason="pilot",
            invite_code=link.code,
            # The oldest request on the shared test database, so a cap of one
            # serves it and leaves every other module's waiting rows alone.
            created_at=datetime(2000, 1, 1, tzinfo=UTC),
        ))
    settings = replace(
        Settings("http://dev-issuer.local", "sweep-test", None, None,
                 "http://app.example.test", "unused"),
        self_signup_enabled=True, self_signup_max_per_hour=1,
    )
    with cognito() as (client, stubber):
        expect_lookup(stubber, email=email, sub=None)
        expect_create(stubber, email=email, sub=sub)
        # Two hours ahead, so no sweep audit row written elsewhere spends the cap.
        report = sweep_once(pa_ops_engine, Identity(client, POOL_ID, "eu-west-2"), settings,
                            now=now + timedelta(hours=2))
        stubber.assert_no_pending_responses()
    assert report.invited == 1
    with engine.connect() as conn:
        row = conn.execute(
            select(waitlist_entry).where(waitlist_entry.c.entry_id == entry_id)
        ).mappings().one()
        assert (row["account_user_id"], row["invite_link_id"]) == (sub, link.invite_link_id)
        assert conn.execute(select(cohort_member.c.cohort_id).where(
            cohort_member.c.user_id == sub)).scalar_one() == target.cohort_id


def test_pa_ops_grants_are_exactly_the_contract_list(engine: Engine) -> None:
    """The catalogue agrees with B13: every table-level and column-level grant, no more."""
    with engine.connect() as conn:
        table_grants: dict[str, set[str]] = {}
        for table_name, privilege in conn.execute(
            text(
                "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
                "WHERE grantee = 'pa_ops' AND table_schema = 'public'"
            )
        ):
            table_grants.setdefault(table_name, set()).add(privilege)
        column_updates: dict[str, set[str]] = {}
        for table_name, column_name in conn.execute(
            text(
                "SELECT table_name, column_name FROM information_schema.column_privileges "
                "WHERE grantee = 'pa_ops' AND table_schema = 'public' "
                "AND privilege_type = 'UPDATE'"
            )
        ):
            column_updates.setdefault(table_name, set()).add(column_name)
    # A table-wide UPDATE grant lists every column in column_privileges too;
    # drop those so the column map states the column-level grants only.
    column_only = {
        table: columns for table, columns in column_updates.items()
        if "UPDATE" not in table_grants.get(table, set())
    }
    assert table_grants == _EXPECTED_TABLE_GRANTS
    assert column_only == _EXPECTED_COLUMN_UPDATES


def test_pa_ops_can_resend_an_invitation(pa_ops_engine: Engine, engine: Engine) -> None:
    """The resend path (a lock, a Cognito call, an invited_at write) runs as the ops login."""
    from datetime import timedelta

    from policy_atlas.ops import commands
    from tests.ops.support import POOL_ID, cognito, expect_resend, expect_sub_lookup

    sub = _seed_user(engine, is_admin=False)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE app_user SET invited_at = :at WHERE user_id = :sub"),
            {"at": datetime.now(UTC) - timedelta(hours=2), "sub": sub},
        )
    with cognito() as (client, stubber), pa_ops_engine.begin() as conn:
        expect_sub_lookup(stubber, sub=sub, status="FORCE_CHANGE_PASSWORD")
        expect_resend(stubber, username=f"{sub}@example.test")
        sent = commands.resend_invitation(
            conn, client, pool_id=POOL_ID, sub=sub, now=datetime.now(UTC)
        )
        assert sent.user_id == sub
        conn.rollback()
